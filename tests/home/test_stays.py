"""Stays and past temperatures, answered by fixed rules."""

from datetime import datetime, timedelta, timezone

import pytest

from openjarvis.home import history, stays
from openjarvis.home.client import HomeAssistantClient
from openjarvis.home.when import coming, past

ZONE = timezone(timedelta(hours=-5))
NOW = datetime(2026, 1, 7, 11, 0, tzinfo=ZONE)  # a Wednesday


def at(day, hour=0):
    return datetime(2026, 1, day, hour, tzinfo=ZONE)


@pytest.mark.parametrize(
    ("plain", "start", "end"),
    [
        ("en fin de semaine", at(9, 16), at(12)),
        ("la fin de semaine prochaine", at(9, 16), at(12)),
        ("la semaine prochaine", at(12), at(19)),
        ("demain", at(8), at(9)),
        ("lundi", at(12), at(13)),
        ("le 15 janvier", at(15), at(16)),
        ("le 3 janvier", at(3).replace(year=2027), at(4).replace(year=2027)),
    ],
)
def test_coming_days(plain, start, end):
    assert coming(plain, NOW) == (start, end)


def test_no_day_is_guessed():
    assert coming("le prochain groupe", NOW) is None
    assert coming("le 31 fevrier", NOW) is None
    assert past("cette nuit", NOW) == (at(6, 22), at(7, 7))


class Calendar:
    def ask_service(self, domain, service, data):
        event = {
            "start": "2026-01-06T16:00:00-05:00",
            "end": "2026-01-08T11:00:00-05:00",
            "summary": "Location - Marie Jordan",
            "description": "555-0100",
        }
        later = {
            **event,
            "start": "2026-01-10T16:00:00-05:00",
            "end": "2026-01-12T11:30:00-05:00",
        }
        return {"calendar.x": {"events": [later, event]}}


def test_stays_are_told_without_names():
    found = stays.read(Calendar(), "calendar.x", NOW)

    def ask(plain):
        return stays.describe(found, NOW, "fr", plain)

    assert ask("est ce que c'est loue") == (
        "Il y a un groupe en ce moment, jusqu'au jeudi 8 janvier à 11 h. Le prochain "
        "groupe arrive le samedi 10 janvier à 16 h et repart le lundi 12 janvier "
        "à 11 h 30."
    )
    assert "samedi 10 janvier" in ask("du monde en fin de semaine")
    assert "personne" in ask("du monde vendredi")


def test_what_is_a_question_about_stays():
    assert stays.asked("est ce qu'on a du monde en fin de semaine ?", NOW)
    assert stays.asked("le prochain depart est quand ?", NOW)
    assert not stays.asked("il y a du monde dans la cour aujourd'hui ?", NOW)
    assert not stays.asked("il y a du monde ?", NOW)


class Rooms:
    def states(self):
        def room(number, value):
            return {
                "entity_id": f"climate.u{number}",
                "state": "heat",
                "attributes": {
                    "friendly_name": f"Unité {number} MTS300",
                    "current_temperature": value,
                },
            }

        return [room(2, 21.0), room(3, 20.0)]

    def history(self, entity_ids, start, end):
        lows = {"climate.u2": 19.0, "climate.u3": 15.5}
        return {
            entity_id: [
                {
                    "entity_id": entity_id,
                    "state": "heat",
                    "attributes": {"current_temperature": value},
                    "last_updated": f"2026-01-07T0{hour}:10:00+00:00",
                }
                for hour, value in ((5, 20.0), (9, lows[entity_id]))
            ]
            for entity_id in entity_ids
        }


def test_how_cold_it_was():
    def ask(plain):
        assert history.asked(plain, NOW)
        return history.report(Rooms(), [], NOW, "fr", plain)

    assert ask("est ce qu'il a fait froid dans l'unite 3 cette nuit ?") == (
        "Unité 3 : entre 15,5 et 20 degrés. Le plus froid était à 4 h 10."
    )
    assert "Le plus froid a été Unité 3, 15,5" in ask("il a fait froid cette nuit ?")
    assert not history.asked("il fait froid ?", NOW)


def test_history_request():
    import httpx

    seen = []

    def answer(request):
        seen.append(request.url)
        return httpx.Response(200, json=[[{"entity_id": "climate.u3", "state": "x"}]])

    transport = httpx.MockTransport(answer)
    client = HomeAssistantClient("http://home.test", "t", transport=transport)
    assert list(client.history(["climate.u3"], at(6), at(7))) == ["climate.u3"]
    assert seen[0].path == "/api/history/period/2026-01-06T05:00:00Z"
    assert seen[0].params["end_time"] == "2026-01-07T05:00:00Z"
