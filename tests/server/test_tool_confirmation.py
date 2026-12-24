"""Sensitive tools run by server-managed agents wait for a person."""

from __future__ import annotations

import threading
import time

import pytest

from openjarvis.server import tool_confirmation as tc

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture
def queue(monkeypatch):
    q = tc.ToolConfirmationQueue(timeout=5)
    monkeypatch.setattr(tc, "_queue", q)
    return q


@pytest.fixture
def client(queue, tmp_path, monkeypatch):
    import openjarvis.server.approval_routes as ar
    from openjarvis.tools.approval_store import ApprovalStore

    store = ApprovalStore(db_path=str(tmp_path / "approvals.db"))
    monkeypatch.setattr(ar, "_store", store)
    app = fastapi.FastAPI()
    app.include_router(ar.router)
    yield TestClient(app)
    store.close()


def _ask_in_background(result: list) -> threading.Thread:
    confirm = tc.make_confirm_callback("agent-1")
    thread = threading.Thread(target=lambda: result.append(confirm("Run rm?")))
    thread.start()
    return thread


def _wait_pending(client) -> dict:
    for _ in range(100):
        actions = client.get("/v1/approvals/pending").json()["actions"]
        if actions:
            return actions[0]
        time.sleep(0.02)
    raise AssertionError("no pending confirmation appeared")


@pytest.mark.parametrize("verb,expected", [("approve", True), ("deny", False)])
def test_decision_from_ui_reaches_agent(client, verb, expected):
    result: list = []
    thread = _ask_in_background(result)
    action = _wait_pending(client)
    assert action["description"] == "Run rm?"
    assert action["tier"] == "high"
    assert result == []

    assert client.post(f"/v1/approvals/{action['id']}/{verb}").status_code == 200
    thread.join(timeout=5)
    assert result == [expected]
    assert client.get("/v1/approvals/pending").json()["count"] == 0


def test_unanswered_request_is_refused():
    q = tc.ToolConfirmationQueue(timeout=0.05)
    assert q.request("Run rm?") is False
    assert q.list_pending() == []


def test_late_approval_is_rejected(client, queue):
    queue._timeout = 0.05
    result: list = []
    thread = _ask_in_background(result)
    action = _wait_pending(client)
    thread.join(timeout=5)
    assert result == [False]
    assert client.post(f"/v1/approvals/{action['id']}/approve").status_code == 404


def test_first_decision_wins(client, queue):
    result: list = []
    thread = _ask_in_background(result)
    action = _wait_pending(client)
    assert queue.decide(action["id"], approved=False) is True
    assert queue.decide(action["id"], approved=True) is False
    thread.join(timeout=5)
    assert result == [False]
