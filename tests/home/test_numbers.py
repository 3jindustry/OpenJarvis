"""Numbers, hours and units as a French voice must say them."""

import pytest

from openjarvis.home.numbers import in_french


@pytest.mark.parametrize(
    ("written", "said"),
    [
        ("entre 15,5 et 20 degrés", "entre 15 virgule 5 et 20 degrés"),
        ("20,5 °C.", "20 degrés et demi."),
        ("Il fait 21°C, 40 %.", "Il fait 21 degrés, 40 pour cent."),
        ("19.0 degrés", "19 degrés"),
        ("0,05 kWh", "0 virgule zéro 5 kilowattheures"),
        ("à 16 h 30", "à 16 heures 30"),
        ("à 22 h 01 ou 3 h 21", "à 22 heures une ou 3 heures vingt et une"),
        ("à 4 h 05", "à 4 heures 5"),
        ("à 21h, puis 0 h 10", "à vingt et une heures, puis minuit 10"),
        ("à 12:00 et 1:15", "à midi et une heure 15"),
        ("depuis le 2026-12-01 20:43", "depuis le premier décembre 20 heures 43"),
        ("1 200 personnes", "1200 personnes"),
        ("-8 degrés", "moins 8 degrés"),
        ("de 18 à 21 degrés, unité 3", "de 18 à 21 degrés, unité 3"),
        ("87,25 Mbit/s et 90 km/h", None),
        ("un relais Wi-Fi G5-2", "un relais Wi-Fi G5-2"),
        ("version 1.2.3", "version 1.2.3"),
    ],
)
def test_said_in_french(written, said):
    said = said or ("87 virgule 25 mégabits par seconde et 90 kilomètres à l'heure")
    assert in_french(written) == said
