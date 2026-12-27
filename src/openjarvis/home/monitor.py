"""Watch Home Assistant around the clock and notify the owner."""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set

from filelock import FileLock, Timeout

from openjarvis.home.client import (
    HomeAssistantAuthError,
    HomeAssistantClient,
    HomeAssistantError,
)
from openjarvis.home.report import advise, find_problems, render_report

logger = logging.getLogger(__name__)

_CHECK_SECONDS = 30.0
_MAX_BACKOFF_SECONDS = 60.0

_TEXT = {
    "en": {
        "arrival": "Someone is in the yard",
        "arrival_body": "{label}, at {time}.",
        "urgent": "Urgent: check now",
        "problem": "Something needs a look",
        "solved": "Back to normal: {names}",
        "solved_title": "Problem solved",
        "daily": "Daily status",
        "lost": "Home Assistant was unreachable",
        "lost_body": "No contact from {start} to {end}. Alerts were not possible.",
    },
    "fr": {
        "arrival": "Quelqu'un est dans la cour",
        "arrival_body": "{label}, à {time}.",
        "urgent": "Urgent : à vérifier maintenant",
        "problem": "Quelque chose est à vérifier",
        "solved": "Revenu à la normale : {names}",
        "solved_title": "Problème réglé",
        "daily": "Compte rendu du jour",
        "lost": "Home Assistant était injoignable",
        "lost_body": "Aucun contact de {start} à {end}. Aucun avis n'était possible.",
    },
}


def single_watcher(directory: Path) -> FileLock:
    """Return a held lock, so that this user's alerts are never sent twice."""
    directory.mkdir(parents=True, exist_ok=True)
    lock = FileLock(directory / "home_monitor.lock")
    try:
        lock.acquire(timeout=0)
    except Timeout:
        raise HomeAssistantError("Jarvis is already watching here.") from None
    return lock


class HomeMonitor:
    """Turn Home Assistant events into a small number of useful notifications."""

    def __init__(
        self,
        client: HomeAssistantClient,
        config: Any,
        state_path: Path,
        *,
        now: Callable[[], datetime] = lambda: datetime.now().astimezone(),
    ) -> None:
        if not config.notify_service:
            raise HomeAssistantError(
                "Choose where to send alerts: set notify_service under "
                "[tools.home_assistant] in config.toml."
            )
        self._client = client
        self._config = config
        self._path = state_path
        self._now = now
        self._words = _TEXT.get(config.language, _TEXT["en"])
        self._states: Dict[str, Dict[str, Any]] = {}
        self._arrivals = {a.sensor: a for a in config.arrivals if a.sensor}
        self._last_arrival: Dict[str, datetime] = {}
        saved = self._load()
        # Problems the owner already knows about, kept across restarts.
        self._known: Dict[str, str] = saved.get("known", {})
        self._last_report: str = saved.get("last_report", "")
        self._lost_since: Optional[datetime] = None
        self.connected = False

    # -- Persistence ---------------------------------------------------------

    def _load(self) -> Dict[str, Any]:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps({"known": self._known, "last_report": self._last_report}),
            encoding="utf-8",
        )
        temporary.replace(self._path)

    # -- Notifications -------------------------------------------------------

    def _notify(
        self, title: str, message: str, data: Optional[Dict[str, Any]] = None
    ) -> bool:
        try:
            self._client.notify(self._config.notify_service, title, message, data)
            return True
        except HomeAssistantAuthError:
            raise
        except HomeAssistantError as exc:
            logger.warning("Notification not sent: %s", exc)
            return False

    # -- Events --------------------------------------------------------------

    def handle_change(self, change: Dict[str, Any]) -> None:
        """Process one ``state_changed`` event."""
        entity_id = change.get("entity_id", "")
        new, old = change.get("new_state"), change.get("old_state")
        if new is None:
            self._states.pop(entity_id, None)
            return
        self._states[entity_id] = new
        arrival = self._arrivals.get(entity_id)
        # Only off -> on is a person arriving. A camera reconnecting goes
        # through "unavailable" and must stay silent.
        if (
            arrival is None
            or new.get("state") != "on"
            or (old or {}).get("state") != "off"
        ):
            return
        now = self._now()
        label = arrival.label or entity_id
        last = self._last_arrival.get(label)
        cooldown = self._config.arrival_cooldown_minutes * 60
        if last and (now - last).total_seconds() < cooldown:
            return
        body = self._words["arrival_body"].format(
            label=label, time=now.strftime("%H:%M")
        )
        data = {"entity_id": arrival.camera} if arrival.camera else None
        if self._notify(self._words["arrival"], body, data):
            self._last_arrival[label] = now

    def check(self) -> None:
        """Compare current problems with those already announced."""
        problems = find_problems(self._states.values(), self._config, self._now())
        current: Set[str] = {p.key for p in problems}
        fresh = [p for p in problems if p.key not in self._known]
        if fresh:
            title = "urgent" if any(p.urgent for p in fresh) else "problem"
            lines = "\n".join(
                [f"- {p.message}" for p in fresh] + advise(fresh, self._config.language)
            )
            if self._notify(self._words[title], lines):
                self._known.update({p.key: p.message for p in fresh})
                self._save()
        solved = [k for k in self._known if k not in current and self._is_back(k)]
        if solved:
            names = ", ".join(self._known[k] for k in solved)
            message = self._words["solved"].format(names=names)
            if self._notify(self._words["solved_title"], message):
                for key in solved:
                    del self._known[key]
                self._save()

    def _is_back(self, key: str) -> bool:
        """A missing or unreadable device is not a solved problem.

        Entities are briefly missing while Home Assistant starts.
        """
        state = self._states.get(key.partition(":")[2])
        return state is not None and state.get("state") not in (
            "unavailable",
            "unknown",
        )

    def daily_report(self) -> None:
        wanted = self._config.daily_report_time
        now = self._now()
        today = now.strftime("%Y-%m-%d")
        if not wanted or self._last_report == today or now.strftime("%H:%M") < wanted:
            return
        report = render_report(list(self._states.values()), self._config, now)
        if self._notify(self._words["daily"], report):
            self._last_report = today
            self._save()

    # -- Main loop -----------------------------------------------------------

    def _tell_about_outage(self) -> None:
        if self._lost_since is None:
            return
        start, end = self._lost_since, self._now()
        long_enough = self._config.offline_minutes * 60
        if (end - start).total_seconds() < long_enough or self._notify(
            self._words["lost"],
            self._words["lost_body"].format(
                start=start.strftime("%H:%M"), end=end.strftime("%H:%M")
            ),
        ):
            self._lost_since = None

    def run_connection(self) -> None:
        """Watch until the connection drops; raises when it does."""
        next_check = 0.0
        loaded = False
        for change in self._client.state_changes(_CHECK_SECONDS):
            if not loaded:
                snapshot: List[Dict[str, Any]] = self._client.states()
                self._states = {s["entity_id"]: s for s in snapshot}
                loaded = True
                self.connected = True
            if change is not None:
                self.handle_change(change)
            if time.monotonic() >= next_check:
                self._tell_about_outage()
                self.check()
                self.daily_report()
                next_check = time.monotonic() + _CHECK_SECONDS

    def run(self) -> None:
        """Watch forever, reconnecting as needed. Raises only on a bad token."""
        backoff = 5.0
        while True:
            started = time.monotonic()
            try:
                self.run_connection()
            except HomeAssistantAuthError:
                raise
            except HomeAssistantError as exc:
                logger.warning("%s Retrying.", exc)
            finally:
                self.connected = False
            if self._lost_since is None:
                self._lost_since = self._now()
            if time.monotonic() - started > _MAX_BACKOFF_SECONDS:
                backoff = 5.0
            time.sleep(backoff)
            backoff = min(backoff * 2, _MAX_BACKOFF_SECONDS)


__all__ = ["HomeMonitor", "single_watcher"]
