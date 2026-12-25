"""Say a requested change in plain words, for the person who allows it."""

from __future__ import annotations

from typing import Any, Dict

from openjarvis.home.client import HomeAssistantClient, HomeAssistantError
from openjarvis.home.report import friendly_name

_QUESTIONS = {
    "en": {
        "turn_on": "Turn on {kind}“{name}”?",
        "turn_off": "Turn off {kind}“{name}”?",
        "set_temperature": "Set “{name}” to {temperature} °C?",
    },
    "fr": {
        "turn_on": "Allumer {kind}« {name} » ?",
        "turn_off": "Éteindre {kind}« {name} » ?",
        "set_temperature": "Régler « {name} » à {temperature} °C ?",
    },
}

# Said in the question: a switch can feed a heater, and a model can mistake it
# for the light that was asked for.
_KINDS = {
    "en": {"light": "the light ", "switch": "the switch ", "fan": "the fan "},
    "fr": {
        "light": "la lumière ",
        "switch": "l'interrupteur ",
        "fan": "le ventilateur ",
    },
}


def _device_name(entity_id: str) -> str:
    try:
        with HomeAssistantClient.from_credentials() as client:
            for state in client.states():
                if state.get("entity_id") == entity_id:
                    return friendly_name(state)
    except HomeAssistantError:
        pass
    return entity_id


def change_question(params: Dict[str, Any], language: str) -> str:
    """Return a question such as "Turn on the light “Garage”?"."""
    question = _QUESTIONS.get(language, _QUESTIONS["en"])[params["action"]]
    domain = params["entity_id"].partition(".")[0]
    return question.format(
        kind=_KINDS.get(language, _KINDS["en"]).get(domain, ""),
        name=_device_name(params["entity_id"]),
        temperature=params.get("temperature"),
    )


__all__ = ["change_question"]
