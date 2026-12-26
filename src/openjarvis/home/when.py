"""The time that a question is about, in French or English. Without accents."""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Optional, Tuple

Period = Tuple[datetime, datetime]

_DAYS = {
    name: number
    for names in (
        "lundi mardi mercredi jeudi vendredi samedi dimanche",
        "monday tuesday wednesday thursday friday saturday sunday",
    )
    for number, name in enumerate(names.split())
}
_MONTHS = {
    name: number
    for names in (
        "janvier fevrier mars avril mai juin juillet aout septembre octobre novembre "
        "decembre",
        "january february march april may june july august september october november "
        "december",
    )
    for number, name in enumerate(names.split(), 1)
}
_DATE = re.compile(
    rf"\b(?P<day>\d\d?|1er|premier) (?P<month>{'|'.join(_MONTHS)})\b"
    rf"|\b(?P<month2>{'|'.join(_MONTHS)}) (?P<day2>\d\d?)\b"
)


def _midnight(moment: datetime) -> datetime:
    return moment.replace(hour=0, minute=0, second=0, microsecond=0)


def _date(plain: str, today: datetime) -> Optional[Period]:
    match = _DATE.search(plain)
    if match is None:
        return None
    day = match.group("day") or match.group("day2")
    month = _MONTHS[match.group("month") or match.group("month2")]
    number = 1 if day in {"1er", "premier"} else int(day)
    try:
        start = today.replace(month=month, day=number)
        if start < today:
            start = start.replace(year=today.year + 1)
    except ValueError:  # 31 February
        return None
    return start, start + timedelta(days=1)


def coming(plain: str, now: datetime) -> Optional[Period]:
    """Return the coming days that are asked about, or None when none are named."""
    today, day = _midnight(now), timedelta(days=1)
    if date := _date(plain, today):
        return date
    monday = today - now.weekday() * day
    later = re.search(r"\b(?:prochaine?|next)\b", plain)
    if re.search(r"\b(?:fin de semaine|week[- ]?end)\b", plain):
        friday = monday + 4 * day + timedelta(hours=16)
        if later and now.weekday() >= 4:
            friday += 7 * day
        return friday, monday + (14 if friday > monday + 7 * day else 7) * day
    if re.search(r"\b(?:semaine|week)\b", plain):
        return (
            (monday + 7 * day, monday + 14 * day) if later else (now, monday + 7 * day)
        )
    if re.search(r"\b(?:apres[- ]demain|day after tomorrow)\b", plain):
        return today + 2 * day, today + 3 * day
    if re.search(r"\b(?:demain|tomorrow)\b", plain):
        return today + day, today + 2 * day
    if re.search(r"\b(?:aujourd.hui|ce soir|cette nuit|today|tonight)\b", plain):
        return now, today + day
    for name, number in _DAYS.items():
        if re.search(rf"\b{name}\b", plain):
            start = today + (number - now.weekday()) % 7 * day
            return start, start + day
    return None


def past(plain: str, now: datetime) -> Optional[Period]:
    """Return the past hours that are asked about, or None when none are named."""
    today, day = _midnight(now), timedelta(days=1)
    if re.search(
        r"\b(?:cette nuit|nuit (?:passee|derniere)|last night|overnight)\b", plain
    ):
        return today - timedelta(hours=2), min(now, today + timedelta(hours=7))
    if re.search(r"\b(?:derniers jours|cette semaine|last days|this week)\b", plain):
        return now - 3 * day, now
    if re.search(r"\b(?:depuis hier|since yesterday|24 (?:heures|hours))\b", plain):
        return now - day, now
    if re.search(r"\b(?:hier|yesterday)\b", plain):
        return today - day, today
    if re.search(r"\b(?:ce matin|this morning)\b", plain):
        return today + timedelta(hours=5), min(now, today + timedelta(hours=12))
    return None


__all__ = ["Period", "coming", "past"]
