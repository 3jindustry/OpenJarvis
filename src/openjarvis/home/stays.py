"""When guests arrive and leave, from the rental calendar in Home Assistant.

Only the dates are used: names, phone numbers and notes never leave this module.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import List

from openjarvis.home.client import HomeAssistantClient, HomeAssistantError
from openjarvis.home.when import Period, coming

_ASKED = re.compile(
    r"\b(?:locations?|loue(?:e|s|r)?|reserve(?:e|s)?|reservations?|sejours?|clients?"
    r"|locataires?|check[- ]?(?:in|out)|prochain(?:e|s)? (?:arrivee|depart|groupe)s?"
    r"|(?:chateau|chalet) (?:est|sera)(?:[- ]t[- ]il)? (?:libre|vide|occupe)"
    r"|guests?|bookings?|booked|rented|rentals?)\b"
)
# "Du monde" is also someone in the yard, so a day must be named.
_PEOPLE = re.compile(r"\b(?:du monde|un groupe|des gens|people)\b")
_AHEAD = timedelta(days=120)
_SHOWN = 4
_DAYS = {
    "en": "Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split(),
    "fr": "lundi mardi mercredi jeudi vendredi samedi dimanche".split(),
}
_MONTHS = {
    "en": (
        "January February March April May June July August September October "
        "November December"
    ).split(),
    "fr": (
        "janvier février mars avril mai juin juillet août septembre octobre "
        "novembre décembre"
    ).split(),
}
_TEXT = {
    "en": {
        "here": "A group is here now, until {end}.",
        "empty": "Nobody is staying here now.",
        "next": "The next group arrives {start} and leaves {end}.",
        "no_next": "The calendar shows no other group in the next four months.",
        "stay": "a group from {start} to {end}",
        "booked": "The calendar shows {stays}.",
        "free": "The calendar shows nobody for that time.",
        "and": " and ",
    },
    "fr": {
        "here": "Il y a un groupe en ce moment, jusqu'au {end}.",
        "empty": "Il n'y a pas de groupe en ce moment.",
        "next": "Le prochain groupe arrive le {start} et repart le {end}.",
        "no_next": "Le calendrier ne montre pas d'autre groupe d'ici quatre mois.",
        "stay": "un groupe du {start} au {end}",
        "booked": "Au calendrier, il y a {stays}.",
        "free": "Au calendrier, il n'y a personne à ce moment-là.",
        "and": " et ",
    },
}


def asked(plain: str, now: datetime) -> bool:
    if _ASKED.search(plain):
        return True
    return bool(_PEOPLE.search(plain) and coming(plain, now)) and not re.search(
        r"\b(?:cour|dehors|camera|porte|yard|outside)\b", plain
    )


def say_date(moment: datetime, language: str) -> str:
    """Return the day and hour in words."""
    language = language if language in _DAYS else "en"
    day = _DAYS[language][moment.weekday()]
    month = _MONTHS[language][moment.month - 1]
    minutes = f"{moment.minute:02d}" if moment.minute else ""
    if language == "fr":
        number = "1er" if moment.day == 1 else moment.day
        return f"{day} {number} {month} à {moment.hour} h {minutes}".rstrip()
    clock = f"{moment.hour}:{moment.minute:02d}"
    return f"{day}, {month} {moment.day} at {clock}"


def read(client: HomeAssistantClient, calendar: str, now: datetime) -> List[Period]:
    """Return the stays that are not over, soonest first."""
    answer = client.ask_service(
        "calendar",
        "get_events",
        {
            "entity_id": calendar,
            "start_date_time": now.isoformat(timespec="seconds"),
            "end_date_time": (now + _AHEAD).isoformat(timespec="seconds"),
        },
    )
    if calendar not in answer:
        raise HomeAssistantError("The rental calendar did not answer.")
    stays = [
        (
            datetime.fromisoformat(event["start"]).astimezone(now.tzinfo),
            datetime.fromisoformat(event["end"]).astimezone(now.tzinfo),
        )
        for event in answer[calendar].get("events", [])
    ]
    return sorted(stay for stay in stays if stay[1] > now)


def describe(stays: List[Period], now: datetime, language: str, plain: str) -> str:
    """Answer for the days asked about, or for now and the next group."""
    language = language if language in _TEXT else "en"
    words = _TEXT[language]

    def fill(key: str, stay: Period) -> str:
        return words[key].format(
            start=say_date(stay[0], language), end=say_date(stay[1], language)
        )

    period = coming(plain, now)
    if period:
        found = [s for s in stays if s[0] < period[1] and s[1] > period[0]]
        if not found:
            return words["free"]
        said = [fill("stay", stay) for stay in found[:_SHOWN]]
        *first, last = said
        joined = ", ".join(first) + words["and"] + last if first else last
        return words["booked"].format(stays=joined)
    here = [stay for stay in stays if stay[0] <= now]
    later = [stay for stay in stays if stay[0] > now]
    parts = [fill("here", here[0]) if here else words["empty"]]
    parts.append(fill("next", later[0]) if later else words["no_next"])
    return " ".join(parts)


__all__ = ["asked", "describe", "read", "say_date"]
