"""Find what is wrong in a set of Home Assistant states.

Plain rules, no language model: an alert must be right every time, and it must
still work when the model is busy or not loaded.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from fnmatch import fnmatchcase
from typing import Any, Dict, Iterable, List, Optional

# binary_sensor device classes where "on" means danger.
_DANGER = frozenset(
    {"smoke", "gas", "carbon_monoxide", "moisture", "problem", "safety", "tamper"}
)
# Offline devices worth reporting by default. Most devices also expose buttons,
# settings and diagnostics that go offline together; one entity per device is
# enough, and anything else can be added with ``watch``.
_OFFLINE_DOMAINS = frozenset(
    {"alarm_control_panel", "camera", "climate", "cover", "lock"}
)

_TEXT = {
    "en": {
        "danger": "{name}: alarm",
        "offline": "{name}: offline",
        "cold": "{name}: {value} °C, below {limit} °C",
        "battery": "{name}: battery at {value} %",
        "ok": "Everything looks normal.",
        "problems": "{n} thing(s) to check:",
        "since": "since {when}",
        "rooms": "Temperatures: {low} to {high} °C ({n} thermostats).",
    },
    "fr": {
        "danger": "{name} : alarme",
        "offline": "{name} : hors ligne",
        "cold": "{name} : {value} °C, sous {limit} °C",
        "battery": "{name} : pile à {value} %",
        "ok": "Tout semble normal.",
        "problems": "{n} point(s) à vérifier :",
        "since": "depuis {when}",
        "rooms": "Températures : de {low} à {high} °C ({n} thermostats).",
    },
}


def text(language: str) -> Dict[str, str]:
    return _TEXT.get(language, _TEXT["en"])


@dataclass(frozen=True)
class Problem:
    """One thing a person should look at."""

    entity_id: str
    kind: str  # danger | cold | offline | battery
    message: str
    since: Optional[datetime] = None

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.entity_id}"

    @property
    def urgent(self) -> bool:
        return self.kind in ("danger", "cold")


def friendly_name(state: Dict[str, Any]) -> str:
    name = (state.get("attributes") or {}).get("friendly_name")
    return " ".join(str(name or state.get("entity_id", "?")).split())


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None


def _timestamp(value: Any) -> Optional[datetime]:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _matches(entity_id: str, patterns: Iterable[str]) -> bool:
    return any(fnmatchcase(entity_id, pattern) for pattern in patterns)


def find_problems(
    states: Iterable[Dict[str, Any]], config: Any, now: Optional[datetime] = None
) -> List[Problem]:
    """Return current problems, most urgent first."""
    now = now or datetime.now(timezone.utc)
    words = text(config.language)
    problems: List[Problem] = []
    for state in states:
        entity_id = str(state.get("entity_id", ""))
        domain = entity_id.partition(".")[0]
        if _matches(entity_id, config.ignore):
            continue
        attributes = state.get("attributes") or {}
        device_class = attributes.get("device_class")
        value = state.get("state")
        since = _timestamp(state.get("last_changed"))
        name = friendly_name(state)

        if value == "unavailable":
            watched = domain in _OFFLINE_DOMAINS or _matches(entity_id, config.watch)
            minutes = (now - since).total_seconds() / 60 if since else float("inf")
            if watched and minutes >= config.offline_minutes:
                message = words["offline"].format(name=name)
                problems.append(Problem(entity_id, "offline", message, since))
        elif domain == "binary_sensor" and device_class in _DANGER:
            if value == "on":
                message = words["danger"].format(name=name)
                problems.append(Problem(entity_id, "danger", message, since))
        elif domain == "climate":
            current = _number(attributes.get("current_temperature"))
            if current is not None and current < config.min_temperature:
                message = words["cold"].format(
                    name=name, value=f"{current:g}", limit=f"{config.min_temperature:g}"
                )
                problems.append(Problem(entity_id, "cold", message, since))
        elif domain == "sensor" and device_class == "battery":
            level = _number(value)
            if level is not None and level < config.battery_percent:
                message = words["battery"].format(name=name, value=f"{level:g}")
                problems.append(Problem(entity_id, "battery", message, since))
    order = {"danger": 0, "cold": 1, "offline": 2, "battery": 3}
    problems.sort(key=lambda p: (order[p.kind], p.message))
    return problems


def render_report(
    states: List[Dict[str, Any]], config: Any, now: Optional[datetime] = None
) -> str:
    """Return a short status a person can read on a phone."""
    words = text(config.language)
    problems = find_problems(states, config, now)
    lines = []
    if problems:
        lines.append(words["problems"].format(n=len(problems)))
        for problem in problems:
            line = f"- {problem.message}"
            if problem.since:
                when = problem.since.astimezone().strftime("%Y-%m-%d %H:%M")
                line += f" ({words['since'].format(when=when)})"
            lines.append(line)
    else:
        lines.append(words["ok"])
    temperatures = [
        t
        for s in states
        if str(s.get("entity_id", "")).startswith("climate.")
        and s.get("state") != "unavailable"
        and not _matches(s["entity_id"], config.ignore)
        and (t := _number((s.get("attributes") or {}).get("current_temperature")))
        is not None
    ]
    if temperatures:
        lines.append(
            words["rooms"].format(
                low=f"{min(temperatures):g}",
                high=f"{max(temperatures):g}",
                n=len(temperatures),
            )
        )
    return "\n".join(lines)


__all__ = ["Problem", "find_problems", "friendly_name", "render_report", "text"]
