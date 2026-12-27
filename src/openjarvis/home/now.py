"""Say what the thermostats and cameras show right now, by fixed rules.

A small model mixes up the measured and the asked temperature, or borrows the
number of another room. These questions are common, so no model answers them.
"""

from __future__ import annotations

import re
from fnmatch import fnmatchcase
from typing import Any, Dict, Iterable, List, Optional

from openjarvis.home.history import _spoken
from openjarvis.home.memory import _plain
from openjarvis.home.report import _number

_ASKED = re.compile(
    r"\btemperatures?\b|\bdegres?\b|\bil fait\b|\bfait[- ](?:il|tu)\b|\ba combien\b"
    r"|\b(?:chaud|froid)e?s?\b|\bfrette\b|\bhow (?:warm|cold|hot)\b"
    r"|\b(?:warm|cold|hott?)(?:est)?\b|\bdegrees\b"
)
# Outside is for the weather, and another moment for the history or the forecast.
_ELSEWHERE = re.compile(
    r"\b(?:dehors|outside|demain|tomorrow|hier|yesterday|semaine|week|prochaine?"
    r"|noir|clair|sombre|dark|cuisson|cuire|four|recette|cook(?:ing)?|oven"
    r"|monde|pays|ville|planete|terre|world|country|city)\b"
)
_UNIT = re.compile(r"\b(?:unites?|units?|condos?) ?(\d+)\b")
_UNITS = re.compile(r"\b(?:unites?|units?|condos?)\b")
_WARMEST = re.compile(
    r"\bplus chaude?s?\b(?! que)|\bmoins froide?s?\b(?! que)|\b(?:warm|hott)est\b"
)
_COLDEST = re.compile(
    r"\bplus (?:froide?s?|frette)\b(?! que)|\bmoins chaude?s?\b(?! que)|\bcoldest\b"
)
_AMONG = re.compile(
    r"\b(?:unites?|condos?|pieces?|salles?|chambres?|endroits?|thermostats?|ou"
    r"|units?|rooms?|places?|where)\b"
)
_IN = re.compile(
    r"\b(?:dans (?:le|la|l)|au|a la|a l|du|de la|de l|in the|at the|of the)\b\W*"
    r"(?P<place>[a-z][a-z' -]*)"
)
# Words that name no room, or the whole building.
_NO_ROOM = set(
    "temperature temperatures degre degres degrees chauffage heating thermostat "
    "thermostats unite unites unit units condo condos salle piece room maison house "
    "chateau batiment building place moment actuellement presentement maintenant "
    "aujourd soir matin nuit fait combien dans chaud chaude froid froide frette plus "
    "moins quelle quel quoi what warm cold much there right".split()
)
# A setting or a calculation, not the temperature of a room.
_NOT_AIR = set("consigne setpoint dalle variation moyenne average rosee dew".split())
_CRAWL = {"vide", "crawl", "crawlspace"}
_MOST = 3

_TEXT = {
    "en": {
        "set": "{name}: {t} degrees right now, thermostat set to {asked}.",
        "only": "{name}: {t} degrees right now.",
        "warmest": "The warmest is {name}, at {t} degrees.",
        "coldest": "The coldest is {name}, at {t} degrees.",
        "none": "I have no measurement for that place.",
        "all_work": "The {n} cameras answer.",
        "some_work": "{ok} of the {n} cameras answer. Not answering: {names}.",
    },
    "fr": {
        "set": "{name} : {t} degrés en ce moment, thermostat réglé à {asked}.",
        "only": "{name} : {t} degrés en ce moment.",
        "warmest": "Le plus chaud, c'est {name}, à {t} degrés.",
        "coldest": "Le plus froid, c'est {name}, à {t} degrés.",
        "none": "Je n'ai pas de mesure pour cet endroit-là.",
        "all_work": "Les {n} caméras répondent.",
        "some_work": "{ok} caméras sur {n} répondent. Ne répond pas : {names}.",
    },
}


def asked(plain: str) -> bool:
    return bool(_ASKED.search(plain)) and not _ELSEWHERE.search(plain)


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", _plain(text)))


def _names(state: Dict[str, Any]) -> set[str]:
    # The id of a sensor can still carry the name of the room it was moved from.
    name = str((state.get("attributes") or {}).get("friendly_name") or "")
    return _words(name or state["entity_id"])


def _kept(
    states: Iterable[Dict[str, Any]], domain: str, ignore: Iterable[str]
) -> List[Dict[str, Any]]:
    return [
        s
        for s in states
        if str(s.get("entity_id", "")).startswith(f"{domain}.")
        and not any(fnmatchcase(s["entity_id"], pattern) for pattern in ignore)
    ]


def _measured(state: Dict[str, Any]) -> Optional[float]:
    if state.get("state") in {"unavailable", "unknown"}:
        return None
    if state["entity_id"].startswith("climate."):
        return _number((state.get("attributes") or {}).get("current_temperature"))
    return _number(state.get("state"))


def _say_number(value: float, language: str) -> str:
    text = f"{round(value, 1):g}"
    return text.replace(".", ",") if language == "fr" else text


def _name(state: Dict[str, Any], language: str) -> str:
    unit = "unité" if language == "fr" else "unit"
    name = re.sub(r"\bu(\d+)\b", rf"{unit} \1", _spoken(state))
    return re.sub(r"\s+(?:temp[ée]rature|air)$", "", name, flags=re.IGNORECASE)


def _is_unit(words: set[str], number: str = r"\d+") -> bool:
    return any(re.fullmatch(f"u{number}", word) for word in words) or (
        bool(_UNITS.search(" ".join(words)))
        and any(re.fullmatch(number, word) for word in words)
    )


def _about(
    devices: List[Dict[str, Any]], plain: str, unit: Optional[str]
) -> List[Dict[str, Any]]:
    """The devices that share the most words with the question."""
    if unit:
        found = [d for d in devices if _is_unit(_names(d), unit)]
        return [d for d in found if not _names(d) & _CRAWL] or found
    wanted = {w for w in _words(plain) - _NO_ROOM if len(w) >= 4}
    digits = {w for w in _words(plain) if w.isdigit()}
    scores = [
        len(wanted & _names(d)) and len((wanted | digits) & _names(d)) for d in devices
    ]
    best = max(scores, default=0)
    return [d for d, score in zip(devices, scores) if best and score == best]


def temperature(
    states: List[Dict[str, Any]], ignore: Iterable[str], language: str, plain: str
) -> str:
    """Answer a question about a temperature inside, or return an empty text."""
    say, ignore = _TEXT.get(language, _TEXT["en"]), list(ignore)
    climates = [s for s in _kept(states, "climate", ignore) if _measured(s) is not None]
    most = "warmest" if _WARMEST.search(plain) else ""
    most = most or ("coldest" if _COLDEST.search(plain) else "")
    if most and _AMONG.search(plain):
        if _UNITS.search(plain):
            climates = [
                s for s in climates if _is_unit(_names(s)) and not _names(s) & _CRAWL
            ]
        if not climates:
            return say["none"]
        pick = max if most == "warmest" else min
        value = pick(_measured(s) for s in climates)
        # Several can be equally warm: naming only one would be wrong.
        names = [_name(s, language) for s in climates if _measured(s) == value][:_MOST]
        return say[most].format(name=", ".join(names), t=_say_number(value, language))
    # "Is unit 3 warmer than unit 2?" names two.
    numbers = list(dict.fromkeys(_UNIT.findall(plain)))
    sensors = [
        s
        for s in _kept(states, "sensor", ignore)
        if (s.get("attributes") or {}).get("device_class") == "temperature"
        and _measured(s) is not None
        and not _names(s) & _NOT_AIR
    ]
    found = [
        state
        for number in numbers or [None]
        for state in _about(climates, plain, number) or _about(sensors, plain, number)
    ]
    if not found:
        place = _IN.search(plain)
        named = place and _words(place.group("place")) - _NO_ROOM
        return say["none"] if numbers or named else ""
    lines = []
    for state in found[:_MOST]:
        target = _number((state.get("attributes") or {}).get("temperature"))
        name = _name(state, language)
        lines.append(
            say["only" if target is None else "set"].format(
                name=name[:1].upper() + name[1:],
                t=_say_number(_measured(state), language),
                asked="" if target is None else _say_number(target, language),
            )
        )
    return " ".join(lines)


def cameras(states: List[Dict[str, Any]], ignore: Iterable[str], language: str) -> str:
    """Say which cameras answer, or return an empty text when there is none."""
    say, found = _TEXT.get(language, _TEXT["en"]), _kept(states, "camera", ignore)
    off = [s for s in found if s.get("state") in {"unavailable", "unknown"}]
    if not found:
        return ""
    if not off:
        return say["all_work"].format(n=len(found))
    return say["some_work"].format(
        ok=len(found) - len(off),
        n=len(found),
        names=", ".join(_name(s, language) for s in off),
    )
