"""Agent tools for Home Assistant: read freely, act only after confirmation."""

from __future__ import annotations

import json
from typing import Any, Dict

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.home.client import (
    HomeAssistantClient,
    HomeAssistantError,
    valid_entity_id,
)
from openjarvis.home.report import friendly_name, render_report
from openjarvis.tools._stubs import BaseTool, ToolSpec

_MAX_RESULTS = 25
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
        search = str(params.get("search") or "").strip().casefold()
        try:
            with HomeAssistantClient.from_credentials() as client:
                states = client.states()
        except HomeAssistantError as exc:
            return ToolResult(tool_name="home_status", content=str(exc), success=False)
        if not search:
            content = render_report(states, _load_settings())
            return ToolResult(tool_name="home_status", content=content, success=True)
        found = [
            {
                "entity_id": s["entity_id"],
                "name": friendly_name(s),
                "state": s.get("state"),
                "unit": (s.get("attributes") or {}).get("unit_of_measurement"),
            }
            for s in sorted(states, key=_rank)
            if search in f"{s['entity_id']} {friendly_name(s)}".casefold()
        ]
        content = json.dumps(
            {"total": len(found), "devices": found[:_MAX_RESULTS]}, ensure_ascii=False
        )
        return ToolResult(tool_name="home_status", content=content, success=True)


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


__all__ = ["HomeControlTool", "HomeStatusTool"]
