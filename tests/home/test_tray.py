"""The icon near the clock: drawing, states, and one watcher at a time."""

from __future__ import annotations

import sys
import threading
import time
from io import StringIO
from types import SimpleNamespace

import pytest

pytest.importorskip("PIL")

from openjarvis.home import tray
from openjarvis.home.artwork import draw_icon
from openjarvis.home.client import HomeAssistantAuthError, HomeAssistantError
from openjarvis.home.monitor import single_watcher


def _wait_for(watcher, state):
    deadline = time.monotonic() + 5
    while watcher.state != state and time.monotonic() < deadline:
        time.sleep(0.01)
    assert watcher.state == state


class _Client:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass


class _Monitor:
    def __init__(self, outcomes):
        self.connected = False
        self._outcomes = outcomes

    def run(self):
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        self.connected = True
        outcome.wait(10)


@pytest.fixture(autouse=True)
def _client(monkeypatch):
    monkeypatch.setattr(
        tray.HomeAssistantClient, "from_credentials", classmethod(lambda c: _Client())
    )
    monkeypatch.setattr(tray, "_RETRY_SECONDS", 0.01)


@pytest.mark.parametrize("state", ["on", "waiting", "stopped"])
def test_icon_is_drawn_for_each_state(state):
    image = draw_icon(state, 32)
    assert image.size == (32, 32)
    assert image.getpixel((0, 0))[3] == 0  # transparent corner


def test_watcher_restarts_after_an_unexpected_error():
    hold = threading.Event()
    outcomes = [RuntimeError("bug"), hold]
    watcher = tray.Watcher(lambda client: _Monitor(outcomes))
    assert watcher.state == "waiting"
    watcher.start()
    _wait_for(watcher, "on")
    hold.set()


def test_watcher_stops_on_a_refused_token_and_can_be_restarted():
    hold = threading.Event()
    outcomes = [HomeAssistantAuthError("refused"), hold]
    watcher = tray.Watcher(lambda client: _Monitor(outcomes))
    watcher.start()
    _wait_for(watcher, "stopped")
    watcher._thread.join(5)
    watcher.start()
    _wait_for(watcher, "on")
    hold.set()


def test_only_one_watcher(tmp_path):
    with single_watcher(tmp_path):
        with pytest.raises(HomeAssistantError, match="already"):
            single_watcher(tmp_path)
    single_watcher(tmp_path).release()


def test_quit_leaves_nothing_that_keeps_the_process_alive(monkeypatch):
    """pystray runs ``setup`` in a non-daemon thread, so it must return."""
    icons = []

    class Icon:
        def __init__(self, name, icon, title, menu):
            icons.append(self)

        def run(self, setup):
            setup(self)

        def update_menu(self):
            pass

    def menu(*items):
        return items

    menu.SEPARATOR = None
    fake = SimpleNamespace(Icon=Icon, Menu=menu, MenuItem=lambda *a, **k: a)
    monkeypatch.setitem(sys.modules, "pystray", fake)
    hold = threading.Event()
    monkeypatch.setattr(tray, "_make_monitor", lambda client: _Monitor([hold]))
    before = set(threading.enumerate())
    tray.run()
    assert icons[0].visible is True
    assert all(t.daemon for t in set(threading.enumerate()) - before)
    hold.set()


class _Process:
    def __init__(self):
        self.stdin, self.stdout, self.code = StringIO(), [], None

    def poll(self):
        return self.code


@pytest.fixture
def processes(monkeypatch):
    started = []

    def popen(*args, **kwargs):
        started.append(_Process())
        return started[-1]

    monkeypatch.setattr(tray.subprocess, "Popen", popen)
    return started


def test_microphone_stays_off_until_chosen_and_choice_is_kept(tmp_path, processes):
    settings = tmp_path / "voice.json"
    helper = tray.VoiceHelper(settings)
    helper.keep_running()
    assert processes == []
    helper.set_always(True)
    assert processes[0].stdin.getvalue() == "on\n"
    assert tray.VoiceHelper(settings).always is True
    helper.set_always(False)
    assert processes[0].stdin.getvalue() == "on\noff\n"
    assert tray.VoiceHelper(settings).always is False


def test_voice_restarts_after_a_crash(tmp_path, processes):
    helper = tray.VoiceHelper(tmp_path / "voice.json")
    helper.set_always(True)
    processes[0].code = 1
    time.sleep(0.02)
    helper.keep_running()
    assert processes[1].stdin.getvalue() == "on\n"
