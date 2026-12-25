"""Jarvis near the clock: the Home Assistant monitoring behind an icon."""

from __future__ import annotations

import importlib.util
import json
import logging
import os
import subprocess
import sys
import threading
import time
import webbrowser
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Callable, Optional

from openjarvis.core.config import load_config
from openjarvis.core.credentials import get_tool_credential
from openjarvis.core.paths import get_config_dir
from openjarvis.home.artwork import draw_icon
from openjarvis.home.client import (
    CREDENTIAL_TOOL,
    URL_KEY,
    HomeAssistantClient,
    HomeAssistantError,
)
from openjarvis.home.code import required as code_required
from openjarvis.home.monitor import HomeMonitor, single_watcher
from openjarvis.home.report import render_report

logger = logging.getLogger("openjarvis.home.tray")

_RETRY_SECONDS = 30.0
_REFRESH_SECONDS = 2.0
# Windows limits for the title and text of a notification.
_MAX_TITLE, _MAX_TEXT = 63, 255

_TEXT = {
    "en": {
        "on": "Jarvis is watching",
        "waiting": "Jarvis is trying to reach Home Assistant",
        "stopped": "Jarvis has stopped watching",
        "why": "Check the access token and the settings, then choose Restart.",
        "talk": "Talk with Jarvis",
        "listen": "Listen for “Jarvis”",
        "mute": "Turn the microphone off",
        "mic_off": "Microphone off",
        "mic_loading": "Voice getting ready…",
        "mic_on": "Microphone on: say “Jarvis”",
        "mic_error": "Voice problem: check the microphone",
        "report": "Status now",
        "failed": "Home Assistant did not answer.",
        "open": "Open Home Assistant",
        "test": "Test my voice…",
        "memory": "What Jarvis remembers…",
        "code": "Choose the code for changes…",
        "restart": "Restart",
        "quit": "Quit (no more alerts)",
    },
    "fr": {
        "on": "Jarvis surveille",
        "waiting": "Jarvis essaie de joindre Home Assistant",
        "stopped": "Jarvis ne surveille plus",
        "why": "Vérifie la clé d'accès et les réglages, puis choisis Redémarrer.",
        "talk": "Parler à Jarvis",
        "listen": "Écouter quand je dis « Jarvis »",
        "mute": "Couper le micro",
        "mic_off": "Micro coupé",
        "mic_loading": "La voix se prépare…",
        "mic_on": "Micro ouvert : dis « Jarvis »",
        "mic_error": "Problème de voix : vérifie le micro",
        "report": "Compte rendu maintenant",
        "failed": "Home Assistant n'a pas répondu.",
        "open": "Ouvrir Home Assistant",
        "test": "Tester ma voix…",
        "memory": "Ce que Jarvis retient…",
        "code": "Choisir le code pour les changements…",
        "restart": "Redémarrer",
        "quit": "Quitter (plus aucune alerte)",
    },
}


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


def voice_installed() -> bool:
    return all(importlib.util.find_spec(m) for m in ("faster_whisper", "kokoro"))


class VoiceHelper:
    """The voice process, and whether it may listen for "Jarvis" all the time."""

    def __init__(self, settings: Path) -> None:
        self._settings = settings
        self._process: Optional[subprocess.Popen] = None
        self._started = 0.0
        self._testing = False
        self.state = "off"  # off | loading | on | error
        try:
            saved = json.loads(settings.read_text(encoding="utf-8"))
            self.always = saved.get("always_listen") is True
        except (OSError, ValueError, AttributeError):
            self.always = False  # an open microphone must be the user's choice

    @property
    def running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def _start(self) -> None:
        # python.exe rather than pythonw.exe, which may lose the two pipes.
        self._process = subprocess.Popen(
            _command("openjarvis.home.voice", "python.exe"),
            cwd=get_config_dir(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self._started = time.monotonic()
        self.state = "loading"
        threading.Thread(
            target=self._follow, args=(self._process,), daemon=True
        ).start()

    def _follow(self, process: subprocess.Popen) -> None:
        for line in process.stdout or ():
            self.state = line.strip()
        self.state = "error" if self.always else "off"

    def send(self, command: str) -> None:
        if not self.running:
            self._start()
            if self.always and command != "on":
                self.send("on")
        try:
            self._process.stdin.write(command + "\n")
            self._process.stdin.flush()
        except OSError:
            logger.warning("The voice process did not take the command.")

    def set_always(self, value: bool) -> None:
        self.always = value
        self._settings.write_text(
            json.dumps({"always_listen": value}), encoding="utf-8"
        )
        if value or self.running:
            self.send("on" if value else "off")

    def test(self) -> None:
        """Open the voice test; Jarvis does not listen meanwhile."""

        def work() -> None:
            if self._testing:
                return
            self._testing = True
            try:
                if self.running:
                    self._process.stdin.close()  # ends the voice process
                    self._process.wait(10)
                command = _command("openjarvis.home.voice_test")
                subprocess.run(command, cwd=get_config_dir())
            except (OSError, subprocess.TimeoutExpired):
                logger.warning("The voice test could not open.")
            finally:
                self._testing = False
            if self.always:
                self.send("on")  # with the microphone that the test chose

        threading.Thread(target=work, daemon=True).start()

    def keep_running(self) -> None:
        """Start listening again after a crash, but not in a tight loop."""
        if self.always and not self.running and not self._testing:
            if time.monotonic() - self._started > _RETRY_SECONDS or not self._started:
                self.send("on")


def run() -> None:
    """Show the icon and watch until the user quits."""
    import pystray

    language = load_config().tools.home_assistant.language
    words = _TEXT.get(language, _TEXT["en"])
    watcher = Watcher(_make_monitor)
    voice = VoiceHelper(get_config_dir() / "home_voice.json")
    has_voice = voice_installed()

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
        shown, pause = ("waiting", ""), threading.Event()
        while True:
            if has_voice:
                voice.keep_running()
            state, microphone = watcher.state, voice.state
            if (state, microphone) != shown:
                stopped = state == "stopped" and shown[0] != state
                shown = (state, microphone)
                try:
                    icon.icon = draw_icon(state)
                    icon.title = words[state]
                    icon.update_menu()
                    if stopped:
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
            item(
                lambda _: words[f"mic_{voice.state}"],
                None,
                enabled=False,
                visible=has_voice,
            ),
            item(
                words["talk"],
                lambda _icon, _item: voice.send("talk"),
                default=has_voice,
                visible=has_voice,
            ),
            item(
                lambda _: words["mute" if voice.always else "listen"],
                lambda _icon, _item: voice.set_always(not voice.always),
                visible=has_voice,
            ),
            item(words["test"], lambda _icon, _item: voice.test(), visible=has_voice),
            item(words["report"], lambda icon, _: report(icon), default=not has_voice),
            item(words["open"], lambda _icon, _item: open_home_assistant()),
            item(
                words["code"],
                lambda _icon, _item: launch("openjarvis.home.code_window", "--choose"),
                visible=lambda _: code_required(),
            ),
            item(
                words["memory"],
                lambda _icon, _item: launch("openjarvis.home.memory_window"),
                visible=has_voice,
            ),
            item(
                words["restart"],
                lambda _icon, _item: watcher.start(),
                visible=lambda _: watcher.state == "stopped",
            ),
            item(words["quit"], lambda icon, _: icon.stop()),
        ),
    ).run(setup=setup)


def _command(
    module: str = "openjarvis.home.tray", program: str = "pythonw.exe"
) -> list[str]:
    # pythonw has no console window. -P keeps the working folder off the import path.
    python = Path(sys.executable).with_name(program)
    return [str(python), "-P", "-m", module]


def launch(module: str = "openjarvis.home.tray", *arguments: str) -> None:
    """Start the icon, or a window, in its own process."""
    flags = getattr(subprocess, "DETACHED_PROCESS", 0)
    subprocess.Popen(
        [*_command(module), *arguments], cwd=get_config_dir(), creationflags=flags
    )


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
