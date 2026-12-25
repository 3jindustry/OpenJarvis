"""Claude in the conversation: only with the owner's key, same confirmations."""

from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from openjarvis.cli import home_cmd
from openjarvis.core.types import Message, Role, ToolResult
from openjarvis.home import online
from openjarvis.home.assistant import Assistant


def _text(text):
    return SimpleNamespace(type="text", text=text)


def _reply(reason, *content):
    return SimpleNamespace(stop_reason=reason, content=list(content))


class _Executor:
    def __init__(self):
        self.calls = []

    def begin_session(self, content):
        self.seeded = content

    def get_openai_tools(self):
        function = {"name": "home_status", "description": "d", "parameters": {}}
        return [{"type": "function", "function": function}]

    def execute(self, call):
        self.calls.append((call.name, call.arguments))
        return ToolResult(tool_name=call.name, content="21 °C", success=True)


def _answer(monkeypatch, *replies):
    sent, replies = [], list(replies)

    def create(**kwargs):
        sent.append({**kwargs, "messages": list(kwargs["messages"])})
        return replies.pop(0)

    client = SimpleNamespace(
        beta=SimpleNamespace(messages=SimpleNamespace(create=create))
    )
    monkeypatch.setattr(online, "_client", lambda key: client)
    executor = _Executor()
    return online.OnlineAnswer("key", "claude-test", executor), executor, sent


def test_tool_then_answer(monkeypatch):
    thinking = SimpleNamespace(type="thinking", thinking="", signature="s")
    use = SimpleNamespace(type="tool_use", id="t1", name="home_status", input={})
    answer, executor, sent = _answer(
        monkeypatch,
        _reply("tool_use", thinking, use),
        _reply("end_turn", _text("Il fait 21.")),
    )
    history = [
        Message(role=Role.USER, content="Salut"),
        Message(role=Role.ASSISTANT, content="Salut !"),
    ]
    assert answer.ask("system", history, "Quelle température ?") == "Il fait 21."
    assert executor.calls == [("home_status", "{}")]
    last = sent[1]["messages"]
    assert [m["role"] for m in last[:3]] == ["user", "assistant", "user"]
    assert last[3]["content"] == [thinking, use]
    assert last[4]["content"][0]["tool_use_id"] == "t1"


@pytest.mark.parametrize("reason", ["refusal", "max_tokens"])
def test_an_unfinished_answer_is_an_error(monkeypatch, reason):
    answer, _, _ = _answer(monkeypatch, _reply(reason, _text("Il")))
    with pytest.raises(online.OnlineError):
        answer.ask("system", [], "Bonjour ?")


@pytest.fixture
def talk(monkeypatch):
    assistant = Assistant(lambda question: False)
    used = []
    monkeypatch.setattr(
        assistant, "_ask_local", lambda history, text: used.append("local") or "ok"
    )

    def ask_online(key, history, text):
        used.append("online")
        if text == "panne":
            raise ConnectionError
        return "ok"

    monkeypatch.setattr(assistant, "_ask_online", ask_online)
    return assistant, used


def test_nothing_goes_online_without_a_key(monkeypatch, talk):
    assistant, used = talk
    monkeypatch.setattr(online, "saved_key", lambda: None)
    assistant.ask("Raconte une blague")
    assert used == ["local"]


def test_the_local_model_answers_when_claude_cannot(monkeypatch, talk):
    assistant, used = talk
    monkeypatch.setattr(online, "saved_key", lambda: "key")
    assistant.ask("Raconte une blague")
    assert used == ["online"]
    assistant.ask("panne")
    assert used == ["online", "online", "local"]


def test_the_key_is_checked_saved_and_never_shown(monkeypatch):
    key, saved, checked = "sk-ant-api03-SECRET_x", [], []
    monkeypatch.setattr(home_cmd, "_clipboard", lambda *, clear=False: key)
    monkeypatch.setattr(online, "check_key", lambda k, m: checked.append((k, m)))
    monkeypatch.setattr(
        "openjarvis.core.credentials.save_credential", lambda *a: saved.append(a)
    )
    result = CliRunner().invoke(home_cmd.home, ["online"])
    assert result.exit_code == 0 and key not in result.output
    assert saved == [("home_online", online.KEY, key)] and checked[0][0] == key


@pytest.mark.parametrize("copied", ["bonjour", "", "sk-ant-admin01-abc"])
def test_anything_but_a_claude_key_is_refused(monkeypatch, copied):
    monkeypatch.setattr(home_cmd, "_clipboard", lambda *, clear=False: copied)
    result = CliRunner().invoke(home_cmd.home, ["online"])
    assert result.exit_code == 1 and "No Claude API key" in result.output
