"""Home Assistant status, alerts, and controlled actions."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta, timezone

import click
import httpx
import pytest
from click.testing import CliRunner

from openjarvis.core.config import (
    HomeArrivalConfig,
    HomeAssistantConfig,
    load_config,
)
from openjarvis.home.client import (
    HomeAssistantAuthError,
    HomeAssistantClient,
    HomeAssistantError,
)
from openjarvis.home.monitor import HomeMonitor
from openjarvis.home.report import find_problems, render_report

NOW = datetime(2026, 1, 10, 9, 0, tzinfo=timezone.utc)


def _state(entity_id, state, *, minutes=60, **attributes):
    return {
        "entity_id": entity_id,
        "state": state,
        "attributes": attributes,
        "last_changed": (NOW - timedelta(minutes=minutes)).isoformat(),
    }


class FakeClient:
    def __init__(self):
        self.sent = []
        self.fail = False

    def notify(self, service, title, message, data=None):
        if self.fail:
            raise HomeAssistantError("down")
        self.sent.append((title, message, data))


def _config(**kwargs):
    return HomeAssistantConfig(
        notify_service="mobile_app_phone",
        arrivals=[
            HomeArrivalConfig("binary_sensor.yard_person", "Yard", "camera.yard"),
            HomeArrivalConfig("binary_sensor.yard_vehicle", "Yard", "camera.yard"),
        ],
        **kwargs,
    )


@pytest.fixture
def clock():
    return {"now": NOW}


@pytest.fixture
def make(tmp_path, clock):
    def _make(client, config=None):
        return HomeMonitor(
            client, config or _config(), tmp_path / "s.json", now=lambda: clock["now"]
        )

    return _make


def _change(entity_id, old, new):
    return {
        "entity_id": entity_id,
        "old_state": _state(entity_id, old),
        "new_state": _state(entity_id, new),
    }


# -- Rules -------------------------------------------------------------------


@pytest.mark.parametrize(
    "state,kind",
    [
        (_state("binary_sensor.a", "on", device_class="smoke"), "danger"),
        (_state("binary_sensor.a", "off", device_class="smoke"), None),
        (_state("binary_sensor.a", "on", device_class="motion"), None),
        (_state("climate.a", "heat", current_temperature=5), "cold"),
        (_state("climate.a", "heat", current_temperature=18), None),
        (_state("climate.a", "heat", current_temperature=None), None),
        (_state("camera.a", "unavailable"), "offline"),
        (_state("camera.a", "unavailable", minutes=2), None),
        (_state("button.a", "unavailable"), None),
        (_state("sensor.boiler_in", "unavailable"), "offline"),
        (_state("sensor.a", "12", device_class="battery"), "battery"),
        (_state("sensor.a", "unknown", device_class="battery"), None),
        (_state("camera.old_1", "unavailable"), None),
    ],
)
def test_rules(state, kind):
    config = _config(watch=["sensor.boiler_*"], ignore=["camera.old_*"])
    assert [p.kind for p in find_problems([state], config, NOW)] == (
        [kind] if kind else []
    )


def test_french_report():
    states = [
        _state("camera.a", "unavailable", friendly_name="Garage"),
        _state("climate.a", "heat", current_temperature=17.5),
    ]
    report = render_report(states, _config(language="fr"), NOW)
    assert "Garage : hors ligne" in report
    assert "de 17.5 °C (climate.a) à 17.5 °C" in report


# -- Alerts ------------------------------------------------------------------


def test_arrival_alerts_once_per_cooldown(make, clock):
    client = FakeClient()
    monitor = make(client)
    monitor.handle_change(_change("binary_sensor.yard_person", "off", "on"))
    # The vehicle sensor covers the same place: same visit, no second alert.
    monitor.handle_change(_change("binary_sensor.yard_vehicle", "off", "on"))
    assert len(client.sent) == 1
    assert client.sent[0][2] == {"entity_id": "camera.yard"}
    clock["now"] += timedelta(minutes=6)
    monitor.handle_change(_change("binary_sensor.yard_person", "off", "on"))
    assert len(client.sent) == 2


@pytest.mark.parametrize("old,new", [("unavailable", "off"), ("unavailable", "on")])
def test_camera_reconnecting_is_not_an_arrival(make, old, new):
    client = FakeClient()
    make(client).handle_change(_change("binary_sensor.yard_person", old, new))
    assert client.sent == []


def test_problem_announced_once_even_after_restart_then_solved(make):
    client = FakeClient()
    smoke = _state("binary_sensor.k", "on", device_class="smoke", friendly_name="K")
    monitor = make(client)
    monitor._states = {"binary_sensor.k": smoke}
    monitor.check()
    monitor.check()
    assert len(client.sent) == 1
    restarted = make(client)
    restarted._states = {"binary_sensor.k": smoke}
    restarted.check()
    assert len(client.sent) == 1
    # Neither missing nor unavailable means the smoke is gone.
    restarted._states = {}
    restarted.check()
    restarted._states = {"binary_sensor.k": {**smoke, "state": "unavailable"}}
    restarted.check()
    assert len(client.sent) == 1
    restarted._states = {"binary_sensor.k": {**smoke, "state": "off"}}
    restarted.check()
    assert client.sent[-1][0] == "Problem solved"


def test_failed_notification_is_retried(make):
    client = FakeClient()
    client.fail = True
    monitor = make(client)
    monitor._states = {"camera.a": _state("camera.a", "unavailable")}
    monitor.check()
    client.fail = False
    monitor.check()
    assert len(client.sent) == 1


def test_daily_report_sent_once(make, clock):
    client = FakeClient()
    monitor = make(client, _config(daily_report_time="09:30"))
    monitor.daily_report()
    assert client.sent == []
    clock["now"] += timedelta(minutes=45)
    monitor.daily_report()
    monitor.daily_report()
    assert len(client.sent) == 1


def test_notify_service_is_required(make):
    with pytest.raises(HomeAssistantError, match="notify_service"):
        make(FakeClient(), HomeAssistantConfig())


# -- Client ------------------------------------------------------------------


def _client(handler, url="http://ha.test:8123"):
    return HomeAssistantClient(url, "secret", transport=httpx.MockTransport(handler))


def test_client_requests():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=[])

    _client(handler).notify("notify.phone", "T", "M", {"entity_id": "camera.a"})
    assert seen[0].url.path == "/api/services/notify/phone"
    assert seen[0].headers["Authorization"] == "Bearer secret"
    assert json.loads(seen[0].content)["data"] == {"entity_id": "camera.a"}


def test_client_errors():
    with pytest.raises(HomeAssistantAuthError):
        _client(lambda r: httpx.Response(401)).states()
    with pytest.raises(HomeAssistantError, match="500"):
        _client(lambda r: httpx.Response(500)).states()
    with pytest.raises(HomeAssistantError, match="address"):
        HomeAssistantClient("192.168.1.5:8123", "x")


def test_live_connection_delivers_arrival(make):
    """Real WebSocket: sign in, snapshot, then an event becomes an alert."""
    from websockets.sync.server import serve

    def ha(ws):
        ws.send(json.dumps({"type": "auth_required"}))
        assert json.loads(ws.recv())["access_token"] == "secret"
        ws.send(json.dumps({"type": "auth_ok"}))
        assert json.loads(ws.recv())["event_type"] == "state_changed"
        ws.send(json.dumps({"id": 1, "type": "result", "success": True}))
        change = _change("binary_sensor.yard_person", "off", "on")
        ws.send(json.dumps({"id": 1, "type": "event", "event": {"data": change}}))

    posts = []

    def rest(request):
        if request.method == "POST":
            posts.append(json.loads(request.content))
            return httpx.Response(200, json=[])
        return httpx.Response(200, json=[_state("camera.a", "unavailable")])

    with serve(ha, "127.0.0.1", 0) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        port = server.socket.getsockname()[1]
        monitor = make(_client(rest, f"http://127.0.0.1:{port}"))
        with pytest.raises(HomeAssistantError, match="Lost the connection"):
            monitor.run_connection()
        server.shutdown()
    assert [p["title"] for p in posts] == [
        "Something needs a look",
        "Someone is in the yard",
    ]


# -- Agent tools, configuration and CLI --------------------------------------


@pytest.fixture
def connected(monkeypatch):
    calls = []

    def handler(request):
        if request.method == "POST":
            calls.append((request.url.path, json.loads(request.content)))
            return httpx.Response(200, json=[])
        return httpx.Response(200, json=[_state("light.hall", "on")])

    monkeypatch.setattr(
        HomeAssistantClient, "from_credentials", classmethod(lambda c: _client(handler))
    )
    monkeypatch.setattr(
        "openjarvis.tools.home_assistant._load_settings", HomeAssistantConfig
    )
    return calls


def test_control_needs_confirmation_and_stays_in_bounds(connected):
    from openjarvis.core.types import ToolCall
    from openjarvis.tools._stubs import ToolExecutor
    from openjarvis.tools.home_assistant import HomeControlTool

    tool = HomeControlTool()
    arguments = json.dumps({"entity_id": "light.hall", "action": "turn_off"})
    result = ToolExecutor([tool]).execute(ToolCall("1", "home_control", arguments))
    assert not result.success
    assert connected == []

    for refused in (
        {"entity_id": "lock.door", "action": "turn_off"},
        {"entity_id": "light.hall", "action": "set_temperature"},
        {"entity_id": "../x", "action": "turn_on"},
        {"entity_id": "climate.a", "action": "set_temperature", "temperature": 2},
        {"entity_id": "climate.a", "action": "set_temperature"},
    ):
        assert not tool.execute(**refused).success
    assert connected == []

    assert tool.execute(entity_id="light.hall", action="turn_off").success
    assert connected == [("/api/services/light/turn_off", {"entity_id": "light.hall"})]


def test_status_tool_search(connected):
    from openjarvis.tools.home_assistant import HomeStatusTool

    assert "light.hall" in HomeStatusTool().execute(search="HALL").content
    assert json.loads(HomeStatusTool().execute(search="attic").content)["total"] == 0


def test_config_loads_arrivals(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        '[tools.home_assistant]\nlanguage = "fr"\nwatch = ["sensor.x"]\n'
        '[[tools.home_assistant.arrivals]]\nsensor = "binary_sensor.a"\n'
        'label = "Cour"\n'
    )
    settings = load_config(path).tools.home_assistant
    assert settings.watch == ["sensor.x"]
    assert settings.arrivals == [HomeArrivalConfig("binary_sensor.a", "Cour")]


def test_cli_setup_checks_before_saving(monkeypatch):
    from openjarvis.cli.home_cmd import home

    saved = []
    monkeypatch.setattr(
        "openjarvis.core.credentials.save_credential", lambda *a: saved.append(a)
    )

    def refuse(self):
        raise HomeAssistantAuthError("Home Assistant refused the access token.")

    monkeypatch.setattr(HomeAssistantClient, "states", refuse)
    args = ["setup", "--url", "http://ha.test:8123"]
    result = CliRunner().invoke(home, args, input="bad.to.ken\n")
    assert result.exit_code == 1
    assert "bad.to.ken" not in result.output
    assert saved == []

    monkeypatch.setattr(HomeAssistantClient, "states", lambda self: [{}])
    assert CliRunner().invoke(home, args, input="go.o.d\n").exit_code == 0
    assert [s[1] for s in saved] == ["HOME_ASSISTANT_URL", "HOME_ASSISTANT_TOKEN"]


def test_cli_setup_from_clipboard(monkeypatch):
    from openjarvis.cli import home_cmd

    saved, cleared = [], []
    content = "a shopping list"

    def clipboard(*, clear=False):
        if clear:
            cleared.append(True)
        return content

    monkeypatch.setattr(home_cmd, "_clipboard", clipboard)
    monkeypatch.setattr(
        "openjarvis.core.credentials.save_credential", lambda *a: saved.append(a)
    )
    monkeypatch.setattr(HomeAssistantClient, "states", lambda self: [{}])
    args = ["setup", "--url", "http://ha.test:8123", "--clipboard"]

    result = CliRunner().invoke(home_cmd.home, args)
    assert result.exit_code == 1
    assert content not in result.output
    assert saved == [] and cleared == []

    content = "head.pay-load.sig_nature\r\n"
    result = CliRunner().invoke(home_cmd.home, args)
    assert result.exit_code == 0
    assert content.strip() not in result.output
    assert saved[1][2] == content.strip()
    assert cleared == [True]


def test_cli_setup_rejects_control_character_from_ctrl_v(monkeypatch):
    from openjarvis.cli.home_cmd import home

    saved = []
    monkeypatch.setattr(
        "openjarvis.core.credentials.save_credential", lambda *a: saved.append(a)
    )
    args = ["setup", "--url", "http://ha.test:8123"]
    result = CliRunner().invoke(home, args, input="\x16\n")
    assert result.exit_code == 1
    assert "--clipboard" in result.output
    assert saved == []


def test_cli_watch_exit_code_stops_the_service(monkeypatch):
    """The systemd unit must not retry a missing or refused token."""
    from openjarvis.cli.home_cmd import home

    monkeypatch.setattr("openjarvis.home.client.get_tool_credential", lambda *a: None)
    assert CliRunner().invoke(home, ["watch"]).exit_code == 78


def test_cli_chat_can_read_and_control_the_building(monkeypatch):
    from openjarvis.cli import chat_cmd, home_cmd

    seen = {}

    @click.command()
    @click.option("--agent", "agent_name")
    @click.option("--tools")
    @click.option("--model", "model_name")
    @click.option("--voice", "voice_mode", is_flag=True)
    @click.option("--skip", "skip_runtime_panel", is_flag=True)
    def fake(**kwargs):
        seen.update(kwargs)
        raise SystemExit(1)

    monkeypatch.setattr(chat_cmd, "chat", fake)
    assert CliRunner().invoke(home_cmd.home, ["chat", "--voice"]).exit_code == 1
    assert seen["agent_name"] == "orchestrator"
    assert seen["tools"] == "home_status,home_control,home_network"
    assert seen["voice_mode"] is True


def test_a_search_lists_lights_and_temperatures_before_the_rest():
    from openjarvis.tools.home_assistant import _rank

    temperature = {"device_class": "temperature"}
    states = [
        {"entity_id": "update.garage", "attributes": {}},
        {"entity_id": "switch.garage_floor", "attributes": {}},
        {"entity_id": "sensor.garage", "attributes": temperature},
        {"entity_id": "light.garage", "attributes": None},
    ]
    names = [state["entity_id"] for state in sorted(states, key=_rank)]
    assert names == [
        "light.garage",
        "sensor.garage",
        "switch.garage_floor",
        "update.garage",
    ]


_NETWORK = {"options": ["connected", "disconnected", "upgrading"]}


def test_the_network_is_summed_up_and_offline_equipment_is_a_problem():
    from openjarvis.home.report import render_network

    states = [
        _state("binary_sensor.ping_a", "on"),
        _state("binary_sensor.ping_b", "off"),
        _state("sensor.speedtest_download", "52", unit_of_measurement="Mbit/s"),
        _state("sensor.speedtest_upload", "5", unit_of_measurement="Mbit/s"),
        _state("sensor.speedtest_ping", "20", unit_of_measurement="ms"),
        _state("sensor.switch_state", "connected", **_NETWORK),
        _state("sensor.wifi_state", "disconnected", friendly_name="Wifi", **_NETWORK),
        _state("sensor.other", "disconnected"),
        _state("device_tracker.tv", "home", source_type="router"),
        _state("device_tracker.phone", "home", source_type="gps"),
    ]
    config = _config(internet=["binary_sensor.ping_a", "binary_sensor.ping_b"])
    text = render_network(states, config)
    assert "only partly" in text and "52 Mbit/s down" in text
    assert "1 online, 1 offline" in text and "- Wifi: offline" in text
    assert "connected to the network: 1" in text
    problems = find_problems(states, config, NOW)
    assert [problem.entity_id for problem in problems] == ["sensor.wifi_state"]
    config = _config(ignore=["sensor.wifi_state"])
    assert find_problems(states, config, NOW) == []


def test_cameras_are_described_by_the_given_model(monkeypatch):
    from openjarvis.tools.home_assistant import HomeCameraTool

    cameras = [
        _state("camera.yard", "recording", friendly_name="Yard"),
        _state("camera.pool", "recording", friendly_name="Pool"),
        _state("camera.broken", "unavailable", friendly_name="Broken"),
    ]

    def handler(request):
        if request.url.path == "/api/states":
            return httpx.Response(200, json=cameras)
        if request.url.path.endswith("camera.pool"):
            return httpx.Response(500)
        return httpx.Response(
            200, content=b"jpg", headers={"content-type": "image/jpeg"}
        )

    monkeypatch.setattr(
        HomeAssistantClient, "from_credentials", classmethod(lambda c: _client(handler))
    )
    monkeypatch.setattr(
        "openjarvis.tools.home_assistant._load_settings", HomeAssistantConfig
    )
    tool = HomeCameraTool(lambda picture, question: f"{picture.decode()} {question}")
    result = tool.execute(question="a car?")
    assert result.content == "Yard: jpg a car?\nPool: The camera gave no picture."
    assert tool.execute(camera="yard", question="?").content == "Yard: jpg ?"


def test_a_unit_is_found_by_its_number_with_its_temperature():
    from openjarvis.tools.home_assistant import _matches, _short

    attributes = {
        "friendly_name": "Unité 4 MTS300",
        "current_temperature": 21.5,
        "temperature": 20,
    }
    unit = _state("climate.x", "heat", **attributes)
    other = _state("select.mode_4", "a", friendly_name="Unité 14 MTS300")
    assert _matches(unit, ["unite", "4"]) and not _matches(other, ["unite", "4"])
    assert _short(unit)["measured_temperature"] == 21.5
