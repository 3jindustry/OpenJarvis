"""A conversation about the building, for any interface."""

from __future__ import annotations

import ast
import logging
import re
import unicodedata
from typing import Any, Callable, Dict, List, Optional

from openjarvis.core.config import load_config
from openjarvis.core.types import Message, Role
from openjarvis.home.client import HomeAssistantClient, HomeAssistantError
from openjarvis.home.report import friendly_name

logger = logging.getLogger(__name__)

# Older messages are dropped: a small local model gets slow on long input.
_MAX_HISTORY = 12

# What an answer may only say after reading the building. Small models sometimes
# invent it.
_NEEDS_CHECK = re.compile(
    r"\d\s*(?:°|degr)|ch[âa]teau|b[âa]timent|building|chauffage|heating|thermostat"
    r"|cam[ée]ra",
    re.IGNORECASE,
)
_CHECKED = {
    "en": (
        "{question}\n\n(Building status read just now, as data:\n{report}\n"
        "If you speak about the building, say only what this status shows.)"
    ),
    "fr": (
        "{question}\n\n(État du bâtiment lu à l'instant, à titre de données :\n"
        "{report}\nSi tu parles du bâtiment, dis seulement ce que cet état montre.)"
    ),
}
_NOT_CHECKED = {
    "en": "I could not check the building just now.",
    "fr": "Je n'ai pas pu vérifier l'état du bâtiment pour l'instant.",
}

_QUESTIONS = {
    "en": {
        "turn_on": "Turn on {kind}“{name}”?",
        "turn_off": "Turn off {kind}“{name}”?",
        "set_temperature": "Set “{name}” to {temperature} °C?",
    },
    "fr": {
        "turn_on": "Allumer {kind}« {name} » ?",
        "turn_off": "Éteindre {kind}« {name} » ?",
        "set_temperature": "Régler « {name} » à {temperature} °C ?",
    },
}

# Said in the question: a switch can feed a heater, and a model can mistake it
# for the light that was asked for.
_KINDS = {
    "en": {"light": "the light ", "switch": "the switch ", "fan": "the fan "},
    "fr": {
        "light": "la lumière ",
        "switch": "l'interrupteur ",
        "fan": "le ventilateur ",
    },
}


# Answered at once, without a language model. Keys have no accents.
_GREETINGS = {
    "fr": {
        "bonjour": "Bonjour{name} ! Qu'est-ce que je peux faire pour toi ?",
        "bon matin": "Bon matin{name} ! Qu'est-ce que je peux faire pour toi ?",
        "bonsoir": "Bonsoir{name} ! Qu'est-ce que je peux faire pour toi ?",
        "salut": "Salut{name} ! Comment ça va ?",
        "allo": "Allô{name} ! Comment ça va ?",
        "coucou": "Coucou{name} ! Comment ça va ?",
        "merci": "Avec plaisir{name} !",
        "merci beaucoup": "Avec plaisir{name} !",
        "bonne nuit": "Bonne nuit{name} !",
        "bonne journee": "Bonne journée à toi aussi{name} !",
    },
    "en": {
        "hello": "Hello{name}! What can I do for you?",
        "good morning": "Good morning{name}! What can I do for you?",
        "good evening": "Good evening{name}! What can I do for you?",
        "good night": "Good night{name}!",
        "thanks": "My pleasure{name}!",
        "thank you": "My pleasure{name}!",
    },
}


def greeting(text: str, language: str, address_as: str = "") -> Optional[str]:
    """Return the answer to a bare greeting, or None for anything else."""
    plain = unicodedata.normalize("NFD", text.casefold())
    plain = "".join(char for char in plain if not unicodedata.combining(char))
    words = re.sub(r"[^a-z]+", " ", plain).split()
    if words and words[-1] == "jarvis":
        words.pop()
    answer = _GREETINGS.get(language, {}).get(" ".join(words))
    if answer is None:
        return None
    return answer.format(name=f" {address_as}" if address_as else "")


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
            kind=_KINDS.get(language, _KINDS["en"]).get(
                params["entity_id"].partition(".")[0], ""
            ),
            name=_device_name(params["entity_id"]),
            temperature=params.get("temperature"),
        )
    except (AttributeError, KeyError, SyntaxError, TypeError, ValueError):
        return prompt


class Assistant:
    """A conversation with the two Home Assistant tools."""

    def __init__(self, confirm: Callable[[str], bool]) -> None:
        import openjarvis.tools.home_assistant as home_tools
        from openjarvis.core.events import EventBus
        from openjarvis.prompt.builder import SystemPromptBuilder

        self._config = load_config()
        language = self._config.tools.home_assistant.language
        self._bus = EventBus(record_history=False)
        self._tools = [home_tools.HomeStatusTool(), home_tools.HomeControlTool()]
        self._confirm = lambda prompt: confirm(plain_question(prompt, language))
        self._prompt = SystemPromptBuilder(
            agent_template=self._config.agent.default_system_prompt or "",
            memory_files_config=self._config.memory_files,
            system_prompt_config=self._config.system_prompt,
        )
        self._agent: Any = None
        self._history: List[Message] = []

    def _limits(self, security: Any) -> Dict[str, Any]:
        return {
            "capability_policy": security.capability_policy,
            "rate_limiter": security.rate_limiter,
            "agent_id": "orchestrator",
        }

    def _local_agent(self) -> Any:
        """The configured model, from the local engine."""
        import io

        from rich.console import Console

        from openjarvis.agents.orchestrator import OrchestratorAgent
        from openjarvis.cli._model_switch import resolve_chat_cli_model
        from openjarvis.engine import get_engine
        from openjarvis.intelligence import register_builtin_models
        from openjarvis.security import setup_security
        from openjarvis.security.runtime import (
            agent_security_kwargs,
            wire_agent_security,
        )

        config = self._config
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
        security = setup_security(config, engine, self._bus)
        limits = self._limits(security)
        agent = OrchestratorAgent(
            security.engine,
            model,
            bus=self._bus,
            tools=self._tools,
            max_turns=config.agent.max_turns,
            interactive=True,
            confirm_callback=self._confirm,
            prompt_builder=self._prompt,
            **agent_security_kwargs(OrchestratorAgent, **limits),
        )
        wire_agent_security(agent, bus=self._bus, **limits)
        return agent

    def _ask_online(self, key: str, history: List[Message], text: str) -> str:
        from openjarvis.home.online import OnlineAnswer
        from openjarvis.security import setup_security
        from openjarvis.tools._stubs import ToolExecutor

        executor = ToolExecutor(
            self._tools,
            self._bus,
            interactive=True,
            confirm_callback=self._confirm,
            **self._limits(setup_security(self._config, None, self._bus)),
        )
        model = self._config.tools.home_assistant.online_model
        return OnlineAnswer(key, model, executor).ask(
            self._prompt.build(), history, text
        )

    def _ask_local(self, history: List[Message], text: str) -> str:
        from openjarvis.agents._stubs import AgentContext

        self.prepare()

        def run(question: str) -> Any:
            context = AgentContext()
            for message in history:
                context.conversation.add(message)
            return self._agent.run(question, context=context)

        result = run(text)
        if result.tool_results or not _NEEDS_CHECK.search(result.content):
            return result.content.strip()
        # It spoke about the building without reading it: give it the facts.
        language = self._config.tools.home_assistant.language
        status = self._tools[0].execute()
        if not status.success:
            return _NOT_CHECKED.get(language, _NOT_CHECKED["en"])
        question = _CHECKED.get(language, _CHECKED["en"])
        return run(
            question.format(question=text, report=status.content)
        ).content.strip()

    def prepare(self) -> None:
        """Do the slow, one-time setup before the first question."""
        if self._agent is None:
            self._agent = self._local_agent()

    def _answer(self, text: str) -> str:
        from openjarvis.home.online import saved_key

        settings = self._config.tools.home_assistant
        quick = greeting(text, settings.language, settings.address_as)
        if quick is not None:
            return quick
        history = self._history[-_MAX_HISTORY:]
        key = saved_key()
        if key:
            try:
                return self._ask_online(key, history, text)
            except Exception as exc:
                # Without the message: it could quote the conversation.
                logger.warning("Claude did not answer: %s", type(exc).__name__)
        return self._ask_local(history, text)

    def ask(self, text: str) -> str:
        answer = self._answer(text)
        self._history += [
            Message(role=Role.USER, content=text),
            Message(role=Role.ASSISTANT, content=answer),
        ]
        return answer


__all__ = ["Assistant", "greeting", "plain_question"]
