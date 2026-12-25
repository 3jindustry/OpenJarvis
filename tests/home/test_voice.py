"""Calling Jarvis by voice, with a fake microphone, speech models and bubble."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

np = pytest.importorskip("numpy")

from openjarvis.home import assistant, changes  # noqa: E402
from openjarvis.home.listening import (  # noqa: E402
    BLOCK,
    SAMPLE_RATE,
    Ear,
    Recognizer,
    after_wake_word,
    is_yes,
)
from openjarvis.home.voice import _TEXT, Voice, spoken  # noqa: E402


@pytest.mark.parametrize(
    ("heard", "question"),
    [
        ("Jarvis, est-ce que tout est correct ?", "est-ce que tout est correct ?"),
        ("Hey Jarvis allume le garage", "allume le garage"),
        ("Écoute, Jarvis. Ça va ?", "Ça va ?"),
        ("Jarvis.", ""),
        ("Hey Jarvis", ""),
        ("Bonjour, Jarvis !", "Bonjour"),
        ("J'arvis, bonjour", "bonjour"),
        ("J'arvie est-ce que ça va ?", "est-ce que ça va ?"),
        ("J'arrive dans cinq minutes", None),
        ("On parlait hier soir de Jarvis dans le film", None),
        ("Le service est bon", None),
        ("", None),
    ],
)
def test_wake_word(heard, question):
    assert after_wake_word(heard) == question


def test_only_a_clear_yes_is_a_yes():
    assert all(is_yes(t) for t in ("Oui.", "D'accord !", "Vas-y", "Yes"))
    for text in ("Non", "", "Oui mais pas tout de suite", "Pas correct", "Attends"):
        assert not is_yes(text)


def test_spoken_text_has_no_formatting():
    assert spoken("**Oui** : 21 °C\n- `ok`") == "Oui : 21 degrés - ok"


class _Stream:
    read_available = 0

    def __init__(self, loudness):
        self._loudness = iter(loudness)

    def read(self, count):
        amplitude = next(self._loudness)
        block = np.full((count, 1), amplitude, dtype=np.int16)
        block[::2] *= -1
        return block, False


def test_ear_cuts_one_utterance_with_its_beginning():
    stream = _Stream([20] * 40 + [3000] * 30 + [20] * 60)
    samples = Ear(stream).next_utterance()
    blocks = len(samples) // BLOCK
    assert 30 + 10 < blocks < 30 + 45  # speech, a little before, the final silence


def test_ear_gives_up_when_nobody_speaks():
    assert Ear(_Stream([20] * 500)).next_utterance(wait_seconds=2) is None
    # A single click is not a voice.
    click = _Stream([20] * 20 + [9000] + [20] * 500)
    assert Ear(click).next_utterance(wait_seconds=2) is None


def test_ear_gets_used_to_steady_noise():
    ear = Ear(_Stream([900] * 5000))
    limit = 15 * SAMPLE_RATE + BLOCK
    assert len(ear.next_utterance()) <= limit
    assert ear.next_utterance(wait_seconds=2) is None


class _Ear:
    def __init__(self, utterances):
        self.utterances = list(utterances)
        self.is_open = False

    def open(self):
        self.is_open = True

    def close(self):
        self.is_open = False

    def flush(self):
        pass

    def next_utterance(self, interrupted=None, wait_seconds=None):
        return self.utterances.pop(0)


class _Recognizer:
    called = staticmethod(after_wake_word)
    text = staticmethod(lambda samples: samples)


class _Mouth:
    def __init__(self):
        self.said = []

    def chime(self):
        pass

    def say(self, text):
        self.said.append(text)


class _Bubble:
    dismissed = False
    answer = None

    def __init__(self):
        self.shown = []

    def reset(self):
        pass

    def show(self, state, text, heard=""):
        self.shown.append(text)

    def ask(self, question):
        self.shown.append(question)

    def hide(self, seconds):
        self.shown.append("hidden")


class _Assistant:
    def __init__(self, confirm):
        self._confirm = confirm

    def ask(self, text):
        if text.startswith("allume"):
            return "fait" if self._confirm("Allumer ?") else "annulé"
        return f"réponse à « {text} »"


def _voice(*utterances):
    ear, mouth, bubble = _Ear(utterances), _Mouth(), _Bubble()
    voice = Voice(
        ear=ear,
        recognizer=_Recognizer(),
        mouth=mouth,
        make_assistant=_Assistant,
        bubble=bubble,
        words=_TEXT["fr"],
    )
    return voice, ear, mouth, bubble


def test_question_in_the_same_breath():
    voice, _, mouth, bubble = _voice("Jarvis, ça va ?")
    voice.command("on")
    voice._turn()
    assert mouth.said == ["réponse à « ça va ? »"]
    assert bubble.shown[-1] == "hidden"


def test_name_first_then_question():
    voice, _, mouth, _ = _voice("Jarvis", "ça va ?")
    voice.command("on")
    voice._turn()
    assert mouth.said == ["réponse à « ça va ? »"]


def test_other_talk_is_ignored():
    voice, _, mouth, bubble = _voice("Passe-moi le sel")
    voice.command("on")
    voice._turn()
    assert mouth.said == [] and bubble.shown == []


@pytest.mark.parametrize(("reply", "result"), [("Oui", "fait"), (None, "annulé")])
def test_a_change_needs_a_spoken_yes(reply, result):
    voice, _, mouth, _ = _voice("Jarvis, allume le garage", reply)
    voice.command("on")
    voice._turn()
    assert mouth.said == ["Allumer ?", result]


def test_click_works_with_the_microphone_off_then_closes_it():
    voice, ear, mouth, _ = _voice("ça va ?")
    voice.command("talk")
    voice._turn()
    assert mouth.said == ["réponse à « ça va ? »"]
    voice.command("close")
    voice._turn()
    assert ear.is_open is False


def test_confirmation_is_a_plain_question(monkeypatch):
    monkeypatch.setattr(changes, "_device_name", lambda entity_id: "Garage")
    prompt = (
        "Allow execution of tool 'home_control' with args "
        "{'entity_id': 'light.g', 'action': 'turn_on'}?"
    )
    assert assistant.plain_question(prompt, "fr") == "Allumer la lumière « Garage » ?"
    switch = prompt.replace("light.g", "switch.g")
    question = assistant.plain_question(switch, "fr")
    assert question == "Allumer l'interrupteur « Garage » ?"
    other = "Allow execution of tool 'shell' with args {}?"
    assert assistant.plain_question(other, "fr") == other


@pytest.mark.parametrize(
    ("wake_model", "used"), [("base", ["base", "small"]), ("small", ["small"])]
)
def test_one_model_is_not_run_twice(monkeypatch, wake_model, used):
    speech = SimpleNamespace(language="fr", model="small", wake_word_model=wake_model)
    recognizer, seen = Recognizer(speech), []

    def text(size, samples):
        seen.append(size)
        return "Jarvis, ça va ?"

    monkeypatch.setattr(recognizer, "_text", text)
    assert recognizer.called(np.zeros(SAMPLE_RATE, np.int16)) == "ça va ?"
    assert seen == used


def test_jarvis_listens_again_after_asking_something():
    voice, _, mouth, _ = _voice("Jarvis, qui es-tu ?", "Jarvis, une blague", "Passe")
    voice._assistant = SimpleNamespace(
        ask=lambda text: "Et toi ?" if "qui" in text else f"voici {text}"
    )
    voice.command("on")
    voice._turn()
    assert mouth.said == ["Et toi ?", "voici une blague"]


def test_no_reply_ends_the_conversation():
    voice, _, mouth, bubble = _voice("Jarvis, allo", None)
    voice._assistant = SimpleNamespace(ask=lambda text: "À qui je parle ?")
    voice.command("on")
    voice._turn()
    assert mouth.said == ["À qui je parle ?"] and bubble.shown[-1] == "hidden"
