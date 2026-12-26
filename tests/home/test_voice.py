"""Calling Jarvis by voice, with a fake microphone, speech models and bubble."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

np = pytest.importorskip("numpy")

from openjarvis.home import assistant, changes, listening  # noqa: E402
from openjarvis.home.listening import (  # noqa: E402
    BLOCK,
    Ear,
    Recognizer,
    after_wake_word,
    is_yes,
)
from openjarvis.home.voice import _TEXT, Voice, spoken  # noqa: E402
from openjarvis.home.voice_test import compare  # noqa: E402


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


def _ear(*parts):
    """An ear that hears (loudness, blocks) parts; loud enough is a voice."""
    ear = Ear(voiced=lambda block: abs(int(block[0])) >= 300)
    for loudness, count in parts:
        for _ in range(count):
            ear.hear(np.full(BLOCK, loudness, dtype=np.int16))
    return ear


def test_ear_cuts_one_utterance_with_its_beginning():
    samples = _ear((20, 40), (3000, 30), (20, 60)).next_utterance()
    blocks = len(samples) // BLOCK
    assert 30 + 10 < blocks < 30 + 45  # speech, a little before, the final silence


def test_ear_gives_up_when_nobody_speaks():
    assert _ear((20, 500)).next_utterance(wait_seconds=2) is None
    # A single click is not a voice.
    click = _ear((20, 20), (9000, 1), (20, 500))
    assert click.next_utterance(wait_seconds=2) is None


def test_a_quieter_television_does_not_hold_the_sentence_open():
    samples = _ear((400, 0), (4000, 30), (400, 400)).next_utterance()
    assert len(samples) // BLOCK < 60


def _loud(samples):
    return bool((samples == 5000).sum() >= 10 * BLOCK)


def test_the_name_is_found_in_the_middle_of_other_talk():
    ear, called = _ear((1000, 300), (5000, 12), (4000, 40), (20, 60)), []
    samples = ear.wait_for_call(_loud, lambda: False, lambda: called.append(1))
    assert called == [1]
    assert _loud(samples) and (samples == 4000).sum() == 40 * BLOCK


def test_nothing_is_lost_while_a_slow_check_runs():
    ear, checks = _ear((1000, 20)), []

    def named(samples):
        if not checks:  # the call comes while the first check is still running
            for loudness, count in ((5000, 12), (4000, 30), (20, 40)):
                for _ in range(count):
                    ear.hear(np.full(BLOCK, loudness, dtype=np.int16))
        checks.append(1)
        return _loud(samples)

    samples = ear.wait_for_call(named, lambda: False)
    assert _loud(samples) and (samples == 4000).sum() == 30 * BLOCK


def test_a_silent_driver_is_an_error(monkeypatch):
    monkeypatch.setattr("openjarvis.home.listening._NO_SOUND_SECONDS", 0.01)
    with pytest.raises(OSError):
        _ear().next_utterance()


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

    def wait_for_call(self, named, interrupted, on_call):
        heard = self.utterances.pop(0)
        if not named(heard):
            return None
        on_call()
        return heard


class _Recognizer:
    named = staticmethod(
        lambda heard: after_wake_word(heard, anywhere=True) is not None
    )
    question = staticmethod(lambda heard: after_wake_word(heard, anywhere=True))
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


def test_the_name_alone_is_answered_aloud():
    voice, _, mouth, _ = _voice("Jarvis", None, "ça va ?")
    voice.command("on")
    voice._turn()
    assert mouth.said == ["Oui ?", "réponse à « ça va ? »"]


def test_other_talk_is_ignored():
    voice, _, mouth, bubble = _voice("Passe-moi le sel")
    voice.command("on")
    voice._turn()
    assert mouth.said == [] and bubble.shown == []


def test_call_shows_at_once_that_jarvis_listens():
    voice, _, _, bubble = _voice("on jasait, Jarvis, ça va ?")
    voice.command("on")
    voice._turn()
    assert bubble.shown[0] == _TEXT["fr"]["listening"]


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


def test_question_falls_back_to_the_model_that_heard_the_name(monkeypatch):
    speech = SimpleNamespace(language="fr", model="big", wake_word_model="parakeet")
    recognizer = Recognizer(speech)
    heard = {"big": "J'envie ferme la porte", "parakeet": "Jarvi ferme la porte"}
    monkeypatch.setattr(recognizer, "transcribe", lambda name, samples: heard[name])
    sound = np.ones(BLOCK * 10, np.int16)
    assert recognizer.named(sound) and recognizer.question(sound) == "ferme la porte"
    heard["parakeet"] = "rien"
    assert not recognizer.named(sound) and recognizer.question(sound) == ""


@pytest.mark.parametrize(
    ("heard", "question"),
    [
        ("il a dit que oui. Jarvis, ferme la porte", "ferme la porte"),
        ("Jarvi. Jarvis, ferme la porte", "ferme la porte"),
        ("on mange bientôt bonjour Jarvis", "bonjour"),
        ("on mange bientôt Jarbi", ""),
        ("j'ai vu le char vide", None),
        ("passe-moi le jarre de vis", None),
        ("j'avais envie", None),
    ],
)
def test_the_name_anywhere(heard, question):
    assert after_wake_word(heard, anywhere=True) == question


def test_voice_test_picks_the_microphone_that_understands():
    said = ["Jarvis, ferme la porte", "Jarvis !"]
    recognizer = SimpleNamespace(transcribe=lambda model, sound: said[sound[0]])
    near = [np.array([0]), np.array([1])]
    far = [np.array([1]), np.array([1])]
    result = compare({"far": far, "near": near}, said, recognizer, ["parakeet"])
    assert result["best"] == "near"
    assert result["microphones"]["near"]["models"]["parakeet"]["named"] == 2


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


def test_a_model_that_is_still_starting_is_tried_again():
    voice, *_ = _voice()

    def starting():
        raise RuntimeError

    voice._assistant = SimpleNamespace(prepare=starting)
    assert voice.prepare() is False
    voice._assistant.prepare = lambda: None
    assert voice.prepare() is True


def test_an_unexpected_speech_model_is_not_unpacked(tmp_path, monkeypatch):
    monkeypatch.setattr(listening, "get_config_dir", lambda: tmp_path)
    monkeypatch.setattr(
        listening.urllib.request,
        "urlretrieve",
        lambda url, path: path.write_bytes(b"something else"),
    )
    with pytest.raises(OSError, match="not the expected one"):
        listening.parakeet_folder()
    assert list((tmp_path / "models").iterdir()) == []
