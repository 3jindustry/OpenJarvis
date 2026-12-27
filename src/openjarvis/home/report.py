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
        "rooms": (
            "Temperatures: {low} °C ({coldest}) to {high} °C ({warmest}), "
            "{n} thermostats."
        ),
        "internet_on": "Internet works.",
        "internet_off": "Internet does not answer.",
        "internet_part": "Internet answers only partly.",
        "speed": "Last speed test: {down} down, {up} up, {ping} delay.",
        "network": "Network equipment: {on} online, {off} offline.",
        "clients": "Devices connected to the network: {n}.",
        "equipment": "{name} (network equipment)",
        "no_network": "Home Assistant shows no network equipment.",
    },
    "fr": {
        "danger": "{name} : alarme",
        "offline": "{name} : hors ligne",
        "cold": "{name} : {value} °C, sous {limit} °C",
        "battery": "{name} : pile à {value} %",
        "ok": "Tout semble normal.",
        "problems": "{n} point(s) à vérifier :",
        "since": "depuis {when}",
        "rooms": (
            "Températures : de {low} °C ({coldest}) à {high} °C ({warmest}), "
            "{n} thermostats."
        ),
        "internet_on": "Internet fonctionne.",
        "internet_off": "Internet ne répond pas.",
        "internet_part": "Internet répond seulement en partie.",
        "speed": "Dernier test : {down} en réception, {up} en envoi, délai {ping}.",
        "network": "Équipements réseau : {on} en ligne, {off} hors ligne.",
        "clients": "Appareils branchés au réseau : {n}.",
        "equipment": "{name} (équipement réseau)",
        "no_network": "Home Assistant ne montre aucun équipement réseau.",
    },
}

# What to do first, by kind of problem. Written by hand: a model must not
# improvise when there is smoke or water.
_ADVICE = {
    "en": {
        "fire": "Go and see now. If there is smoke or a gas smell, leave and call 911.",
        "moisture": "Look for a leak now, and close the water if you find one.",
        "danger": "Go and see now what set it off.",
        "cold": (
            "Check that the thermostat is heating and that no window or door is open, "
            "before a pipe freezes."
        ),
        "offline": "Check that it has power, then restart it.",
        "many_offline": (
            "Several devices are offline: first check the breaker and the network."
        ),
        "battery": "Replace the battery soon.",
    },
    "fr": {
        "fire": (
            "Va voir tout de suite. S'il y a de la fumée ou une odeur de gaz, sors et "
            "appelle le 911."
        ),
        "moisture": (
            "Va voir tout de suite s'il y a une fuite, et ferme l'eau si tu en "
            "trouves une."
        ),
        "danger": "Va voir tout de suite ce qui l'a déclenchée.",
        "cold": (
            "Vérifie que le thermostat chauffe et qu'aucune fenêtre ou porte n'est "
            "ouverte, avant qu'un tuyau gèle."
        ),
        "offline": "Vérifie qu'il a du courant, puis redémarre-le.",
        "many_offline": (
            "Plusieurs appareils sont hors ligne : vérifie d'abord le disjoncteur et "
            "le réseau."
        ),
        "battery": "Change la pile bientôt.",
    },
}
_MANY = 3


def text(language: str) -> Dict[str, str]:
    return _TEXT.get(language, _TEXT["en"])


@dataclass(frozen=True)
class Problem:
    """One thing a person should look at."""

    entity_id: str
    kind: str  # danger | cold | offline | battery
    message: str
    since: Optional[datetime] = None
    device_class: str = ""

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


def _is_network_equipment(state: Dict[str, Any]) -> bool:
    """True for the connection state of a router, switch or access point."""
    options = (state.get("attributes") or {}).get("options") or ()
    return str(state.get("entity_id", "")).startswith("sensor.") and {
        "connected",
        "disconnected",
    } <= set(options)


def _equipment_name(state: Dict[str, Any]) -> str:
    return friendly_name(state).removesuffix(" State").removesuffix(" État")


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

        if value == "disconnected" and _is_network_equipment(state):
            minutes = (now - since).total_seconds() / 60 if since else float("inf")
            if minutes >= config.offline_minutes:
                message = words["offline"].format(
                    name=words["equipment"].format(name=_equipment_name(state))
                )
                problems.append(Problem(entity_id, "offline", message, since))
        elif value == "unavailable":
            watched = domain in _OFFLINE_DOMAINS or _matches(entity_id, config.watch)
            minutes = (now - since).total_seconds() / 60 if since else float("inf")
            if watched and minutes >= config.offline_minutes:
                message = words["offline"].format(name=name)
                problems.append(Problem(entity_id, "offline", message, since))
        elif domain == "binary_sensor" and device_class in _DANGER:
            if value == "on":
                message = words["danger"].format(name=name)
                problems.append(
                    Problem(entity_id, "danger", message, since, str(device_class))
                )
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


def advise(problems: Iterable[Problem], language: str) -> List[str]:
    """Return what to do about these problems, each advice once."""
    say, kinds = _ADVICE.get(language, _ADVICE["en"]), []
    problems = list(problems)
    offline = sum(p.kind == "offline" for p in problems)
    for problem in problems:
        kind = problem.kind
        if problem.device_class in {"smoke", "gas", "carbon_monoxide"}:
            kind = "fire"
        elif problem.device_class == "moisture":
            kind = "moisture"
        elif kind == "offline" and offline >= _MANY:
            kind = "many_offline"
        if kind not in kinds:
            kinds.append(kind)
    # Dictionary order: what is dangerous to people comes first.
    return [advice for kind, advice in say.items() if kind in kinds]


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
        lines += advise(problems, config.language)
    else:
        lines.append(words["ok"])
    temperatures = [
        (t, friendly_name(s))
        for s in states
        if str(s.get("entity_id", "")).startswith("climate.")
        and s.get("state") != "unavailable"
        and not _matches(s["entity_id"], config.ignore)
        and (t := _number((s.get("attributes") or {}).get("current_temperature")))
        is not None
    ]
    if temperatures:
        (low, coldest), (high, warmest) = min(temperatures), max(temperatures)
        lines.append(
            words["rooms"].format(
                low=f"{low:g}",
                coldest=coldest,
                high=f"{high:g}",
                warmest=warmest,
                n=len(temperatures),
            )
        )
    return "\n".join(lines)


def render_network(states: List[Dict[str, Any]], config: Any) -> str:
    """Return whether the internet and the network equipment work."""
    words, lines = text(config.language), []
    by_id = {str(state.get("entity_id", "")): state for state in states}
    pings = [by_id[name].get("state") for name in config.internet if name in by_id]
    if pings:
        up = pings.count("on")
        key = "on" if up == len(pings) else "part" if up else "off"
        lines.append(words[f"internet_{key}"])
    speed = {}
    for key, name in (("down", "download"), ("up", "upload"), ("ping", "ping")):
        state = by_id.get(f"sensor.speedtest_{name}", {})
        if _number(state.get("state")) is not None:
            unit = (state.get("attributes") or {}).get("unit_of_measurement") or ""
            speed[key] = f"{state['state']} {unit}".strip()
    if len(speed) == 3:
        lines.append(words["speed"].format(**speed))
    equipment = [
        state
        for state in states
        if _is_network_equipment(state)
        and not _matches(state["entity_id"], config.ignore)
    ]
    offline = [state for state in equipment if state.get("state") != "connected"]
    if equipment:
        on = len(equipment) - len(offline)
        lines.append(words["network"].format(on=on, off=len(offline)))
        for state in offline:
            line = "- " + words["offline"].format(name=_equipment_name(state))
            if since := _timestamp(state.get("last_changed")):
                when = since.astimezone().strftime("%Y-%m-%d %H:%M")
                line += f" ({words['since'].format(when=when)})"
            lines.append(line)
    clients = sum(
        state.get("state") == "home"
        and (state.get("attributes") or {}).get("source_type") == "router"
        for state in states
    )
    if clients:
        lines.append(words["clients"].format(n=clients))
    return "\n".join(lines) or words["no_network"]


__all__ = [
    "Problem",
    "advise",
    "find_problems",
    "friendly_name",
    "render_network",
    "render_report",
    "text",
]
