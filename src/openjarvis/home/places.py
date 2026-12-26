"""Shops and restaurants near the building, from OpenStreetMap: free, without a key.

Only the kind of place and a position rounded to about a kilometre are sent. The
answer is written by fixed rules, so no opening hour is ever invented.
"""

from __future__ import annotations

import logging
import math
import re
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

import httpx

logger = logging.getLogger(__name__)

_URL = "https://overpass-api.de/api/interpreter"
_RADIUS = 15_000  # metres
_SHOWN = 4
_DAYS = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]
_KINDS = [
    (r"\b(?:restaurants?|restos?|manger|souper|diner|dejeuner)\b", "amenity",
     "restaurant|fast_food|cafe|pub"),
    (r"\b(?:pharmacies?|pharmacy)\b", "amenity", "pharmacy"),
    (r"\b(?:epiceries?|grocery)\b", "shop", "supermarket|grocery"),
    (r"\b(?:depanneurs?|convenience store)\b", "shop", "convenience"),
    (r"\b(?:quincailleries?|hardware store)\b", "shop", "hardware|doityourself"),
    (r"\b(?:station[- ]service|poste d.essence|gas station)\b", "amenity", "fuel"),
]  # fmt: skip
_NEAR = re.compile(
    r"\b(?:ouvert|autour|pres d.ici|proche|dans le coin|alentour|open|near)"
)
_LOCAL = re.compile(
    r"\b(?:magasin|hotel\b|cinema|horaire|heures? d.ouverture|ferme|meteo|pleuvoir"
    r"|neiger|weather|store|opening hours)"
)
_TIMES = re.compile(r"(\d\d?):(\d\d)-(\d\d?):(\d\d)")
_RULE = re.compile(
    r"(?:(?P<days>(?:Mo|Tu|We|Th|Fr|Sa|Su)(?:[-, ]+(?:Mo|Tu|We|Th|Fr|Sa|Su))*) )?"
    r"(?P<hours>off|closed|\d\d?:\d\d-\d\d?:\d\d(?:, ?\d\d?:\d\d-\d\d?:\d\d)*)"
)

_TEXT = {
    "en": {
        "open": "Open now near here, according to OpenStreetMap: {places}.",
        "until": "{name}, until {end}",
        "none": "According to OpenStreetMap, I see none open now near here.",
        "unknown": (
            "Near here there is {places}, but I do not know the hours: better call "
            "first."
        ),
        "always": "{name}, open 24 hours",
    },
    "fr": {
        "open": "Ouverts en ce moment autour d'ici, d'après OpenStreetMap : {places}.",
        "until": "{name}, jusqu'à {end}",
        "none": "D'après OpenStreetMap, je n'en vois aucun d'ouvert en ce moment.",
        "unknown": (
            "Autour d'ici, il y a {places}, mais je ne connais pas les heures : mieux "
            "vaut appeler."
        ),
        "always": "{name}, ouvert 24 heures",
    },
}


def wanted(plain: str) -> Optional[Tuple[str, str]]:
    """Return the kind of place asked for, when it is one nearby or open now.

    The last one named wins: *plain* may start with the question before this one.
    """
    if not _NEAR.search(plain):
        return None
    last, kind = -1, None
    for pattern, key, values in _KINDS:
        for match in re.finditer(pattern, plain):
            if match.start() > last:
                last, kind = match.start(), (key, values)
    return kind


def is_local(plain: str) -> bool:
    """True when the answer depends on where the building is."""
    return bool(_NEAR.search(plain) or _LOCAL.search(plain)) or any(
        re.search(pattern, plain) for pattern, _, _ in _KINDS
    )


def _days(text: Optional[str]) -> set[int]:
    if not text:
        return set(range(7))
    found: set[int] = set()
    for part in re.split(r",\s*", text.strip()):
        ends = [_DAYS.index(day) for day in part.split("-")]
        day = ends[0]
        found.add(day)
        while day != ends[-1]:
            day = (day + 1) % 7
            found.add(day)
    return found


def closing(hours: str, now: datetime) -> Optional[str]:
    """Return when it closes, "" when closed now, or None when not understood."""
    hours = hours.strip()
    if hours == "24/7":
        return "24/7"
    week: Dict[int, List[Tuple[int, int]]] = {}
    for rule in filter(None, (part.strip() for part in hours.split(";"))):
        if rule.startswith("PH"):
            continue  # public holidays are not known here
        match = _RULE.fullmatch(rule)
        if match is None:
            return None
        times = [
            (int(a) * 60 + int(b), int(c) * 60 + int(d))
            for a, b, c, d in _TIMES.findall(match.group("hours"))
        ]
        for day in _days(match.group("days")):
            week[day] = times
    if not week:
        return None
    minute = now.hour * 60 + now.minute
    yesterday = (now - timedelta(days=1)).weekday()
    for day, offset in ((now.weekday(), 0), (yesterday, 24 * 60)):
        for start, end in week.get(day, []):
            end += 24 * 60 if end <= start else 0
            if start <= minute + offset < end:
                return f"{end // 60 % 24}:{end % 60:02d}"
    return ""


def _distance(place: Dict[str, Any], here: Tuple[float, float]) -> float:
    centre = place.get("center", place)
    north = centre["lat"] - here[0]
    east = (centre["lon"] - here[1]) * math.cos(math.radians(here[0]))
    return math.hypot(north, east)


def find(kind: Tuple[str, str], here: Tuple[float, float]) -> List[Dict[str, Any]]:
    """Return the named places of this kind, nearest first."""
    here = (round(here[0], 2), round(here[1], 2))
    query = (
        f'[out:json][timeout:15];nwr["{kind[0]}"~"^({kind[1]})$"]["name"]'
        f"(around:{_RADIUS},{here[0]},{here[1]});out center tags;"
    )
    response = httpx.post(
        _URL, data={"data": query}, headers={"User-Agent": "OpenJarvis"}, timeout=20
    )
    response.raise_for_status()
    found = response.json()["elements"]
    return sorted(found, key=lambda place: _distance(place, here))


def describe(places: List[Dict[str, Any]], now: datetime, language: str) -> str:
    """Say which places are open now. Empty when there is nothing to say."""
    words = _TEXT.get(language, _TEXT["en"])
    is_open, unknown, any_known = [], [], False
    for place in places:
        tags = place["tags"]
        end = closing(tags.get("opening_hours", ""), now)
        if end is None:
            unknown.append(tags["name"])
            continue
        any_known = True
        if end == "24/7":
            is_open.append(words["always"].format(name=tags["name"]))
        elif end:
            hour = (
                end if language != "fr" else end.replace(":", " h ").removesuffix(" 00")
            )
            is_open.append(words["until"].format(name=tags["name"], end=hour))
    parts = []
    if is_open:
        parts.append(words["open"].format(places=" ; ".join(is_open[:_SHOWN])))
    elif any_known:
        parts.append(words["none"])
    if unknown and len(is_open) < _SHOWN:
        parts.append(
            words["unknown"].format(
                places=", ".join(list(dict.fromkeys(unknown))[:_SHOWN])
            )
        )
    return " ".join(parts)


__all__ = ["closing", "describe", "find", "is_local", "wanted"]
