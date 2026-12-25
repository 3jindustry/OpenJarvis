"""Optional: let Claude answer in the conversation, through the Claude API.

Off until the owner saves a key with ``jarvis home online``. The key has its own
name, so no other part of OpenJarvis starts using it. Only the text of the
conversation and what the home tools return are sent, never sound.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Sequence

from openjarvis.core.credentials import get_tool_credential
from openjarvis.core.types import Message, Role, ToolCall

CREDENTIAL_TOOL = "home_online"
KEY = "JARVIS_HOME_CLAUDE_KEY"

_MAX_REQUESTS = 6
_MAX_TOKENS = 4000
_TIMEOUT_SECONDS = 30.0


class OnlineError(RuntimeError):
    """Claude gave no usable answer."""


def saved_key() -> Optional[str]:
    return get_tool_credential(CREDENTIAL_TOOL, KEY)


def _client(key: str) -> Any:
    import anthropic

    # The local model answers when this fails, so do not wait long.
    return anthropic.Anthropic(api_key=key, timeout=_TIMEOUT_SECONDS, max_retries=1)


def check_key(key: str, model: str) -> None:
    """Raise when the key cannot use *model*. Nothing is billed."""
    _client(key).models.retrieve(model)


class OnlineAnswer:
    """Answer one question at a time, with the same tools and confirmations."""

    def __init__(self, key: str, model: str, executor: Any) -> None:
        self._client, self._model = _client(key), model
        self._executor = executor
        self._tools = [
            {
                "name": function["name"],
                "description": function["description"],
                "input_schema": function["parameters"],
            }
            for function in (tool["function"] for tool in executor.get_openai_tools())
        ]

    def ask(self, system: str, history: Sequence[Message], text: str) -> str:
        messages: List[Dict[str, Any]] = [
            {"role": message.role.value, "content": message.text}
            for message in history
            if message.role in (Role.USER, Role.ASSISTANT) and message.text
        ]
        messages.append({"role": "user", "content": text})
        self._executor.begin_session([message["content"] for message in messages])
        for _ in range(_MAX_REQUESTS):
            response = self._client.beta.messages.create(
                model=self._model,
                max_tokens=_MAX_TOKENS,
                system=system,
                messages=messages,
                tools=self._tools,
                output_config={"effort": "low"},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
            if response.stop_reason != "tool_use":
                break
            # The whole content goes back: it can hold thinking blocks.
            messages.append({"role": "assistant", "content": response.content})
            messages.append(
                {
                    "role": "user",
                    "content": [
                        self._run(block)
                        for block in response.content
                        if block.type == "tool_use"
                    ],
                }
            )
        answer = " ".join(
            block.text for block in response.content if block.type == "text"
        ).strip()
        if response.stop_reason != "end_turn" or not answer:
            raise OnlineError(f"No answer from Claude ({response.stop_reason}).")
        return answer

    def _run(self, block: Any) -> Dict[str, Any]:
        result = self._executor.execute(
            ToolCall(id=block.id, name=block.name, arguments=json.dumps(block.input))
        )
        return {
            "type": "tool_result",
            "tool_use_id": block.id,
            "content": result.content,
            "is_error": not result.success,
        }


__all__ = [
    "CREDENTIAL_TOOL",
    "KEY",
    "OnlineAnswer",
    "OnlineError",
    "check_key",
    "saved_key",
]
