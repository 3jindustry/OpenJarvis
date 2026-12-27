"""What the thermostats and cameras show right now."""

import pytest

from openjarvis.home import weather
from openjarvis.home.now import asked, cameras, temperature


def _climate(entity_id, name, measured, target):
    return {
        "entity_id": f"climate.{entity_id}",
        "state": "heat",
        "attributes": {
            "friendly_name": name,
            "current_temperature": measured,
            "temperature": target,
        },
    }


def _sensor(entity_id, name, value):
    return {
        "entity_id": f"sensor.{entity_id}",
        "state": value,
        "attributes": {"friendly_name": name, "device_class": "temperature"},
    }


STATES = [
    _climate("a", "Unité 4 ABC300", 21.5, 22),
    _climate("b", "Unité 14 ABC300", 20, 20),
    _climate("c", "cv_u8_plancher", 22.3, 19),
    _climate("d", "Vide sanitaire Unité 10", 13.7, 8),
    _climate("e", "cv_garage_plancher", 17.55, 15),
    _climate("f", "cv_cinema_plancher", 23.7, 19),
    _climate("g_copy", "Unité 4 copie", 5, 5),
    _sensor("garage_abc", "Unité 3 Temperature", "19"),
    _sensor("h", "Sonde escalier Temperature", "20.4"),
    _sensor("i", "Escalier consigne", "8"),
    _sensor("j", "Grenier Temperature", "unavailable"),
]


@pytest.mark.parametrize(
    "question, expected",
    [
        ("l'unite 4 est a combien ?", "Unité 4 : 21,5 degrés en ce moment, "),
        ("il fait combien dans l'unite 8 ?", "Unité 8 plancher : 22,3 degrés"),
        ("il fait combien dans l'unite 10 ?", "Vide sanitaire Unité 10 : 13,7"),
        (
            "quelle est l'unite la plus chaude ?",
            "Le plus chaud, c'est unité 8 plancher",
        ),
        ("quelle est l'unite la plus froide ?", "Le plus froid, c'est Unité 14"),
        ("ou est-ce qu'il fait le plus froid ?", "Le plus froid, c'est Vide"),
        ("c'est quoi la temperature au garage ?", "Garage plancher : 17,6 degrés"),
        ("le garage est a combien ?", "Garage plancher : 17,6"),
        ("il fait combien au cinema ?", "Cinema plancher : 23,7"),
        ("fait-tu froid dans l'escalier ?", "Sonde escalier"),
        ("il fait combien dans le grenier ?", "Je n'ai pas de mesure"),
        ("temperature dans la salle mecanique", "Je n'ai pas de mesure"),
        ("il fait combien dans l'unite 5 ?", "Je n'ai pas de mesure"),
    ],
)
def test_a_temperature_is_said_as_measured(question, expected):
    assert asked(question)
    told = temperature(STATES, ["climate.g_*"], "fr", question)
    assert told.startswith(expected)
    assert "copie" not in told


@pytest.mark.parametrize(
    "question", ["j'ai froid", "c'est quoi la temperature au chateau ?", "il fait beau"]
)
def test_no_room_no_answer(question):
    assert temperature(STATES, [], "fr", question) == ""


def test_two_units_are_both_told():
    question = "est-ce que l'unite 4 est plus chaude que l'unite 14 ?"
    told = temperature(STATES, ["climate.g_*"], "fr", question)
    assert "21,5" in told and "Unité 14 : 20 degrés" in told


def test_a_sensor_is_named_without_what_it_measures():
    told = temperature(STATES, [], "fr", "il fait combien dans l'escalier ?")
    assert told == "Sonde escalier : 20,4 degrés en ce moment."


def test_outside_and_other_days_are_for_the_weather():
    assert not asked("il fait combien dehors ?")
    assert weather.asked("il fait combien dehors ?")
    assert weather.asked("dehors, il fait combien ?")
    assert not weather.asked("il y a combien d'autos dehors ?")
    assert not weather.asked("combien de personnes sont dehors ?")
    assert not asked("il fait noir dans le garage ?")
    assert not asked("la temperature de cuisson du poulet ?")
    assert not asked("il va faire froid demain ?")


def test_the_state_of_the_cameras():
    def camera(name, state="recording"):
        attributes = {"friendly_name": name}
        return {
            "entity_id": f"camera.{name}",
            "state": state,
            "attributes": attributes,
        }

    states = [camera("a"), camera("b"), camera("old", "unavailable")]
    assert cameras(states, ["camera.old"], "fr") == "Les 2 caméras répondent."
    told = cameras(states, [], "fr")
    assert told.startswith("2 caméras sur 3") and "old" in told
    assert cameras([], [], "fr") == ""


def test_each_problem_comes_with_one_advice():
    from openjarvis.home.report import Problem, advise

    offline = [Problem(f"camera.{n}", "offline", "x") for n in "abc"]
    smoke = Problem("binary_sensor.s", "danger", "x", device_class="smoke")
    told = advise([smoke, *offline], "fr")
    assert len(told) == 2 and "911" in told[0] and "disjoncteur" in told[1]
    assert advise(offline[:2], "fr") == [
        "Vérifie qu'il a du courant, puis redémarre-le."
    ]
    water = Problem("binary_sensor.w", "danger", "x", device_class="moisture")
    assert "911" in advise([water, smoke], "fr")[0]
    assert advise([], "fr") == []
