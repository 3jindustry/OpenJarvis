"""Jarvis near the clock: the Home Assistant monitoring behind an icon."""

from __future__ import annotations

import importlib.util
import logging
import os
import subprocess
import sys
import threading
import webbrowser
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Callable, Optional

from PIL import Image, ImageDraw, ImageFilter

from openjarvis.core.config import load_config
from openjarvis.core.credentials import get_tool_credential
from openjarvis.core.paths import get_config_dir
from openjarvis.home.client import (
    CREDENTIAL_TOOL,
    URL_KEY,
    HomeAssistantClient,
    HomeAssistantError,
)
from openjarvis.home.monitor import HomeMonitor, single_watcher
from openjarvis.home.report import render_report

logger = logging.getLogger("openjarvis.home.tray")

_RETRY_SECONDS = 30.0
_REFRESH_SECONDS = 2.0
# Windows limits for the title and text of a notification.
_MAX_TITLE, _MAX_TEXT = 63, 255

_COLORS = {
    "on": (64, 200, 255),
    "waiting": (255, 176, 32),
    "stopped": (255, 72, 72),
}
_TEXT = {
    "en": {
        "on": "Jarvis is watching",
        "waiting": "Jarvis is trying to reach Home Assistant",
        "stopped": "Jarvis has stopped watching",
        "why": "Check the access token and the settings, then choose Restart.",
        "write": "Write to Jarvis",
        "speak": "Speak with Jarvis",
        "report": "Status now",
        "failed": "Home Assistant did not answer.",
        "open": "Open Home Assistant",
        "restart": "Restart",
        "quit": "Quit (no more alerts)",
    },
    "fr": {
        "on": "Jarvis surveille",
        "waiting": "Jarvis essaie de joindre Home Assistant",
        "stopped": "Jarvis ne surveille plus",
        "why": "Vérifie la clé d'accès et les réglages, puis choisis Redémarrer.",
        "write": "Écrire à Jarvis",
        "speak": "Parler à Jarvis",
        "report": "Compte rendu maintenant",
        "failed": "Home Assistant n'a pas répondu.",
        "open": "Ouvrir Home Assistant",
        "restart": "Redémarrer",
        "quit": "Quitter (plus aucune alerte)",
    },
}


def draw_icon(state: str = "on", size: int = 64) -> Image.Image:
    """Draw glowing rings around a bright core; the color tells the state."""
    scale = 4
    full = size * scale
    color = _COLORS[state]
    center = full / 2

    def box(radius: float) -> list[float]:
        r = radius * full
        return [center - r, center - r, center + r, center + r]

    rings = Image.new("RGBA", (full, full), (0, 0, 0, 0))
    draw = ImageDraw.Draw(rings)
    for start in (-80, 40, 160):
        draw.arc(box(0.47), start, start + 95, fill=color, width=round(full * 0.07))
    draw.arc(box(0.33), 0, 360, fill=color, width=round(full * 0.045))
    draw.ellipse(box(0.17), fill=color)
    draw.ellipse(box(0.10), fill=(255, 255, 255))

    image = Image.new("RGBA", (full, full), (0, 0, 0, 0))
    ImageDraw.Draw(image).ellipse(box(0.5), fill=(6, 18, 34, 255))
    glow = rings.filter(ImageFilter.GaussianBlur(full * 0.04))
    image.alpha_composite(glow)
    image.alpha_composite(glow)
    image.alpha_composite(rings)
    return image.resize((size, size), Image.Resampling.LANCZOS)


class Watcher:
    """Run the monitor in a thread and keep it running."""

    def __init__(self, make_monitor: Callable[[HomeAssistantClient], Any]) -> None:
        self._make_monitor = make_monitor
        self._monitor: Any = None
        self._stopped = False
        self._thread: Optional[threading.Thread] = None

    @property
    def state(self) -> str:
        if self._stopped:
            return "stopped"
        monitor = self._monitor
        return "on" if monitor is not None and monitor.connected else "waiting"

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stopped = False
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        pause = threading.Event()
        while True:
            try:
                with HomeAssistantClient.from_credentials() as client:
                    self._monitor = self._make_monitor(client)
                    self._monitor.run()
            except HomeAssistantError as exc:
                # Lost connections are retried inside run(). What gets here is a
                # refused token or a missing setting: retrying cannot fix it.
                logger.error("Stopped: %s", exc)
                self._stopped = True
                return
            except Exception:
                logger.exception("Unexpected error. Restarting.")
                pause.wait(_RETRY_SECONDS)


def _make_monitor(client: HomeAssistantClient) -> HomeMonitor:
    settings = load_config().tools.home_assistant
    return HomeMonitor(client, settings, get_config_dir() / "home_monitor.json")


def _voice_installed() -> bool:
    return all(importlib.util.find_spec(m) for m in ("faster_whisper", "kokoro"))


def open_chat(*options: str) -> None:
    """Open the chat in a window of its own."""
    flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
    command = _command("python.exe", "openjarvis.cli")
    subprocess.Popen(
        [*command, "home", "chat", "--own-window", *options],
        cwd=get_config_dir(),
        creationflags=flags,
    )


def run() -> None:
    """Show the icon and watch until the user quits."""
    import pystray

    language = load_config().tools.home_assistant.language
    words = _TEXT.get(language, _TEXT["en"])
    watcher = Watcher(_make_monitor)

    def show(icon: Any, title: str, text: str) -> None:
        icon.notify(text[:_MAX_TEXT], title[:_MAX_TITLE])

    def report(icon: Any) -> None:
        def work() -> None:
            try:
                with HomeAssistantClient.from_credentials() as client:
                    settings = load_config().tools.home_assistant
                    text = render_report(client.states(), settings)
            except HomeAssistantError:
                text = words["failed"]
            show(icon, "Jarvis", text)

        threading.Thread(target=work, daemon=True).start()

    def open_home_assistant() -> None:
        url = get_tool_credential(CREDENTIAL_TOOL, URL_KEY)
        if url:
            webbrowser.open(url)

    def refresh(icon: Any) -> None:
        shown, pause = "waiting", threading.Event()
        while True:
            state = watcher.state
            if state != shown:
                shown = state
                try:
                    icon.icon = draw_icon(state)
                    icon.title = words[state]
                    icon.update_menu()
                    if state == "stopped":
                        show(icon, words["stopped"], words["why"])
                except Exception:
                    # Windows can refuse while its taskbar restarts.
                    logger.exception("The icon could not be updated.")
            pause.wait(_REFRESH_SECONDS)

    def setup(icon: Any) -> None:
        icon.visible = True
        watcher.start()
        # pystray's own setup thread would keep the process alive after Quit.
        threading.Thread(target=refresh, args=(icon,), daemon=True).start()

    item = pystray.MenuItem
    pystray.Icon(
        "jarvis",
        draw_icon("waiting"),
        words["waiting"],
        pystray.Menu(
            item(lambda _: words[watcher.state], None, enabled=False),
            pystray.Menu.SEPARATOR,
            item(words["report"], lambda icon, _: report(icon), default=True),
            item(words["write"], lambda _icon, _item: open_chat()),
            item(
                words["speak"],
                lambda _icon, _item: open_chat("--voice"),
                visible=lambda _: _voice_installed(),
            ),
            item(words["open"], lambda _icon, _item: open_home_assistant()),
            item(
                words["restart"],
                lambda _icon, _item: watcher.start(),
                visible=lambda _: watcher.state == "stopped",
            ),
            item(words["quit"], lambda icon, _: icon.stop()),
        ),
    ).run(setup=setup)


def _command(
    program: str = "pythonw.exe", module: str = "openjarvis.home.tray"
) -> list[str]:
    # pythonw has no console window. -P keeps the working folder off the import path.
    python = Path(sys.executable).with_name(program)
    return [str(python), "-P", "-m", module]


def launch() -> None:
    """Start the icon in its own process, independent of this one."""
    flags = getattr(subprocess, "DETACHED_PROCESS", 0)
    subprocess.Popen(_command(), cwd=get_config_dir(), creationflags=flags)


def create_shortcuts() -> None:
    """Add Jarvis to the Startup folder and to the desktop (Windows)."""
    directory = get_config_dir()
    icon = directory / "jarvis.ico"
    draw_icon(size=256).save(icon, sizes=[(s, s) for s in (16, 32, 48, 256)])
    python, *arguments = _command()
    script = """
$ErrorActionPreference = 'Stop'
foreach ($folder in 'Startup', 'Desktop') {
  $path = Join-Path ([Environment]::GetFolderPath($folder)) 'Jarvis.lnk'
  $link = (New-Object -ComObject WScript.Shell).CreateShortcut($path)
  $link.TargetPath = $env:JARVIS_PYTHON
  $link.Arguments = $env:JARVIS_ARGUMENTS
  $link.WorkingDirectory = $env:JARVIS_DIRECTORY
  $link.IconLocation = $env:JARVIS_ICON
  $link.Save()
}
"""
    environment = {
        **os.environ,
        "JARVIS_PYTHON": python,
        "JARVIS_ARGUMENTS": " ".join(arguments),
        "JARVIS_DIRECTORY": str(directory),
        "JARVIS_ICON": str(icon),
    }
    subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        env=environment,
        capture_output=True,
        timeout=60,
        check=True,
    )


def main() -> None:
    directory = get_config_dir()
    directory.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        directory / "home_monitor.log",
        maxBytes=500_000,
        backupCount=1,
        encoding="utf-8",
    )
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(message)s", handlers=[handler]
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        lock = single_watcher(directory)
    except HomeAssistantError as exc:
        logger.info("%s", exc)
        return
    with lock:
        run()


if __name__ == "__main__":
    main()
