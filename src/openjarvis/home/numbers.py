"""Write numbers, hours and units the way they are said.

The voice reads "20,5" as "twenty, five" and "16 h 30" as "sixteen aitch thirty".
Only the voice gets this text; the screen keeps the figures.
"""

from __future__ import annotations

import re

_MONTHS = (
    "janvier février mars avril mai juin juillet août septembre octobre novembre "
    "décembre"
).split()
_UNITS = [
    (r"km/h", "kilomètres à l'heure"),
    (r"(?:Mbit/s|Mb/s|Mbps)", "mégabits par seconde"),
    (r"kWh", "kilowattheures"),
    (r"kW", "kilowatts"),
    (r"W", "watts"),
    (r"km", "kilomètres"),
    (r"cm", "centimètres"),
    (r"mm", "millimètres"),
    (r"m", "mètres"),
    (r"min", "minutes"),
    (r"ms", "millisecondes"),
    (r"%", "pour cent"),
    (r"\$", "dollars"),
]


def _hour(match: re.Match[str]) -> str:
    hour, minutes = int(match.group(1)), int(match.group(2) or 0)
    if hour > 23 or minutes > 59:
        return match.group(0)
    if hour in (0, 12):
        said = "midi" if hour else "minuit"
    elif hour == 1:
        said = "une heure"
    elif hour == 21:
        said = "vingt et une heures"
    else:
        said = f"{hour} heures"
    if minutes in (1, 21, 31, 41, 51):  # "minute" is feminine
        tens = {0: "", 2: "vingt et ", 3: "trente et ", 4: "quarante et "}
        return f"{said} {tens.get(minutes // 10, 'cinquante et ')}une"
    return f"{said} {minutes}" if minutes else said


def _date(match: re.Match[str]) -> str:
    month, day = int(match.group(2)), int(match.group(3))
    if not 1 <= month <= 12:
        return match.group(0)
    return f"{'premier' if day == 1 else day} {_MONTHS[month - 1]}"


def _decimal(match: re.Match[str]) -> str:
    whole, part = match.group(1), match.group(2).rstrip("0")
    if not part:
        return whole
    zeros = len(part) - len(part.lstrip("0"))
    return f"{whole} virgule {'zéro ' * zeros}{part.lstrip('0')}"


def in_french(text: str) -> str:
    """Return *text* with its numbers ready for a French voice."""
    text = re.sub(r"[\u00a0\u202f]", " ", text)
    text = re.sub(r"\b(\d{4})-(\d\d)-(\d\d)\b", _date, text)
    text = re.sub(r"\b(\d\d?) ?h(?:eures?)?(?: ?(\d\d))?\b", _hour, text)
    text = re.sub(r"\b(\d\d?):(\d\d)\b", _hour, text)
    text = re.sub(r"(?<![\d,.])(\d{1,3}(?: \d{3})+)(?![\d])", _joined, text)
    text = re.sub(r" ?°(?: ?C\b)?", " degrés", text)
    text = re.sub(r"(?<![\w.,-])[-−](?=\d)", "moins ", text)
    text = re.sub(r"\b(\d+)[.,]50? degrés?\b", _half, text)
    text = re.sub(r"(?<![\d.,])(\d+)[.,](\d+)\b(?![.,]\d)", _decimal, text)
    for unit, said in _UNITS:
        text = re.sub(rf"(?<=\d) ?{unit}(?![\w/])", f" {said}", text)
    return text


def _joined(match: re.Match[str]) -> str:
    return match.group(1).replace(" ", "")


def _half(match: re.Match[str]) -> str:
    plural = "s" if int(match.group(1)) > 1 else ""
    return f"{match.group(1)} degré{plural} et demi"


__all__ = ["in_french"]
