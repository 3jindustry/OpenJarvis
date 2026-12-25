"""The small bubble above the clock, shown only while Jarvis is talking with you."""

from __future__ import annotations

import queue
import sys
import tkinter as tk
from typing import Any, Callable, Optional

from PIL import ImageTk

from openjarvis.home.artwork import draw_icon

_BACK, _TEXT, _SOFT, _BUTTON = "#06121f", "#eaf6ff", "#8fb3c9", "#12344d"
_FRAMES = 12  # one third of a turn, after which the rings look the same


class Bubble:
    """Drawn by the main thread; every other method can be called from any thread."""

    def __init__(self, language: str) -> None:
        if sys.platform == "win32":
            import ctypes

            # Sharp text on high-resolution screens.
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        self._yes, self._no = ("Oui", "Non") if language == "fr" else ("Yes", "No")
        self.on_dismiss: Callable[[], None] = lambda: None
        self.dismissed = False
        self.answer: Optional[bool] = None
        self._jobs: queue.Queue = queue.Queue()
        self._hiding: Any = None
        self._state, self._frame = "on", 0

        root = self._root = tk.Tk()
        root.withdraw()
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.configure(bg=_BACK, highlightthickness=1, highlightbackground="#2b6f94")
        scale = self._scale = root.winfo_fpixels("1i") / 96
        size = round(72 * scale)
        self._images = {
            state: [
                ImageTk.PhotoImage(draw_icon(state, size, 120 * i / _FRAMES))
                for i in range(_FRAMES)
            ]
            for state in ("on", "listening", "waiting")
        }
        pad, wrap = round(14 * scale), round(270 * scale)
        self._orb = tk.Label(root, bg=_BACK, image=self._images["on"][0])
        self._orb.grid(row=0, column=0, rowspan=3, padx=pad, pady=pad, sticky="n")
        self._heard = tk.Label(
            root,
            bg=_BACK,
            fg=_SOFT,
            font=("Segoe UI", 10, "italic"),
            wraplength=wrap,
            justify="left",
            anchor="w",
        )
        self._said = tk.Label(
            root,
            bg=_BACK,
            fg=_TEXT,
            font=("Segoe UI", 12),
            wraplength=wrap,
            justify="left",
            anchor="w",
        )
        root.columnconfigure(1, minsize=wrap)
        self._said.grid(row=1, column=1, sticky="ew", pady=(pad, pad))
        self._choices = tk.Frame(root, bg=_BACK)
        for text, value in ((self._yes, True), (self._no, False)):
            tk.Button(
                self._choices,
                text=text,
                command=lambda value=value: self._choose(value),
                bg=_BUTTON,
                fg=_TEXT,
                activebackground="#1d5478",
                activeforeground=_TEXT,
                relief="flat",
                highlightthickness=0,
                font=("Segoe UI", 11),
                width=7,
            ).pack(side="left", padx=(0, 8))
        tk.Button(
            root,
            text="✕",
            command=self._dismiss,
            bg=_BACK,
            fg=_SOFT,
            activebackground=_BUTTON,
            activeforeground=_TEXT,
            relief="flat",
            borderwidth=0,
            highlightthickness=0,
            font=("Segoe UI", 10),
        ).grid(row=0, column=2, sticky="ne", padx=4, pady=4)
        if sys.platform == "win32":
            self._never_take_focus()
        root.after(40, self._tick)

    def _never_take_focus(self) -> None:
        """Keep a full-screen game or the text being typed in front (Windows)."""
        import ctypes

        style, no_activate, tool_window = -20, 0x08000000, 0x00000080
        user32 = ctypes.windll.user32
        self._root.update_idletasks()
        window = user32.GetParent(self._root.winfo_id()) or self._root.winfo_id()
        current = user32.GetWindowLongW(window, style)
        user32.SetWindowLongW(window, style, current | no_activate | tool_window)

    # -- From any thread ----------------------------------------------------

    def reset(self) -> None:
        self.dismissed, self.answer = False, None

    def show(self, state: str, text: str, heard: str = "") -> None:
        self._jobs.put(lambda: self._draw(state, text, heard, choices=False))

    def ask(self, question: str) -> None:
        self.answer = None
        self._jobs.put(lambda: self._draw("listening", question, "", choices=True))

    def hide(self, seconds: float) -> None:
        self._jobs.put(lambda: self._hide_later(seconds))

    def close(self) -> None:
        self._jobs.put(None)

    def run(self) -> None:
        self._root.mainloop()

    # -- Main thread --------------------------------------------------------

    def _choose(self, value: bool) -> None:
        self.answer = value

    def _dismiss(self) -> None:
        self.dismissed, self.answer = True, False
        self._root.withdraw()
        self.on_dismiss()

    def _hide_later(self, seconds: float) -> None:
        self._cancel_hiding()
        self._hiding = self._root.after(int(seconds * 1000), self._root.withdraw)

    def _cancel_hiding(self) -> None:
        if self._hiding is not None:
            self._root.after_cancel(self._hiding)
            self._hiding = None

    def _draw(self, state: str, text: str, heard: str, *, choices: bool) -> None:
        if self.dismissed:
            return
        self._cancel_hiding()
        self._state = state
        gap = round(14 * self._scale)
        if heard:
            self._heard.config(text=f"« {heard} »")
            self._heard.grid(row=0, column=1, sticky="ew", pady=(gap, 0))
        else:
            self._heard.grid_remove()
        self._said.config(text=text)
        if choices:
            self._choices.grid(row=2, column=1, sticky="w", pady=(0, gap))
        else:
            self._choices.grid_remove()
        root = self._root
        root.update_idletasks()
        width, height = root.winfo_reqwidth(), root.winfo_reqheight()
        # Above the taskbar, on the clock's side.
        x = root.winfo_screenwidth() - width - gap
        y = root.winfo_screenheight() - height - round(60 * self._scale)
        root.geometry(f"{width}x{height}+{x}+{y}")
        root.deiconify()
        root.lift()

    def _tick(self) -> None:
        while True:
            try:
                job = self._jobs.get_nowait()
            except queue.Empty:
                break
            if job is None:
                self._root.destroy()
                return
            job()
        # Turning rings show that Jarvis is busy.
        step = 1 if self._state == "waiting" else 0
        self._frame = (self._frame + step) % _FRAMES
        self._orb.config(image=self._images[self._state][self._frame])
        self._root.after(60, self._tick)


__all__ = ["Bubble"]
