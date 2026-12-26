"""Agent tools for Home Assistant: read freely, act only after confirmation."""

from __future__ import annotations

import json
import re
from fnmatch import fnmatchcase
from typing import Any, Callable, Dict, List

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.home.changes import change_question
from openjarvis.home.client import (
    HomeAssistantClient,
    HomeAssistantError,
    valid_entity_id,
)
from openjarvis.home.code import WINDOW_SECONDS, ChangeCode, approve, required
from openjarvis.home.memory import _plain
from openjarvis.home.report import friendly_name, render_network, render_report
from openjarvis.tools._stubs import BaseTool, ToolSpec

_MAX_RESULTS = 25
_MAX_CAMERAS = 6
# What people ask about, first. The rest (updates, signal strengths) comes last.
_FIRST = ("light", "climate", "fan", "switch", "lock", "cover", "camera")


def _rank(state: Dict[str, Any]) -> float:
    domain = state["entity_id"].partition(".")[0]
    if domain in _FIRST:
        return _FIRST.index(domain)
    kind = (state.get("attributes") or {}).get("device_class")
    if kind == "temperature":
        return 1.5  # just after the thermostats
    if kind in {"humidity", "door", "motion", "occupancy"}:
        return len(_FIRST)
    return len(_FIRST) + 1


def _matches(state: Dict[str, Any], words: List[str]) -> bool:
    name = _plain(friendly_name(state))
    everything = f"{_plain(state['entity_id'])} {name}"
    return all(
        # "4" is unit 4, not unit 14 nor the fourth entity of another unit.
        re.search(rf"(?<!\d){word}(?!\d)", name)
        if word.isdigit()
        else word in everything
        for word in words
    )


def _short(state: Dict[str, Any]) -> Dict[str, Any]:
    """What a language model needs to know about one device."""
    attributes = state.get("attributes") or {}
    device = {
        "entity_id": state["entity_id"],
        "name": friendly_name(state),
        "state": state.get("state"),
        "unit": attributes.get("unit_of_measurement"),
    }
    if state["entity_id"].startswith("climate."):
        device["measured_temperature"] = attributes.get("current_temperature")
        device["asked_temperature"] = attributes.get("temperature")
    return device


# The only actions an agent may request. Locks, alarm panels, scripts and
# shell-like services are left out on purpose.
_ACTIONS: Dict[str, frozenset[str]] = {
    "climate": frozenset({"set_temperature"}),
    "fan": frozenset({"turn_on", "turn_off"}),
    "light": frozenset({"turn_on", "turn_off"}),
    "switch": frozenset({"turn_on", "turn_off"}),
}


def _load_settings() -> Any:
    from openjarvis.core.config import load_config

    return load_config().tools.home_assistant


@ToolRegistry.register("home_status")
class HomeStatusTool(BaseTool):
    """Report what is wrong at home, or read matching entities."""

    tool_id = "home_status"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="home_status",
            description=(
                "Read the building's live status from Home Assistant. Without a "
                "search, returns the problems and temperatures. With a search, "
                "returns the matching devices and their state. Only for questions "
                "about the building, not for greetings, small talk or general "
                "questions."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "search": {
                        "type": "string",
                        "description": "Part of a device name, such as 'garage'.",
                    }
                },
                "additionalProperties": False,
            },
            category="home",
            required_capabilities=["network:fetch"],
        )

    def execute(self, **params: Any) -> ToolResult:
        search = _plain(str(params.get("search") or "")).split()
        try:
            with HomeAssistantClient.from_credentials() as client:
                states = client.states()
        except HomeAssistantError as exc:
            return ToolResult(tool_name="home_status", content=str(exc), success=False)
        if not search:
            content = render_report(states, _load_settings())
            return ToolResult(tool_name="home_status", content=content, success=True)
        ignored = _load_settings().ignore
        found = [
            _short(s)
            for s in sorted(states, key=_rank)
            if _matches(s, search)
            and not any(fnmatchcase(s["entity_id"], pattern) for pattern in ignored)
        ]
        content = json.dumps(
            {"total": len(found), "devices": found[:_MAX_RESULTS]}, ensure_ascii=False
        )
        return ToolResult(tool_name="home_status", content=content, success=True)


@ToolRegistry.register("home_network")
class HomeNetworkTool(BaseTool):
    """Report whether the internet and the network equipment work."""

    tool_id = "home_network"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="home_network",
            description=(
                "Check the internet connection, its last speed test, the network "
                "equipment that is offline and the number of connected devices."
            ),
            parameters={
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
            category="home",
            required_capabilities=["network:fetch"],
        )

    def execute(self, **params: Any) -> ToolResult:
        try:
            with HomeAssistantClient.from_credentials() as client:
                content = render_network(client.states(), _load_settings())
        except HomeAssistantError as exc:
            return ToolResult(tool_name="home_network", content=str(exc), success=False)
        return ToolResult(tool_name="home_network", content=content, success=True)


class HomeCameraTool(BaseTool):
    """Look at the cameras through a model that runs on this computer.

    Not registered: it needs *describe*, which must be a local model, because the
    pictures show people.
    """

    tool_id = "home_camera"

    def __init__(self, describe: Callable[[bytes, str], str]) -> None:
        self._describe = describe

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="home_camera",
            description=(
                "Look at the live pictures of the cameras and say what is visible, "
                "for example whether someone or a car is outside. Without a camera "
                "name, looks at all of them."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "camera": {
                        "type": "string",
                        "description": "Part of a camera name.",
                    },
                    "question": {
                        "type": "string",
                        "description": "What to look for in the pictures.",
                    },
                },
                "required": ["question"],
                "additionalProperties": False,
            },
            category="home",
            required_capabilities=["network:fetch"],
            timeout_seconds=90.0,
        )

    def execute(self, **params: Any) -> ToolResult:
        search = set(re.findall(r"\w{4,}", _plain(str(params.get("camera") or ""))))
        search -= {"camera", "cameras"}
        question = str(params.get("question") or "")
        ignored, seen = _load_settings().ignore, []
        try:
            with HomeAssistantClient.from_credentials() as client:
                cameras = [
                    state
                    for state in client.states()
                    if str(state.get("entity_id", "")).startswith("camera.")
                    and state.get("state") != "unavailable"
                    and not any(fnmatchcase(state["entity_id"], i) for i in ignored)
                ]
                words = [
                    set(re.findall(r"\w+", _plain(friendly_name(c)))) for c in cameras
                ]
                # A word that every camera has, such as the building's, picks none.
                search -= set.intersection(*words) if words else set()
                named = [c for c, name in zip(cameras, words) if search & name]
                for camera in (named or cameras)[:_MAX_CAMERAS]:
                    try:
                        picture = client.camera_image(camera["entity_id"])
                        what = self._describe(picture, question)
                    except HomeAssistantError as exc:
                        what = str(exc)
                    seen.append(f"{friendly_name(camera)}: {what}")
        except HomeAssistantError as exc:
            return ToolResult(tool_name="home_camera", content=str(exc), success=False)
        content = "\n".join(seen) or "No camera is available."
        return ToolResult(tool_name="home_camera", content=content, success=bool(seen))


@ToolRegistry.register("home_control")
class HomeControlTool(BaseTool):
    """Change one device, after the user confirms."""

    tool_id = "home_control"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="home_control",
            description=(
                "Turn one light, switch or fan on or off, or set one thermostat's "
                "temperature. The user must confirm. Find the entity_id with "
                "home_status first. When asked for a light, use only a light.* "
                "device: a switch can be a heater. If there is none, say so."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "entity_id": {"type": "string"},
                    "action": {
                        "type": "string",
                        "enum": ["turn_on", "turn_off", "set_temperature"],
                    },
                    "temperature": {
                        "type": "number",
                        "description": "Target in °C, only for set_temperature.",
                    },
                },
                "required": ["entity_id", "action"],
                "additionalProperties": False,
            },
            category="home",
            requires_confirmation=True,
            required_capabilities=["network:fetch"],
            timeout_seconds=WINDOW_SECONDS + 30.0,
        )

    def execute(self, **params: Any) -> ToolResult:
        entity_id, action = params.get("entity_id"), params.get("action")
        if not valid_entity_id(entity_id):
            return self._failure("entity_id must look like light.kitchen.")
        domain = entity_id.partition(".")[0]
        if action not in _ACTIONS.get(domain, frozenset()):
            return self._failure(f"'{action}' is not allowed on '{domain}' devices.")
        data: Dict[str, Any] = {"entity_id": entity_id}
        if action == "set_temperature":
            settings = _load_settings()
            target = params.get("temperature")
            low, high = settings.min_setpoint, settings.max_setpoint
            if isinstance(target, bool) or not isinstance(target, (int, float)):
                return self._failure("A temperature in °C is required.")
            if not low <= target <= high:
                return self._failure(
                    f"The temperature must be between {low:g} and {high:g} °C."
                )
            data["temperature"] = target
        # Checked here, not in the conversation, so that no caller can skip it.
        if required():
            if not ChangeCode().is_set:
                return self._failure(
                    "Refused: the owner must first choose a code in the Jarvis icon's "
                    "menu. Nothing changed."
                )
            if not approve(change_question(params, _load_settings().language)):
                return self._failure(
                    "Refused: only the owner, with the code, can make changes. "
                    "Nothing changed."
                )
        try:
            with HomeAssistantClient.from_credentials() as client:
                client.call_service(domain, str(action), data)
        except HomeAssistantError as exc:
            return self._failure(str(exc))
        return ToolResult(
            tool_name="home_control",
            content=f"Sent {action} to {entity_id}. Check it with home_status.",
            success=True,
        )

    @staticmethod
    def _failure(message: str) -> ToolResult:
        return ToolResult(tool_name="home_control", content=message, success=False)


__all__ = ["HomeCameraTool", "HomeControlTool", "HomeNetworkTool", "HomeStatusTool"]
