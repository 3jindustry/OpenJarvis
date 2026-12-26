"""Places open near the building, from map data."""

from datetime import datetime

import pytest

from openjarvis.home.places import closing, describe, wanted

FRIDAY = datetime(2026, 1, 9, 20, 30)


@pytest.mark.parametrize(
    ("hours", "end"),
    [
        ("Mo-Fr 11:00-21:00; Sa,Su 09:00-23:00", "21:00"),
        ("Mo-Su 08:00-14:00, 17:00-22:30", "22:30"),
        ("08:00-20:00", ""),
        ("Mo-Th 11:00-21:00", ""),
        ("Mo-Su 11:00-21:00; Fr off", ""),
        ("Fr-Mo 16:00-02:00", "2:00"),
        ("24/7", "24/7"),
        ("Mo-Su 11:00-22:00; PH off", "22:00"),
        ("sunrise-sunset", None),
        ("", None),
    ],
)
def test_closing_time(hours, end):
    assert closing(hours, FRIDAY) == end


def test_open_after_midnight():
    assert closing("Fr 16:00-02:00", datetime(2026, 1, 10, 1, 0)) == "2:00"
    assert closing("Fr 16:00-02:00", datetime(2026, 1, 10, 3, 0)) == ""


def test_only_known_hours_are_called_open():
    places = [
        {"tags": {"name": "Rose", "opening_hours": "Mo-Su 11:00-21:00"}},
        {"tags": {"name": "Lys"}},
        {"tags": {"name": "Iris", "opening_hours": "Mo-Su 07:00-14:00"}},
    ]
    said = describe(places, FRIDAY, "fr")
    assert "Rose, jusqu'à 21 h." in said and "il y a Lys, mais" in said
    assert "Iris" not in said
    assert describe([], FRIDAY, "fr") == ""


def test_what_kind_of_place():
    assert wanted("les restaurants ouverts autour")[0] == "amenity"
    assert wanted("une pharmacie proche")[1] == "pharmacy"
    both = "les restaurants ouverts autour ? et une pharmacie ?"
    assert wanted(both)[1] == "pharmacy"
    assert wanted("la porte est ouverte") is None
    assert wanted("j ai mange au restaurant hier") is None


def test_weather_from_home_assistant():
    from openjarvis.home import weather

    class Client:
        def states(self):
            attributes = {"temperature": -3.4}
            return [
                {"entity_id": "weather.x", "state": "snowy", "attributes": attributes}
            ]

        def ask_service(self, domain, service, data):
            days = [
                {
                    "datetime": f"2026-01-{day:02d}T12:00:00",
                    "condition": "sunny",
                    "temperature": 2.0,
                    "templow": -8.2,
                }
                for day in (9, 10, 11)
            ]
            return {"weather.x": {"forecast": days}}

    said = weather.report(Client(), FRIDAY, "fr")
    assert said == (
        "Il fait moins 3 degrés dehors, neige. "
        "Aujourd'hui : ensoleillé, maximum 2, minimum moins 8. "
        "Demain : ensoleillé, maximum 2, minimum moins 8."
    )
    said = weather.report(Client(), FRIDAY, "fr", "va t il neiger demain ?")
    assert said.startswith("Les prévisions n'annoncent pas de neige demain. Il fait")
    assert weather.report(Client(), FRIDAY, "fr", "neige mardi").startswith("Il fait")
    assert weather.asked("il fait frette dehors")
    assert weather.asked("va t il neiger demain") and not weather.asked("ca va")
