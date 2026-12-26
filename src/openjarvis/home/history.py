"""How cold or warm a room was, from the past states in Home Assistant."""

from __future__ import annotations

import re
from datetime import datetime
from fnmatch import fnmatchcase
from typing import Any, Dict, List, Optional, Tuple

from openjarvis.home.client import HomeAssistantClient
from openjarvis.home.memory import _plain
from openjarvis.home.report import _number, friendly_name
from openjarvis.home.when import past

_ABOUT = re.compile(
    r"\b(?:froid|frette|chaud|temperature|degre|chauff|gel|cold|warm|hot\b|heat|degree)"
)
_MODEL = re.compile(r"\b(?=\w*\d)(?=\w*[a-z])\w{5,}\b", re.IGNORECASE)
_TEXT = {
    "en": {
        "room": "{name}: between {low} and {high} degrees. The lowest was at {at}.",
        "steady": "{name}: it stayed at {low} degrees.",
        "all": "The coldest was {name}, {low} degrees at {at}. {warm}",
        "warm": "The warmest was {name}, {high} degrees.",
        "none": "Home Assistant has no temperature for that time.",
    },
    "fr": {
        "room": "{name} : entre {low} et {high} degrés. Le plus froid était à {at}.",
        "steady": "{name} : c'est resté à {low} degrés.",
        "all": "Le plus froid a été {name}, {low} degrés à {at}. {warm}",
        "warm": "Le plus chaud a été {name}, {high} degrés.",
        "none": "Home Assistant n'a pas de température pour ce moment-là.",
    },
}


def asked(plain: str, now: datetime) -> bool:
    return bool(_ABOUT.search(plain)) and past(plain, now) is not None


def _spoken(state: Dict[str, Any]) -> str:
    """The name without the model number of the thermostat."""
    name = _MODEL.sub("", friendly_name(state)).replace("_", " ")
    return " ".join(name.removeprefix("cv ").split()) or friendly_name(state)


def _words(text: str) -> set[str]:
    words = set(re.findall(r"[a-z0-9]+", _plain(text)))
    # Unit 8 is often named "u8".
    return words | {f"u{word}" for word in words if word.isdigit()}


def _temperature(state: Dict[str, Any]) -> Optional[float]:
    if state.get("entity_id", "").startswith("climate."):
        return _number((state.get("attributes") or {}).get("current_temperature"))
    return _number(state.get("state"))


def _rooms(states: List[Dict[str, Any]], ignore: List[str], plain: str) -> List[Dict]:
    """Return the thermostat or sensor named, or else every thermostat."""
    rooms = [
        state
        for state in states
        if (
            state["entity_id"].startswith("climate.")
            or (state.get("attributes") or {}).get("device_class") == "temperature"
        )
        and _temperature(state) is not None
        and not any(fnmatchcase(state["entity_id"], pattern) for pattern in ignore)
    ]
    rooms.sort(key=lambda state: not state["entity_id"].startswith("climate."))
    asked_for = {w for w in _words(plain) if len(w) > 3 or any(map(str.isdigit, w))}
    asked_for -= {"unite", "unit", "temperature", "chaud", "froid"}
    scores = [len(asked_for & _words(friendly_name(state))) for state in rooms]
    if rooms and max(scores) > 0:
        return [rooms[scores.index(max(scores))]]
    return [state for state in rooms if state["entity_id"].startswith("climate.")]


def report(
    client: HomeAssistantClient,
    ignore: List[str],
    now: datetime,
    language: str,
    plain: str,
) -> str:
    """Say the lowest and highest temperature of the room and time asked about."""
    language = language if language in _TEXT else "en"
    words, period = _TEXT[language], past(plain, now)
    rooms = {s["entity_id"]: s for s in _rooms(client.states(), ignore, plain)}
    if period is None or not rooms:
        return words["none"]
    lows: List[Tuple[float, datetime, str]] = []
    highs: List[Tuple[float, str]] = []
    for entity_id, series in client.history(list(rooms), *period).items():
        name = _spoken(rooms[entity_id])
        for state in series:
            value = _temperature({**state, "entity_id": entity_id})
            if value is not None:
                at = datetime.fromisoformat(state["last_updated"])
                lows.append((value, max(at, period[0]), name))
                highs.append((value, name))
    if not lows:
        return words["none"]

    def number(value: float) -> str:
        said = f"{value:g}"
        if language == "fr":
            return said.replace(".", ",").replace("-", "moins ")
        return said.replace("-", "minus ")

    low, at, coldest = min(lows)
    high, warmest = max(highs)
    at = at.astimezone(now.tzinfo)
    clock = f"{at.hour} h {at.minute:02d}" if language == "fr" else f"{at:%H:%M}"
    key = "all" if len(rooms) > 1 else "steady" if low == high else "room"
    return words[key].format(
        name=coldest,
        low=number(low),
        high=number(high),
        at=clock,
        warm=words["warm"].format(name=warmest, high=number(high)),
    )


__all__ = ["asked", "report"]
