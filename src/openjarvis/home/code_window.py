"""The window that asks for the owner's code, or lets the owner choose it.

Without arguments, the question comes on stdin and the exit code is the answer. With
``--choose``, the current code is needed before a new one is saved.
"""

from __future__ import annotations

import os
import sys

from openjarvis.core.config import load_config
from openjarvis.home.code import _ALLOWED, MIN_LENGTH, WINDOW_SECONDS, ChangeCode

_TEXT = {
    "en": {
        "title": "Jarvis: code",
        "ask": "Type your code to allow this change.",
        "allow": "Allow",
        "cancel": "Cancel",
        "wrong": "Wrong code.",
        "locked": "Too many tries. Wait {minutes} min.",
        "choose": "Choose the code for changes",
        "old": "Current code",
        "new": "New code",
        "again": "New code again",
        "save": "Save",
        "short": f"Use at least {MIN_LENGTH} characters.",
        "different": "The two codes are different.",
        "saved": "The code is saved.",
    },
    "fr": {
        "title": "Jarvis : code",
        "ask": "Tape ton code pour permettre ce changement.",
        "allow": "Permettre",
        "cancel": "Annuler",
        "wrong": "Mauvais code.",
        "locked": "Trop d'essais. Attends {minutes} min.",
        "choose": "Choisis le code pour les changements",
        "old": "Code actuel",
        "new": "Nouveau code",
        "again": "Nouveau code, encore",
        "save": "Enregistrer",
        "short": f"Utilise au moins {MIN_LENGTH} caractères.",
        "different": "Les deux codes sont différents.",
        "saved": "Le code est enregistré.",
    },
}


def main() -> None:
    import tkinter as tk
    from tkinter import messagebox, ttk

    choosing = "--choose" in sys.argv[1:]
    if not choosing:
        sys.stdin.reconfigure(encoding="utf-8")
    question = "" if choosing else sys.stdin.read().strip()
    language = load_config().tools.home_assistant.language
    words = _TEXT.get(language, _TEXT["en"])
    code = ChangeCode()

    root = tk.Tk()
    root.title(words["title"])
    root.resizable(False, False)
    root.attributes("-topmost", True)
    frame = ttk.Frame(root, padding=18)
    frame.pack()
    title = words["choose"] if choosing else question
    ttk.Label(frame, text=title, font=("Segoe UI", 13, "bold"), wraplength=360).pack(
        anchor="w"
    )
    if not choosing:
        ttk.Label(frame, text=words["ask"]).pack(anchor="w", pady=(6, 0))
    names = (["old"] if code.is_set else []) + ["new", "again"]
    fields = {}
    for name in names if choosing else ["code"]:
        if choosing:
            ttk.Label(frame, text=words[name]).pack(anchor="w", pady=(8, 0))
        fields[name] = ttk.Entry(frame, show="●", width=34, font=("Segoe UI", 12))
        fields[name].pack(pady=(4, 0), fill="x")
    message = ttk.Label(frame, foreground="#b00020")
    message.pack(anchor="w", pady=6)

    def is_right(name: str) -> bool:
        if code.check(fields[name].get()):
            return True
        minutes = -(-code.seconds_locked() // 60)
        locked = words["locked"].format(minutes=minutes)
        message["text"] = locked if minutes else words["wrong"]
        fields[name].delete(0, "end")
        return False

    def accept(_event: object = None) -> None:
        if not choosing:
            if is_right("code"):
                os._exit(_ALLOWED)
            return
        new = fields["new"].get()
        if len(new) < MIN_LENGTH:
            message["text"] = words["short"]
        elif new != fields["again"].get():
            message["text"] = words["different"]
        elif "old" not in fields or is_right("old"):
            code.choose(new)
            messagebox.showinfo(words["title"], words["saved"], parent=root)
            root.destroy()

    bar = ttk.Frame(frame)
    bar.pack(anchor="e")
    ttk.Button(bar, text=words["cancel"], command=root.destroy).pack(side="right")
    label = words["save" if choosing else "allow"]
    ttk.Button(bar, text=label, command=accept).pack(side="right", padx=6)
    root.bind("<Return>", accept)
    root.bind("<Escape>", lambda _event: root.destroy())
    if not choosing:
        root.after(WINDOW_SECONDS * 1000, root.destroy)
    root.eval("tk::PlaceWindow . center")
    root.lift()
    root.focus_force()
    next(iter(fields.values())).focus_set()
    root.mainloop()


if __name__ == "__main__":
    main()
