"""The weather, from the forecast that Home Assistant already has."""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any, Dict, List

from openjarvis.home.client import HomeAssistantClient, HomeAssistantError

_ASKED = re.compile(
    r"\b(?:meteo|previsions?|quel temps|pleuvoir|pleut|pluie|neiger|neige|verglas"
    r"|weather|forecast|rain|snow)\b"
    r"|\b(?:froid|frette|chaud|temperature|degres?|fait combien|combien (?:il |qu.il )?fait|cold|warm)\b.*\b(?:dehors|outside)\b"
    r"|\b(?:dehors|outside)\b.*\b(?:froid|frette|chaud|temperature|degres?|fait combien|combien (?:il |qu.il )?fait|cold|warm)\b"
)
# What is asked for, and the forecasts that announce it.
_KINDS = {
    "snow": (r"\b(?:neig|snow)", {"snowy", "snowy-rainy"}),
    "rain": (
        r"\b(?:pleu|pluie|rain)",
        {"rainy", "pouring", "snowy-rainy", "lightning-rainy"},
    ),
}
# Only today and tomorrow are told.
_OTHER_DAY = re.compile(
    r"\b(?:(?:lun|mar|mercre|jeu|vendre|same)di|dimanche|semaine|apres[- ]demain"
    r"|hier|\w+day\b(?<!today)|week|yesterday)"
)
_CONDITIONS = {
    "en": {
        "clear-night": "clear",
        "cloudy": "cloudy",
        "exceptional": "unusual weather",
        "fog": "fog",
        "hail": "hail",
        "lightning": "thunderstorms",
        "lightning-rainy": "thunderstorms with rain",
        "partlycloudy": "partly cloudy",
        "pouring": "heavy rain",
        "rainy": "rain",
        "snowy": "snow",
        "snowy-rainy": "sleet",
        "sunny": "sunny",
        "windy": "windy",
        "windy-variant": "windy and cloudy",
    },
    "fr": {
        "clear-night": "dégagé",
        "cloudy": "nuageux",
        "exceptional": "temps inhabituel",
        "fog": "brouillard",
        "hail": "grêle",
        "lightning": "orages",
        "lightning-rainy": "orages et pluie",
        "partlycloudy": "partiellement nuageux",
        "pouring": "forte pluie",
        "rainy": "pluie",
        "snowy": "neige",
        "snowy-rainy": "neige et pluie mêlées",
        "sunny": "ensoleillé",
        "windy": "venteux",
        "windy-variant": "venteux et nuageux",
    },
}
_TEXT = {
    "en": {
        "snow": ("Snow is forecast {day}.", "No snow is forecast {day}."),
        "rain": ("Rain is forecast {day}.", "No rain is forecast {day}."),
        "days": {"today": "today", "tomorrow": "tomorrow"},
        "now": "It is {t} degrees outside, {sky}.",
        "today": "Today: {sky}, high {high}, low {low}.",
        "tomorrow": "Tomorrow: {sky}, high {high}, low {low}.",
    },
    "fr": {
        "snow": (
            "Les prévisions annoncent de la neige {day}.",
            "Les prévisions n'annoncent pas de neige {day}.",
        ),
        "rain": (
            "Les prévisions annoncent de la pluie {day}.",
            "Les prévisions n'annoncent pas de pluie {day}.",
        ),
        "days": {"today": "aujourd'hui", "tomorrow": "demain"},
        "now": "Il fait {t} degrés dehors, {sky}.",
        "today": "Aujourd'hui : {sky}, maximum {high}, minimum {low}.",
        "tomorrow": "Demain : {sky}, maximum {high}, minimum {low}.",
    },
}


def asked(plain: str) -> bool:
    return _ASKED.search(plain) is not None


def _forecast(client: HomeAssistantClient, entity_id: str) -> List[Dict[str, Any]]:
    answer = client.ask_service(
        "weather", "get_forecasts", {"entity_id": entity_id, "type": "daily"}
    )
    return answer.get(entity_id, {}).get("forecast", [])


def report(
    client: HomeAssistantClient, now: datetime, language: str, plain: str = ""
) -> str:
    """Return the current weather and two days of forecast, or an empty text.

    When *plain* asks about snow or rain, that is answered first.
    """
    words = _TEXT.get(language, _TEXT["en"])
    skies = _CONDITIONS.get(language, _CONDITIONS["en"])

    def number(value: Any) -> str:
        text = str(round(float(value)))
        return text.replace("-", "moins " if language == "fr" else "minus ")

    for state in client.states():
        entity_id = state.get("entity_id", "")
        temperature = (state.get("attributes") or {}).get("temperature")
        if not entity_id.startswith("weather.") or temperature is None:
            continue
        sky = skies.get(state["state"], state["state"])
        parts = [words["now"].format(t=number(temperature), sky=sky)]
        try:
            days = _forecast(client, entity_id)
        except HomeAssistantError:
            days = []  # the current weather is still useful
        wanted = {
            now.date(): "today",
            (now + timedelta(days=1)).date(): "tomorrow",
        }
        asked_day = (
            "tomorrow" if re.search(r"\b(?:demain|tomorrow)\b", plain) else "today"
        )
        for day in days:
            at = datetime.fromisoformat(day["datetime"])
            if at.tzinfo is not None:
                at = at.astimezone()
            key = wanted.pop(at.date(), None)
            if key == asked_day and not _OTHER_DAY.search(plain):
                for kind, (pattern, announced) in _KINDS.items():
                    if re.search(pattern, plain):
                        said = words[kind][day.get("condition") not in announced]
                        parts.insert(0, said.format(day=words["days"][key]))
            if key is None or day.get("templow") is None:
                continue
            parts.append(
                words[key].format(
                    sky=skies.get(day.get("condition"), day.get("condition")),
                    high=number(day["temperature"]),
                    low=number(day["templow"]),
                )
            )
        return " ".join(parts)
    return ""


__all__ = ["asked", "report"]
