"""Minimal Home Assistant client: REST for reads and actions, WebSocket for events."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any, Dict, Iterator, List, Optional
from urllib.parse import urlsplit

import httpx

from openjarvis.core.credentials import get_tool_credential

CREDENTIAL_TOOL = "home_assistant"
URL_KEY = "HOME_ASSISTANT_URL"
TOKEN_KEY = "HOME_ASSISTANT_TOKEN"

_ENTITY_ID = re.compile(r"^[a-z0-9_]+\.[a-z0-9_]+$")
_NAME = re.compile(r"^[a-z0-9_]+$")


class HomeAssistantError(Exception):
    """Home Assistant could not be reached or refused the request."""


class HomeAssistantAuthError(HomeAssistantError):
    """The access token was refused; retrying cannot help."""


class HomeAssistantClient:
    """Talk to one Home Assistant instance with a long-lived access token."""

    def __init__(
        self,
        url: str,
        token: str,
        *,
        timeout: float = 15.0,
        transport: Optional[httpx.BaseTransport] = None,
    ) -> None:
        url = url.strip().rstrip("/")
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise HomeAssistantError(
                "The Home Assistant address must look like http://192.168.1.10:8123"
            )
        self._url = url
        self._token = token.strip()
        self._timeout = timeout
        # trust_env=False: a system proxy must not receive the token or break
        # access to a LAN address.
        self._http = httpx.Client(
            base_url=url,
            headers={"Authorization": f"Bearer {self._token}"},
            timeout=timeout,
            transport=transport,
            trust_env=False,
        )

    @classmethod
    def from_credentials(cls) -> "HomeAssistantClient":
        url = get_tool_credential(CREDENTIAL_TOOL, URL_KEY)
        token = get_tool_credential(CREDENTIAL_TOOL, TOKEN_KEY)
        if not url or not token:
            raise HomeAssistantError(
                "Home Assistant is not connected yet. Run: jarvis home setup"
            )
        return cls(url, token)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "HomeAssistantClient":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            response = self._http.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise HomeAssistantError(
                f"Home Assistant is unreachable ({type(exc).__name__})."
            ) from exc
        if response.status_code in (401, 403):
            raise HomeAssistantAuthError("Home Assistant refused the access token.")
        if response.status_code >= 400:
            raise HomeAssistantError(
                f"Home Assistant answered with error {response.status_code}."
            )
        try:
            return response.json()
        except ValueError as exc:
            raise HomeAssistantError(
                "The address answered, but not like Home Assistant."
            ) from exc

    def states(self) -> List[Dict[str, Any]]:
        """Return the state of every entity."""
        result = self._request("GET", "/api/states")
        if not isinstance(result, list):
            raise HomeAssistantError("Unexpected answer from Home Assistant.")
        return result

    def location(self) -> tuple[float, float]:
        """Return the latitude and longitude of the building."""
        result = self._request("GET", "/api/config")
        try:
            return float(result["latitude"]), float(result["longitude"])
        except (KeyError, TypeError, ValueError):
            raise HomeAssistantError("The building's position is not set.") from None

    def history(
        self, entity_ids: List[str], start: datetime, end: datetime
    ) -> Dict[str, List[Dict[str, Any]]]:
        """Return the past states of each entity, oldest first."""
        if not all(map(valid_entity_id, entity_ids)):
            raise HomeAssistantError("Invalid entity id.")

        def utc(moment: datetime) -> str:
            return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        result = self._request(
            "GET",
            f"/api/history/period/{utc(start)}",
            params={
                "end_time": utc(end),
                "filter_entity_id": ",".join(entity_ids),
                "significant_changes_only": "0",
            },
        )
        if not isinstance(result, list):
            raise HomeAssistantError("Unexpected answer from Home Assistant.")
        return {series[0]["entity_id"]: series for series in result if series}

    def camera_image(self, entity_id: str) -> bytes:
        """Return one current picture. It is held in memory, never saved."""
        if not valid_entity_id(entity_id) or not entity_id.startswith("camera."):
            raise HomeAssistantError("Not a camera.")
        try:
            response = self._http.get(
                f"/api/camera_proxy/{entity_id}", params={"width": 1280, "height": 720}
            )
        except httpx.HTTPError as exc:
            raise HomeAssistantError(
                f"The camera did not answer ({type(exc).__name__})."
            ) from exc
        kind = response.headers.get("content-type", "")
        if response.status_code != 200 or not kind.startswith("image/"):
            raise HomeAssistantError("The camera gave no picture.")
        return response.content

    def call_service(
        self, domain: str, service: str, data: Optional[Dict[str, Any]] = None
    ) -> Any:
        """Run a Home Assistant action, such as ``light`` / ``turn_on``."""
        if not _NAME.fullmatch(domain) or not _NAME.fullmatch(service):
            raise HomeAssistantError("Invalid Home Assistant action name.")
        return self._request(
            "POST", f"/api/services/{domain}/{service}", json=data or {}
        )

    def ask_service(
        self, domain: str, service: str, data: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Run an action that only answers a question, and return its answer."""
        if not _NAME.fullmatch(domain) or not _NAME.fullmatch(service):
            raise HomeAssistantError("Invalid Home Assistant action name.")
        result = self._request(
            "POST",
            f"/api/services/{domain}/{service}",
            params={"return_response": ""},
            json=data,
        )
        answer = result.get("service_response") if isinstance(result, dict) else None
        return answer if isinstance(answer, dict) else {}

    def notify(
        self, service: str, title: str, message: str, data: Optional[Dict] = None
    ) -> None:
        """Send a notification through ``notify.<service>``."""
        payload: Dict[str, Any] = {"title": title, "message": message}
        if data:
            payload["data"] = data
        self.call_service("notify", service.removeprefix("notify."), payload)

    def state_changes(self, idle_seconds: float) -> Iterator[Optional[Dict[str, Any]]]:
        """Yield ``state_changed`` event data as it happens.

        Yields ``None`` at least every ``idle_seconds`` without an event, so the
        caller can do periodic work. Raises when the connection is lost.
        """
        from websockets.exceptions import WebSocketException
        from websockets.sync.client import connect

        ws_url = "ws" + self._url.removeprefix("http") + "/api/websocket"
        try:
            with connect(
                ws_url, open_timeout=self._timeout, max_size=2**24, proxy=None
            ) as ws:
                self._authenticate(ws)
                # Ready marker: events from here on are not missed, so the
                # caller can now take its full snapshot.
                yield None
                while True:
                    try:
                        message = json.loads(ws.recv(timeout=idle_seconds))
                    except TimeoutError:
                        yield None
                        continue
                    if message.get("type") == "event":
                        yield message["event"]["data"]
        except (OSError, WebSocketException, ValueError, KeyError) as exc:
            raise HomeAssistantError(
                f"Lost the connection to Home Assistant ({type(exc).__name__})."
            ) from exc

    def _authenticate(self, ws: Any) -> None:
        json.loads(ws.recv(timeout=self._timeout))  # auth_required
        ws.send(json.dumps({"type": "auth", "access_token": self._token}))
        if json.loads(ws.recv(timeout=self._timeout)).get("type") != "auth_ok":
            raise HomeAssistantAuthError("Home Assistant refused the access token.")
        ws.send(
            json.dumps(
                {"id": 1, "type": "subscribe_events", "event_type": "state_changed"}
            )
        )
        if not json.loads(ws.recv(timeout=self._timeout)).get("success"):
            raise HomeAssistantError("Home Assistant refused the event subscription.")


def valid_entity_id(value: Any) -> bool:
    return isinstance(value, str) and bool(_ENTITY_ID.fullmatch(value))


__all__ = [
    "CREDENTIAL_TOOL",
    "TOKEN_KEY",
    "URL_KEY",
    "HomeAssistantAuthError",
    "HomeAssistantClient",
    "HomeAssistantError",
    "valid_entity_id",
]
