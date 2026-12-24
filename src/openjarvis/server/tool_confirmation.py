"""Human confirmation for sensitive tools run by server-managed agents.

Tools whose spec sets ``requires_confirmation`` (``shell_exec``, ``git_commit``,
…) must not run until a person agrees. The CLI asks on the terminal; the server
has no terminal, so it parks the request here and the UI's approval bell shows
it through ``/v1/approvals``.

Requests live in memory on purpose. The persistent ``ApprovalStore`` can be read
and decided by agent tools, so keeping these apart means an agent can neither
approve its own command nor have a stale approval replayed after a restart.
"""

from __future__ import annotations

import logging
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

ACTION_TYPE = "tool_confirmation"

# Seconds to wait for a decision before refusing. Kept below the 600 s that the
# deep-research stream waits for its next progress event.
DEFAULT_TIMEOUT_SECONDS = 300.0


@dataclass
class _Request:
    id: str
    prompt: str
    agent_id: str
    created_at: datetime
    expires_at: datetime
    decided: threading.Event = field(default_factory=threading.Event)
    approved: bool = False

    def serialize(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "action_type": ACTION_TYPE,
            "description": self.prompt,
            "payload": {"agent_id": self.agent_id} if self.agent_id else {},
            "permission_key": f"{ACTION_TYPE}:{self.id}",
            "tier": "high",
            "status": "pending",
            "created_at": self.created_at.isoformat(),
            "expires_at": self.expires_at.isoformat(),
        }


class ToolConfirmationQueue:
    """Thread-safe set of tool calls waiting for a person's decision."""

    def __init__(self, timeout: float = DEFAULT_TIMEOUT_SECONDS) -> None:
        self._timeout = timeout
        self._lock = threading.Lock()
        self._requests: Dict[str, _Request] = {}

    def request(self, prompt: str, *, agent_id: str = "") -> bool:
        """Block until a decision; ``False`` when denied or not answered in time.

        Must be called from a worker thread. Blocking the event loop would also
        block the endpoint that delivers the decision.
        """
        now = datetime.now(timezone.utc)
        pending = _Request(
            id=uuid.uuid4().hex,
            prompt=prompt,
            agent_id=agent_id,
            created_at=now,
            expires_at=now + timedelta(seconds=self._timeout),
        )
        with self._lock:
            self._requests[pending.id] = pending
        pending.decided.wait(self._timeout)
        with self._lock:
            # Removed under the lock, so a late click finds nothing to approve.
            self._requests.pop(pending.id, None)
            approved = pending.approved
        if not pending.decided.is_set():
            logger.info("Tool confirmation %s expired without an answer", pending.id)
        return approved

    def decide(self, request_id: str, *, approved: bool) -> bool:
        """Record a decision. ``False`` when the request is unknown or settled."""
        with self._lock:
            pending = self._requests.get(request_id)
            if pending is None or pending.decided.is_set():
                return False
            pending.approved = approved
            pending.decided.set()
            return True

    def list_pending(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [
                r.serialize() for r in self._requests.values() if not r.decided.is_set()
            ]


_queue = ToolConfirmationQueue()


def get_confirmation_queue() -> ToolConfirmationQueue:
    """Return the process-wide queue shared by agents and the approval routes."""
    return _queue


def make_confirm_callback(agent_id: Optional[str] = None) -> Callable[[str], bool]:
    """Build a ``ToolExecutor`` confirm callback that asks through the UI."""

    def _confirm(prompt: str) -> bool:
        return get_confirmation_queue().request(prompt, agent_id=agent_id or "")

    return _confirm


__all__ = [
    "ACTION_TYPE",
    "ToolConfirmationQueue",
    "get_confirmation_queue",
    "make_confirm_callback",
]
