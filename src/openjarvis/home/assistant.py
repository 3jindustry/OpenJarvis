"""A conversation about the building, for any interface."""

from __future__ import annotations

import ast
import re
from typing import Any, Callable, Dict, List

from openjarvis.core.config import load_config
from openjarvis.core.types import Message, Role
from openjarvis.home.client import HomeAssistantClient, HomeAssistantError
from openjarvis.home.report import friendly_name

# Older messages are dropped: a small local model gets slow on long input.
_MAX_HISTORY = 12

_QUESTIONS = {
    "en": {
        "turn_on": "Turn on “{name}”?",
        "turn_off": "Turn off “{name}”?",
        "set_temperature": "Set “{name}” to {temperature} °C?",
    },
    "fr": {
        "turn_on": "Allumer « {name} » ?",
        "turn_off": "Éteindre « {name} » ?",
        "set_temperature": "Régler « {name} » à {temperature} °C ?",
    },
}


def _device_name(entity_id: str) -> str:
    try:
        with HomeAssistantClient.from_credentials() as client:
            for state in client.states():
                if state.get("entity_id") == entity_id:
                    return friendly_name(state)
    except HomeAssistantError:
        pass
    return entity_id


def plain_question(prompt: str, language: str) -> str:
    """Turn the tool executor's confirmation text into a question to a person.

    Anything unexpected is shown as is: the person must see what is asked.
    """
    match = re.fullmatch(
        r"Allow execution of tool 'home_control' with args (\{.*\})\?", prompt, re.S
    )
    if match is None:
        return prompt
    try:
        params: Dict[str, Any] = ast.literal_eval(match.group(1))
        question = _QUESTIONS.get(language, _QUESTIONS["en"])[params["action"]]
        return question.format(
            name=_device_name(params["entity_id"]),
            temperature=params.get("temperature"),
        )
    except (KeyError, SyntaxError, TypeError, ValueError):
        return prompt


class Assistant:
    """The configured model with the two Home Assistant tools."""

    def __init__(self, confirm: Callable[[str], bool]) -> None:
        import io

        from rich.console import Console

        import openjarvis.tools.home_assistant as home_tools
        from openjarvis.agents.orchestrator import OrchestratorAgent
        from openjarvis.cli._model_switch import resolve_chat_cli_model
        from openjarvis.core.events import EventBus
        from openjarvis.engine import get_engine
        from openjarvis.intelligence import register_builtin_models
        from openjarvis.prompt.builder import SystemPromptBuilder
        from openjarvis.security import setup_security
        from openjarvis.security.runtime import (
            agent_security_kwargs,
            wire_agent_security,
        )

        config = load_config()
        language = config.tools.home_assistant.language
        bus = EventBus(record_history=False)
        register_builtin_models()
        resolved = get_engine(config, None)
        if resolved is None:
            raise RuntimeError("No language model is running.")
        engine_name, engine = resolved
        if getattr(engine, "is_cloud", False) and engine_name != config.engine.default:
            # Falling back to an online service must be the owner's choice.
            raise RuntimeError("The local language model is not running.")
        model = resolve_chat_cli_model(
            console=Console(file=io.StringIO()),
            config=config,
            engine=engine,
            engine_name=engine_name,
            cli_model=None,
            chat_variant="chat",
        )
        if not model:
            raise RuntimeError("No language model is installed.")
        security = setup_security(config, engine, bus)
        limits = {
            "capability_policy": security.capability_policy,
            "rate_limiter": security.rate_limiter,
            "agent_id": "orchestrator",
        }
        self._agent = OrchestratorAgent(
            security.engine,
            model,
            bus=bus,
            tools=[home_tools.HomeStatusTool(), home_tools.HomeControlTool()],
            max_turns=config.agent.max_turns,
            interactive=True,
            confirm_callback=lambda prompt: confirm(plain_question(prompt, language)),
            prompt_builder=SystemPromptBuilder(
                agent_template=config.agent.default_system_prompt or "",
                memory_files_config=config.memory_files,
                system_prompt_config=config.system_prompt,
            ),
            **agent_security_kwargs(OrchestratorAgent, **limits),
        )
        wire_agent_security(self._agent, bus=bus, **limits)
        self._history: List[Message] = []

    def ask(self, text: str) -> str:
        from openjarvis.agents._stubs import AgentContext

        context = AgentContext()
        for message in self._history[-_MAX_HISTORY:]:
            context.conversation.add(message)
        answer = self._agent.run(text, context=context).content.strip()
        self._history += [
            Message(role=Role.USER, content=text),
            Message(role=Role.ASSISTANT, content=answer),
        ]
        return answer


__all__ = ["Assistant", "plain_question"]
