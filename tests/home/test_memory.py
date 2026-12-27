"""Who is talking, what is remembered, and how it is erased."""

import json
from datetime import datetime, timedelta

import pytest

from openjarvis.home import online
from openjarvis.home.assistant import Assistant
from openjarvis.home.memory import FILE_NAME, Memory, introduction
from openjarvis.home.names import says_name_badly, sounds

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


@pytest.mark.parametrize(
    ("said", "kept"),
    [
        ("Souviens-toi que j'ai deux chiens.", "j'ai deux chiens."),
        ("Peux-tu te souvenir que j'ai deux chiens ?", "j'ai deux chiens ?"),
        ("Je veux que tu te souviennes que la clé est ici", "la clé est ici"),
        ("J'aimerais que tu retiennes que c'est lundi", "c'est lundi"),
        ("Oui, souviens-toi que c'est lundi", "c'est lundi"),
        ("Apprends que le ménage est le lundi.", "le ménage est le lundi."),
        ("Mon chien s'appelle Rex.", "Mon chien s'appelle Rex."),
        ("J'ai deux chiens.", "J'ai deux chiens."),
        ("Ma blonde, c'est Julie.", "Ma blonde, c'est Julie."),
        ("Non, la pompe est au sous-sol.", "la pompe est au sous-sol."),
        ("Allume ma lumière", None),
        ("Est-ce que mon chien est dehors ?", None),
        ("Non merci", None),
        ("Il fait beau aujourd'hui", None),
    ],
)
def test_what_is_learned(tmp_path, said, kept):
    memory = Memory(tmp_path / FILE_NAME, 90)
    memory.meet("Marie", NOW)
    memory.keep_fact("Marie", said, NOW)
    assert [fact["text"] for fact in memory.facts("Marie")] == ([kept] if kept else [])


def test_a_badly_said_name_is_tried_differently_until_a_yes(talk):
    make, _, answers, _ = talk
    jarvis = make()
    jarvis.ask("Moi c'est Jordan")
    assert jarvis.aloud("Salut Jordan !") == "Salut Djordane !"
    assert "mieux" in jarvis.ask("Tu prononces mal mon nom")
    assert jarvis.aloud("Jordan") == "Jordane"
    assert "mieux" in jarvis.ask("Non, pas encore")
    assert jarvis.aloud("Jordan") == "Djordan"
    assert jarvis.ask("Oui") == "Parfait, je m'en souviens."
    assert make().aloud("Jordan, ici Jarvis") == "Djordan, ici Djarvisse"
    assert answers == []  # never left to the language model


def test_every_way_was_tried(talk):
    make, *_ = talk
    jarvis = make()
    jarvis.ask("Moi c'est Marie")
    assert sounds("Marie") == ["Marie"]
    assert sounds("Jonathan")[0] == "Jonatan"  # French, not "Djonatane"
    assert "désolée" in jarvis.ask("Mon nom est mal prononcé")
    assert not says_name_badly("Tu prononces bien le français")
    jarvis.ask("Moi c'est Edith")
    assert "mieux" in jarvis.ask("Tu prononces mal mon nom")
    assert "désolée" in jarvis.ask("Non")


def test_a_restart_does_not_forget_who_is_talking(talk):
    make, clock, *_ = talk
    jarvis = make()
    jarvis.ask("Moi c'est Daniel")
    jarvis.ask("Ça va bien, toi ?")
    clock[0] += timedelta(minutes=5)
    assert make()._speaker == "Daniel"
    clock[0] += timedelta(hours=2)
    assert make()._speaker == ""


def test_only_questions_about_the_building_read_it(talk):
    from openjarvis.core.types import Message, Role

    make, *_ = talk
    about = make()._about_building
    assert about([], "Est-ce que tout est correct ?")
    assert about([], "Y fait-tu frette dans l'atelier ?")
    assert not about([], "Elle est bonne, ta blague")
    assert not about([], "Mon garçon commence l'école lundi")
    before = [Message(role=Role.USER, content="Quelle température au garage ?")]
    assert about(before, "Et dans l'autre ?")


def test_a_conversation_gets_no_tools_unless_it_claims_a_state(talk):
    make, *_ = talk
    jarvis = make()
    said = ["Je m'occupe du château, et toi ?", "La lumière est allumée."]
    jarvis._engine = type(
        "Engine", (), {"generate": lambda self, *_, **__: {"content": said.pop(0)}}
    )()
    jarvis._model, jarvis._agent, runs = "m", None, []

    class Agent:
        def run(self, question, context):
            runs.append(question)
            return type("R", (), {"content": "Vérifié.", "tool_results": [1]})()

    jarvis._agent = Agent()
    ask_local = Assistant._ask_local.__get__(jarvis)
    assert ask_local([], "Tu fais quoi ?").startswith("Je m'occupe")
    assert runs == []
    assert ask_local([], "Tu fais quoi ?") == "Vérifié."


@pytest.fixture
def web(talk, monkeypatch):
    from openjarvis.core.types import ToolResult
    from openjarvis.tools import web_search

    make, *_ = talk
    jarvis, queries, prompts = make(), [], []
    settings = jarvis._config.tools.home_assistant
    settings.web_search, settings.place = True, "Laval, Québec"
    said = {"answer": "Chez Rose est ouvert jusqu'à 21 h."}

    def execute(self, query):
        queries.append(query)
        return ToolResult(tool_name="web_search", content="### Rose", success=True)

    def generate(self, messages, **_):
        prompts.append(messages[0].content)
        return {"content": said["answer"]}

    monkeypatch.setattr(web_search.WebSearchTool, "execute", execute)
    jarvis._engine = type("Engine", (), {"generate": generate})()
    jarvis._model, jarvis._agent = "m", object()
    ask = Assistant._ask_local.__get__(jarvis)
    return jarvis, (lambda text: ask([], text)), queries, prompts, said


def test_open_restaurants_are_searched_on_the_web(web):
    jarvis, ask, queries, prompts, _ = web
    jarvis.ask("Moi c'est Daniel")
    jarvis.ask("Mon chien s'appelle Rex")
    assert "Rose" in ask("C'est quoi les restaurants ouverts autour ?")
    assert queries == ["C'est quoi les restaurants ouverts autour ? Laval, Québec"]
    assert "### Rose" in prompts[-1] and jarvis._used_tools
    ask("Et le moins cher ?")
    assert "restaurants" in queries[-1] and "moins cher" in queries[-1]


def test_the_web_is_searched_when_the_model_does_not_know(web):
    _, ask, queries, _, said = web
    said["answer"] = "Je n'ai pas accès à cette information."
    ask("Qui a gagné les élections ?")
    assert len(queries) == 1
    ask("Je suis pas mal fatigué")
    assert len(queries) == 1


def test_no_web_search_unless_it_is_turned_on(web):
    jarvis, ask, queries, _, said = web
    jarvis._config.tools.home_assistant.web_search = False
    said["answer"] = "Je ne peux pas chercher."
    ask("Cherche un restaurant")
    assert queries == []
    assert not jarvis._about_web("Est-ce qu'internet marche ?")


def test_places_nearby_are_said_without_a_model(web, monkeypatch):
    from openjarvis.home import assistant as module

    _, ask, queries, prompts, _ = web

    class Client:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def location(self):
            return 45.0, -73.0

    monkeypatch.setattr(
        module.HomeAssistantClient, "from_credentials", classmethod(lambda c: Client())
    )
    place = {"tags": {"name": "Rose", "opening_hours": "24/7"}}
    monkeypatch.setattr(module.places, "find", lambda kind, here: [place])
    assert "Rose, ouvert 24 heures" in ask("Quels restaurants sont ouverts autour ?")
    assert queries == [] and prompts == []


def test_a_question_about_people_is_never_looked_up(web):
    jarvis, ask, queries, _, said = web
    jarvis.ask("Moi c'est Daniel")
    said["answer"] = "Je ne sais pas."
    ask("J'ai combien de chiens ?")
    ask("Quel âge a Daniel ?")
    assert queries == []


def test_the_town_is_only_sent_for_local_questions(web):
    _, ask, queries, *_ = web
    ask("Qui est le premier ministre du Québec ?")
    assert queries == ["Qui est le premier ministre du Québec ?"]
    ask("La quincaillerie ferme à quelle heure ?")
    assert queries[-1].endswith("Laval, Québec")


def _device(entity_id, name, unit):
    return {"entity_id": entity_id, "name": name, "unit": unit}


def test_a_follow_up_about_another_room_reads_that_room(web):
    from openjarvis.core.types import Message, Role, ToolResult

    jarvis, *_ = web
    asked, searches, names = [], [], [("sensor.a", "Sonde", "°C")]
    names += [("sensor.b", "Unifi AP", "%"), ("device_tracker.c", "Caméra", None)]

    class Status:
        def execute(self, search=""):
            searches.append(search)
            return ToolResult(
                tool_name="home_status",
                content=json.dumps({"devices": [_device(*name) for name in names]}),
                success=True,
            )

    class Agent:
        def run(self, question, context):
            asked.append(question)
            return type("R", (), {"content": "18 degrés", "tool_results": []})()

    jarvis._tools, jarvis._agent = [Status()], Agent()
    before = [Message(role=Role.USER, content="La lumière du garage est allumée ?")]
    answer = Assistant._ask_local(jarvis, before, "Et dans la salle mécanique ?")
    assert answer == "18 degrés"
    assert searches == ["salle mecanique"] and "Sonde" in asked[0]
    assert "Unifi" not in asked[0]
    names.pop(0)
    answer = Assistant._ask_local(jarvis, before, "Et dans la salle mécanique ?")
    assert "pas de mesure" in answer


def test_the_model_knows_what_day_it_is(talk):
    make, *_ = talk
    assert make()._context("Allo").startswith("Nous sommes le ")


def test_all_is_well_is_never_said_without_reading_the_building(web):
    from openjarvis.core.types import ToolResult

    jarvis, ask, *_ = web
    asked = []

    class Status:
        def execute(self):
            return ToolResult(tool_name="home_status", content="1 panne", success=True)

    class Agent:
        def run(self, question, context):
            asked.append(question)
            return type("R", (), {"content": "Vu.", "tool_results": []})()

    jarvis._tools, jarvis._agent = [Status()], Agent()
    assert ask("Est-ce que tout va bien au château ?") == "Vu."
    assert len(asked) == 1 and "1 panne" in asked[0] and jarvis._used_tools


def test_a_camera_is_never_described_without_looking(web):
    from openjarvis.core.types import ToolResult

    jarvis, ask, *_ = web
    asked = []

    class Camera:
        tool_id = "home_camera"

        def execute(self, camera, question):
            return ToolResult(tool_name="home_camera", content="Un tracteur.")

    class Agent:
        def run(self, question, context):
            asked.append(question)
            return type("R", (), {"content": "Vu.", "tool_results": []})()

    jarvis._tools, jarvis._agent = [Camera()], Agent()
    assert ask("Montre-moi la caméra de droite") == "Vu."
    assert "Un tracteur." in asked[0]


def test_temperatures_and_camera_states_need_no_model(web, monkeypatch):
    import openjarvis.home.assistant as module
    from openjarvis.core.types import Message, Role

    jarvis, *_ = web
    states = [
        {
            "entity_id": f"climate.{room}",
            "state": "heat",
            "attributes": {"friendly_name": room, "current_temperature": degrees},
        }
        for room, degrees in (("Garage", 17.6), ("Cinéma", 23.7))
    ]
    states.append({"entity_id": "camera.a", "state": "idle", "attributes": {}})

    class Client:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def states(self):
            return states

    monkeypatch.setattr(
        module.HomeAssistantClient, "from_credentials", lambda *_: Client()
    )
    before = []

    def ask(text):
        return Assistant._ask_local(jarvis, before, text)

    assert "17,6" in ask("Il fait combien dans le garage ?")
    assert "23,7" in ask("Quelle température au cinéma ?")
    assert "répondent" in ask("Est-ce que les caméras marchent ?")
    before.append(Message(role=Role.USER, content="Il fait combien au cinéma ?"))
    assert "17,6" in ask("Et dans le garage ?")
    assert not jarvis._from_home_assistant("Mets 20 degrés dans le garage")
    assert not jarvis._from_home_assistant("Est-ce que tu as chaud ?")
