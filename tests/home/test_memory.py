"""Who is talking, what is remembered, and how it is erased."""

from datetime import datetime, timedelta

import pytest

from openjarvis.home import online
from openjarvis.home.assistant import Assistant
from openjarvis.home.memory import FILE_NAME, Memory, introduction

NOW = datetime(2026, 1, 10, 9, 0)


@pytest.mark.parametrize(
    ("heard", "name"),
    [
        ("Je m'appelle Marie.", "Marie"),
        ("Bonjour, moi c'est Jean-Guy Roy", "Jean-Guy Roy"),
        ("C'est Marie qui parle", "Marie"),
        ("Je te présente Élodie", "Élodie"),
        ("C'est Noël demain", None),
        ("Moi, c'est correct", None),
        ("Marie est partie", None),
        ("Comment je m'appelle ?", None),
    ],
)
def test_a_name_is_heard_only_when_it_is_given(heard, name):
    found = introduction(heard)
    assert (found and found[0]) == name


@pytest.mark.parametrize(
    ("heard", "name"),
    [
        ("Marie.", "Marie"),
        ("C'est Marie !", "Marie"),
        ("Oui, bonjour, c'est Marie", "Marie"),
        ("Personne", None),
        ("Est-ce que tout va bien ?", None),
        ("Allume le garage", None),
    ],
)
def test_a_bare_name_counts_after_the_question(heard, name):
    found = introduction(heard, expected=True)
    assert (found and found[0]) == name


@pytest.fixture
def talk(monkeypatch, tmp_path):
    monkeypatch.setattr("openjarvis.home.assistant.get_config_dir", lambda: tmp_path)
    monkeypatch.setattr(online, "saved_key", lambda: None)
    config = __import__("openjarvis.core.config", fromlist=["x"]).JarvisConfig()
    config.tools.home_assistant.language = "fr"
    config.tools.home_assistant.memory_days = 90
    monkeypatch.setattr("openjarvis.home.assistant.load_config", lambda: config)
    clock, answers = [NOW], []

    def make(confirm=lambda question: True):
        assistant = Assistant(confirm, clock=lambda: clock[0])

        def ask_local(history, text):
            answers.append((text, assistant._context(text), len(history)))
            return "D'accord."

        monkeypatch.setattr(assistant, "_ask_local", ask_local)
        return assistant

    return make, clock, answers, tmp_path / FILE_NAME


def test_it_asks_who_is_talking_once(talk):
    make, clock, answers, _ = talk
    jarvis = make()
    assert jarvis.ask("Bonjour") == "Bonjour ! À qui je parle ?"
    assert jarvis.ask("Daniel") == "Enchantée, Daniel ! Comment ça va ?"
    assert jarvis.ask("Ça va bien") == "D'accord."
    assert "Tu parles avec Daniel" in answers[-1][1]
    assert jarvis.ask("Salut") == "Salut Daniel ! Comment ça va ?"
    clock[0] += timedelta(hours=5)
    assert jarvis.ask("Bonsoir") == "Bonsoir ! À qui je parle ?"
    assert jarvis.ask("C'est Daniell").startswith("Contente de t'entendre, Daniel")


def test_an_unknown_person_gets_an_answer_and_one_question(talk):
    make, _, answers, file = talk
    jarvis = make()
    assert jarvis.ask("Raconte une blague").endswith("Au fait, à qui je parle ?")
    assert jarvis.ask("Une autre blague") == "D'accord."
    assert "N'invente jamais de nom" in answers[-1][1]
    assert not file.exists()  # nothing is kept about someone unknown


def test_words_are_remembered_after_a_restart_for_that_person_only(talk):
    make, clock, answers, _ = talk
    jarvis = make()
    jarvis.ask("Je m'appelle Daniel")
    assert jarvis.ask("Souviens-toi que j'ai deux chiens").startswith("C'est noté")
    jarvis.ask("Ma soeur s'appelle Julie")
    jarvis.ask("On prépare le voyage en Gaspésie")
    clock[0] += timedelta(days=1)
    jarvis = make()
    jarvis.ask("Moi c'est Daniel")
    jarvis.ask("De quoi on a parlé hier ?")
    context = answers[-1][1]
    assert "j'ai deux chiens" in context and "Julie" in context
    assert "Gaspésie" in context
    jarvis.ask("Je te présente Marie")
    jarvis.ask("Parle-moi du voyage en Gaspésie")
    text, context, history = answers[-1]
    assert history == 0 and "chiens" not in context and "voyage" not in context


def test_an_old_state_of_the_building_is_not_kept(talk):
    make, _, _, _ = talk
    jarvis = make()
    jarvis.ask("Moi c'est Daniel")

    def with_tools(history, text):
        jarvis._used_tools = True
        return "Il fait 19 °C."

    jarvis._ask_local = with_tools
    jarvis.ask("Quelle température dans le garage ?")
    talks = jarvis._memory.recall("Daniel", "température garage", NOW)
    assert talks[0]["answer"] == ""


def test_forgetting_needs_a_yes(talk):
    make, _, _, file = talk
    jarvis = make(confirm=lambda question: False)
    jarvis.ask("Moi c'est Daniel")
    assert jarvis.ask("Oublie tout") == "D'accord, je n'oublie rien."
    assert jarvis._memory.people() == ["Daniel"]
    jarvis._ask_person = lambda question: True
    jarvis.ask("Je te présente Marie")
    assert jarvis.ask("Oublie Daniel").startswith("C'est fait")
    assert jarvis._memory.people() == ["Marie"]
    assert jarvis.ask("Efface ta mémoire").startswith("C'est fait")
    assert not file.exists()


def test_old_conversations_expire_and_zero_days_writes_nothing(tmp_path):
    memory = Memory(tmp_path / FILE_NAME, 90)
    memory.meet("Marie", NOW)
    memory.keep_talk("Marie", "vieille question", "oui", NOW - timedelta(days=91))
    memory.expire(NOW)
    assert memory.recall("Marie", "vieille question", NOW) == []
    unsaved = Memory(tmp_path / "other.json", 0)
    unsaved.meet("Marie", NOW)
    assert unsaved.people() == ["Marie"] and not (tmp_path / "other.json").exists()


def test_a_damaged_file_is_set_aside(tmp_path):
    path = tmp_path / FILE_NAME
    path.write_text("{", encoding="utf-8")
    assert Memory(path, 90).people() == []
    assert path.with_suffix(".damaged").exists()


def test_it_is_someone_without_being_asked(talk):
    make, _, _, _ = talk
    jarvis = make()
    assert jarvis.ask("C'est Noël") != jarvis._say["new"].format(name="Noël")
    jarvis = make()
    assert jarvis.ask("C'est Daniel").startswith("Enchantée, Daniel")
    jarvis.ask("C'est Québec")
    assert jarvis._speaker == "Daniel"  # not a new person in mid-conversation
    jarvis.ask("Je te présente Marie")
    assert jarvis.ask("C'est Daniel").startswith("Contente de t'entendre, Daniel")


def test_a_new_greeting_or_a_question_about_oneself_asks_the_name_again(talk):
    make, _, answers, _ = talk
    jarvis = make()
    jarvis.ask("Raconte une blague")
    assert jarvis.ask("Bonjour").endswith("À qui je parle ?")
    assert jarvis.ask("Qu'est-ce que tu sais sur moi ?") == "À qui je parle ?"
    assert len(answers) == 1  # a model would make something up
    assert jarvis.ask("Daniel").startswith("Enchantée")
