"""The owner's code, needed for every change."""

import importlib.util
import json
import os
import shutil
import subprocess
import sys

import pytest

from openjarvis.core.config import HomeAssistantConfig
from openjarvis.home import code as code_module
from openjarvis.home.assistant import Assistant
from openjarvis.home.code import ChangeCode
from openjarvis.tools import home_assistant
from openjarvis.tools.home_assistant import HomeControlTool


@pytest.fixture
def saved(tmp_path):
    code = ChangeCode(tmp_path / "home_code.json")
    code.choose("lac bleu")
    return code


def test_the_code_itself_is_never_written(saved, tmp_path):
    assert "lac bleu" not in (tmp_path / "home_code.json").read_text()
    assert saved.check("lac bleu") and not saved.check("lac vert")
    with pytest.raises(ValueError):
        saved.choose("abc")


def test_five_wrong_codes_lock_even_the_right_one(saved, monkeypatch):
    for _ in range(4):
        assert not saved.check("non")
    assert saved.check("lac bleu")  # a right code starts the count again
    for _ in range(5):
        assert not saved.check("non")
    assert not saved.check("lac bleu")
    later = code_module.time.time() + 15 * 60 + 1
    monkeypatch.setattr(code_module.time, "time", lambda: later)
    assert saved.check("lac bleu")


@pytest.fixture
def locked_tool(monkeypatch):
    sent = []

    class Client:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def call_service(self, *service):
            sent.append(service)

    monkeypatch.setattr(
        home_assistant.HomeAssistantClient, "from_credentials", classmethod(Client)
    )
    monkeypatch.setattr(Client, "__init__", lambda self, _cls=None: None)
    monkeypatch.setattr(home_assistant, "required", lambda: True)
    monkeypatch.setattr(home_assistant, "_load_settings", HomeAssistantConfig)
    monkeypatch.setattr(home_assistant, "change_question", lambda *_: "Turn on?")
    return sent


@pytest.mark.parametrize("is_set, answer", [(False, True), (True, False), (True, True)])
def test_the_tool_itself_refuses_without_the_code(
    locked_tool, monkeypatch, is_set, answer
):
    monkeypatch.setattr(ChangeCode, "is_set", property(lambda self: is_set))
    monkeypatch.setattr(home_assistant, "approve", lambda question: answer)
    result = HomeControlTool().execute(entity_id="light.hall", action="turn_on")
    allowed = is_set and answer
    assert result.success is allowed
    assert bool(locked_tool) is allowed


def test_only_the_change_tool_skips_the_spoken_question(monkeypatch):
    monkeypatch.setattr("openjarvis.home.assistant.required", lambda: True)
    asked = []
    jarvis = Assistant(lambda question: asked.append(question) or False)
    assert jarvis._confirm("Allow execution of tool 'home_control' with args {}?")
    assert not jarvis._confirm(
        """Allow execution of tool 'shell' with args {'x': "'home_control'"}?"""
    )
    assert len(asked) == 1
    monkeypatch.setattr("openjarvis.home.assistant.approve", lambda question: False)
    assert not jarvis._ask_person("Forget everything?")
    assert len(asked) == 1


def test_no_code_or_no_screen_means_no(saved, tmp_path, monkeypatch):
    monkeypatch.setattr(code_module, "get_config_dir", lambda: tmp_path)
    monkeypatch.delenv("DISPLAY", raising=False)
    if sys.platform.startswith("linux"):
        assert not code_module.approve("Turn on?")
    (tmp_path / "home_code.json").unlink()
    monkeypatch.setattr(code_module.subprocess, "run", None)  # must not be reached
    assert not code_module.approve("Turn on?")


@pytest.mark.skipif(
    not (
        shutil.which("xvfb-run")
        and shutil.which("xdotool")
        and importlib.util.find_spec("tkinter")
    ),
    reason="needs a virtual screen",
)
@pytest.mark.parametrize("typed, status", [("lac bleu", 10), ("autre", 0)])
def test_the_window_answers_with_its_exit_code(tmp_path, typed, status):
    ChangeCode(tmp_path / "home_code.json").choose("lac bleu")
    script = (
        f"{sys.executable} -m openjarvis.home.code_window < question & window=$!; "
        f"sleep 3; xdotool type '{typed}'; xdotool key Return; sleep 1; "
        "xdotool key Escape; wait $window"
    )
    (tmp_path / "question").write_text("Allumer la lumière « Garage » ?", "utf-8")
    done = subprocess.run(
        ["xvfb-run", "-a", "bash", "-c", script],
        cwd=tmp_path,
        env={**os.environ, "OPENJARVIS_HOME": str(tmp_path)},
        timeout=60,
    )
    assert done.returncode == status
    assert json.loads((tmp_path / "home_code.json").read_text())["failures"] == (
        status == 0
    )
