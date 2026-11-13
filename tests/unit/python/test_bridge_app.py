"""Task 9.2: the FastAPI app, REST status route and the WebSocket endpoint, in process.

Uses Starlette's ``TestClient`` against the ASGI app (no listening port, no uvicorn). The token is
a dummy, the L3 database lives in ``tmp_path``, and time is an injected clock with the background
maintenance loop disabled, so nothing depends on timing. Requirements: 3.2, 3.4, 3.6, 5.10,
5.11, 22.3, 23.1-23.3, 2.13-2.15.

Synchronisation. The bridge handles the frames of one socket in order. ``sync`` sends a malformed
frame and waits for its ``INVALID_ENVELOPE`` notice; the notice is the last thing the server does
for that frame, so on return every earlier frame has been fully handled and the server is idle.
``TestClient`` cancels the app task as soon as a ``with websocket_connect`` block exits, which
would tear an in-flight SQLite write, so every block ends after a frame that is the server's last
action (the connect-time ``mode.state``, or the notice from ``sync``). An ``ack`` is not such a
frame: it is sent before the frame is processed.
"""
from __future__ import annotations

import json
import secrets
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from pydantic import SecretStr
from starlette.testclient import TestClient, WebSocketDenialResponse, WebSocketTestSession
from starlette.websockets import WebSocketDisconnect

from capme.app import AppParts, build_app, create_app
from capme.bridge.envelope import PROTOCOL_VERSION, Envelope, envelope_to_json
from capme.bridge.events import CognitiveMode, TextInput
from capme.bridge.server import ClientConnection
from capme.config import Settings
from capme.sessions import SessionManager

TOKEN = "unit-test-token-" + "x" * 32
BAD_TOKEN = "unit-test-token-" + "y" * 32
AUTH = {"Authorization": f"Bearer {TOKEN}"}


class Clock:
    def __init__(self) -> None:
        self.t = 5000.0

    def __call__(self) -> float:
        return self.t


def settings(**kw: Any) -> Settings:
    return Settings(bearer_token=SecretStr(TOKEN), **kw)


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def parts(tmp_path: Path, clock: Clock) -> AppParts:
    return build_app(settings(), l3_path=tmp_path / "l3.db", clock=clock, tick_interval_s=None)


@pytest.fixture
def client(parts: AppParts) -> Iterator[TestClient]:
    with TestClient(parts.asgi) as c:
        yield c


def url(client_id: UUID | str, client_type: str = "desktop") -> str:
    return f"/ws?client_id={client_id}&client_type={client_type}"


def envelope(type_: str, payload: dict[str, Any], *, v: int = PROTOCOL_VERSION) -> tuple[str, str]:
    env = Envelope(v=v, id=uuid4(), type=type_, ts=1, payload=payload)
    return str(env.id), envelope_to_json(env)


def read_until(ws: WebSocketTestSession, type_: str, key: str | None = None) -> dict[str, Any]:
    """Read frames until one of ``type_`` (whose payload ``id`` equals ``key``, if given)."""
    for _ in range(50):
        frame: dict[str, Any] = json.loads(ws.receive_text())
        if frame["type"] == type_ and (key is None or frame["payload"].get("id") == key):
            return frame
    raise AssertionError(f"no {type_} frame within 50 frames")


def sync(ws: WebSocketTestSession) -> None:
    """Return once every frame sent so far on ``ws`` is handled and the server is idle.

    Call only when no unread notice is pending on ``ws``.
    """
    ws.send_text("not json")
    assert read_until(ws, "notice")["payload"]["code"] == "INVALID_ENVELOPE"


# --- REST and auth (Req 23.1-23.3) ------------------------------------------------------------


def test_rest_requires_the_bearer_token(client: TestClient) -> None:
    assert client.get("/api/status").status_code == 401
    assert client.get("/api/status", headers={"Authorization": f"Bearer {BAD_TOKEN}"}).status_code == 401
    assert client.get("/api/status", headers={"Authorization": TOKEN}).status_code == 401
    assert client.get("/api/status", headers={"Authorization": "Bearer "}).status_code == 401
    assert client.get("/api/nope").status_code == 401  # auth runs before routing


def test_rest_status_reports_versions_and_counts(parts: AppParts, client: TestClient) -> None:
    res = client.get("/api/status", headers=AUTH)
    assert res.status_code == 200
    assert res.json() == {
        "protocol_version": PROTOCOL_VERSION,
        "csp_version": "1.1.0",
        "active_sessions": 0,
        "connected_clients": 0,
    }
    cid = uuid4()
    with client.websocket_connect(url(cid), headers=AUTH) as ws:
        read_until(ws, "mode.state")
        body = client.get("/api/status", headers=AUTH).json()
        assert (body["active_sessions"], body["connected_clients"]) == (1, 1)
    assert client.get("/api/status", headers=AUTH).json()["connected_clients"] == 0


def test_authenticated_unknown_route_is_404_and_status_is_get_only(client: TestClient) -> None:
    assert client.get("/api/nope", headers=AUTH).status_code == 404
    assert client.post("/api/status", headers=AUTH).status_code == 405


def test_status_never_contains_the_token(client: TestClient) -> None:
    assert TOKEN not in client.get("/api/status", headers=AUTH).text


# --- WebSocket auth and parameters ----------------------------------------------------------


def test_websocket_upgrade_without_a_valid_token_is_denied_before_the_handler(
    parts: AppParts, client: TestClient
) -> None:
    cid = uuid4()
    with pytest.raises(WebSocketDenialResponse) as none:
        client.websocket_connect(url(cid)).__enter__()
    assert none.value.status_code == 401
    with pytest.raises(WebSocketDenialResponse) as wrong:
        client.websocket_connect(url(cid), headers={"Authorization": f"Bearer {BAD_TOKEN}"}).__enter__()
    assert wrong.value.status_code == 401
    with pytest.raises(WebSocketDenialResponse):
        client.websocket_connect(url(cid), subprotocols=[f"capme.bearer.{BAD_TOKEN}"]).__enter__()
    assert parts.sessions.session_ids() == set()  # the handler never ran
    assert parts.bridge.connections() == []


def test_websocket_accepts_authorization_header_and_browser_subprotocol(client: TestClient) -> None:
    with client.websocket_connect(url(uuid4(), "android"), headers=AUTH) as ws:
        assert ws.accepted_subprotocol is None
        assert read_until(ws, "mode.state")["payload"]["device_class"] == "MOBILE_PORTRAIT_TOUCH"
    with client.websocket_connect(url(uuid4()), subprotocols=[f"capme.bearer.{TOKEN}"]) as ws:
        assert ws.accepted_subprotocol == f"capme.bearer.{TOKEN}"  # the browser requires an echo
        assert read_until(ws, "mode.state")["payload"]["device_class"] == "DESKTOP_LANDSCAPE"


@pytest.mark.parametrize(
    "query",
    [
        "client_id=not-a-uuid&client_type=desktop",
        f"client_id={uuid4()}&client_type=tablet",
        f"client_type=desktop",
        f"client_id={uuid4()}",
        "",
    ],
)
def test_websocket_with_bad_parameters_is_rejected(
    parts: AppParts, client: TestClient, query: str
) -> None:
    with pytest.raises(WebSocketDisconnect):
        client.websocket_connect(f"/ws?{query}", headers=AUTH).__enter__()
    assert parts.sessions.session_ids() == set()


# --- WebSocket behaviour (Req 3.2, 3.4, 5.10, 5.11) ------------------------------------------


def test_connect_sends_mode_state_first_and_registers_the_client(
    parts: AppParts, client: TestClient
) -> None:
    cid = uuid4()
    with client.websocket_connect(url(cid), headers=AUTH) as ws:
        frame = json.loads(ws.receive_text())
        assert frame["type"] == "mode.state" and frame["v"] == PROTOCOL_VERSION
        assert frame["payload"] == {
            "cognitive_mode": "MODE_3_DEEP_AUDIT",
            "device_class": "DESKTOP_LANDSCAPE",
            "manual_override": False,
            "affect": None,
            "activity_state": "UNKNOWN",
        }
        conn = parts.bridge.connection(cid)
        assert conn is not None and conn.session_id in parts.sessions.session_ids()
    assert parts.bridge.connection(cid) is None  # removed on disconnect


def test_inbound_envelope_is_acked_dispatched_once_and_a_duplicate_is_only_reacked(
    parts: AppParts, client: TestClient
) -> None:
    seen: list[str] = []

    async def handler(conn: ClientConnection, payload: Any) -> None:
        assert isinstance(payload, TextInput)
        seen.append(payload.text)

    parts.bridge.register(TextInput, handler)
    with client.websocket_connect(url(uuid4()), headers=AUTH) as ws:
        env_id, text = envelope("text.input", {"text": "hello"})
        ws.send_text(text)
        assert read_until(ws, "ack", env_id)["payload"] == {"id": env_id}
        ws.send_text(text)
        assert read_until(ws, "ack", env_id)
        sync(ws)
    assert seen == ["hello"]


def test_protocol_errors_get_notices(client: TestClient) -> None:
    with client.websocket_connect(url(uuid4()), headers=AUTH) as ws:
        ws.send_text("not json")
        assert read_until(ws, "notice")["payload"]["code"] == "INVALID_ENVELOPE"  # Req 3.12
        ws.send_bytes(b"\x00\x01")
        assert read_until(ws, "notice")["payload"]["code"] == "INVALID_ENVELOPE"
        _, bad_version = envelope("text.input", {"text": "x"}, v=PROTOCOL_VERSION + 1)
        ws.send_text(bad_version)
        assert read_until(ws, "notice")["payload"]["code"] == "PROTOCOL_VERSION_MISMATCH"
        _, bad_payload = envelope("text.input", {"text": ""})
        ws.send_text(bad_payload)
        assert read_until(ws, "notice")["payload"]["code"] == "INVALID_PAYLOAD"
        sync(ws)  # the socket is still healthy after every error


def test_a_failing_handler_does_not_close_the_socket(
    parts: AppParts, client: TestClient
) -> None:
    async def boom(conn: ClientConnection, payload: Any) -> None:
        raise RuntimeError("handler failure")

    parts.bridge.register(TextInput, boom)
    with client.websocket_connect(url(uuid4()), headers=AUTH) as ws:
        _, text = envelope("text.input", {"text": "hi"})
        ws.send_text(text)
        read_until(ws, "ack")  # acked before the handler runs and fails
        sync(ws)  # the socket is still serving frames afterwards


def test_mode_state_and_control_frames_drive_the_session(
    parts: AppParts, client: TestClient
) -> None:
    cid = uuid4()
    with client.websocket_connect(url(cid, "android"), headers=AUTH) as ws:
        read_until(ws, "mode.state")
        conn = parts.bridge.connection(cid)
        assert conn is not None
        _, report = envelope(
            "mode.state",
            {
                "cognitive_mode": "MODE_1_KINETIC",
                "device_class": "MOBILE_PORTRAIT_TOUCH",
                "manual_override": True,
                "affect": None,
                "activity_state": "RUNNING",
            },
        )
        ws.send_text(report)
        _, disable = envelope("control", {"action": "capme_disable"})
        ws.send_text(disable)
        sync(ws)
        assert conn.cognitive_mode is CognitiveMode.MODE_1_KINETIC and conn.manual_override
        assert conn.activity_state.value == "RUNNING"
        assert parts.sessions.csp_enabled(conn.session_id) is False
        _, enable = envelope("control", {"action": "capme_enable"})
        ws.send_text(enable)
        sync(ws)
        assert parts.sessions.csp_enabled(conn.session_id) is True


def test_unacknowledged_frames_are_replayed_before_new_ones_on_reconnect(client: TestClient) -> None:
    cid = uuid4()
    with client.websocket_connect(url(cid), headers=AUTH) as ws:
        first = json.loads(ws.receive_text())  # never acked
    with client.websocket_connect(url(cid), headers=AUTH) as ws:
        replayed = json.loads(ws.receive_text())
        fresh = json.loads(ws.receive_text())
        assert replayed == first  # Req 3.6: same envelope, original order
        assert fresh["type"] == "mode.state" and fresh["id"] != first["id"]
        _, text = envelope("ack", {"id": first["id"]})
        ws.send_text(text)  # an ack is processed silently
        sync(ws)
    with client.websocket_connect(url(cid), headers=AUTH) as ws:
        ids = [json.loads(ws.receive_text())["id"] for _ in range(2)]
        assert first["id"] not in ids  # acknowledged envelopes are not replayed again


def test_second_client_joins_the_same_session_with_its_own_mode(
    parts: AppParts, client: TestClient
) -> None:
    with client.websocket_connect(url(uuid4(), "desktop"), headers=AUTH) as dws:
        with client.websocket_connect(url(uuid4(), "android"), headers=AUTH) as aws:
            d, a = sorted(parts.bridge.connections(), key=lambda c: c.client_type)
            assert d.client_type == "android" and a.client_type == "desktop"
            assert a.session_id == d.session_id
            assert (a.cognitive_mode, d.cognitive_mode) == (
                CognitiveMode.MODE_3_DEEP_AUDIT,
                CognitiveMode.MODE_2_GLANCEABLE,
            )
            assert read_until(dws, "mode.state") and read_until(aws, "mode.state")
    assert parts.bridge.connections() == []


def test_session_ends_after_the_idle_period_with_no_client(
    parts: AppParts, client: TestClient, clock: Clock
) -> None:
    cid = uuid4()
    with client.websocket_connect(url(cid), headers=AUTH) as ws:
        read_until(ws, "mode.state")
        sid = next(iter(parts.sessions.session_ids()))
    assert parts.sessions.get(sid) is not None
    clock.t += parts.settings.session_idle_s - 1
    parts.sessions.sweep()
    assert parts.sessions.get(sid) is not None
    clock.t += 1
    assert parts.sessions.sweep() == [sid]
    with client.websocket_connect(url(cid), headers=AUTH) as ws:
        read_until(ws, "mode.state")
        assert sid not in parts.sessions.session_ids()  # a new session


# --- factory ---------------------------------------------------------------------------------


def test_session_idle_setting_is_used(tmp_path: Path) -> None:
    p = build_app(settings(session_idle_s=42), l3_path=tmp_path / "l3.db", tick_interval_s=None)
    assert isinstance(p.sessions, SessionManager) and p.sessions.idle_s == 42


def test_create_app_returns_the_auth_wrapped_app_and_runs_the_lifespan(tmp_path: Path) -> None:
    app = create_app(settings(), l3_path=tmp_path / "l3.db", tick_interval_s=None)
    with TestClient(app) as c:
        assert c.get("/api/status").status_code == 401
        assert c.get("/api/status", headers=AUTH).status_code == 200


def test_lifespan_with_the_maintenance_loop_starts_and_stops_cleanly(tmp_path: Path) -> None:
    app = create_app(settings(), l3_path=tmp_path / "l3.db", tick_interval_s=3600)
    with TestClient(app) as c:  # the loop sleeps for an hour; shutdown cancels it
        assert c.get("/api/status", headers=AUTH).status_code == 200


def test_create_app_reads_settings_from_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = secrets.token_urlsafe(32)
    monkeypatch.setenv("CAPME_BEARER_TOKEN", token)
    monkeypatch.setenv("CAPME_SECRETS_FILE", str(tmp_path / "absent.env"))
    monkeypatch.setenv("CAPME_SESSION_IDLE_S", "77")
    parts = build_app(l3_path=tmp_path / "l3.db", tick_interval_s=None)
    assert parts.sessions.idle_s == 77
    with TestClient(parts.asgi) as c:
        assert c.get("/api/status", headers={"Authorization": f"Bearer {token}"}).status_code == 200
        assert c.get("/api/status", headers=AUTH).status_code == 401


def test_main_runs_the_factory_this_module_provides() -> None:
    import capme.main as main_module

    module_name, _, attr = main_module.APP_FACTORY.partition(":")
    assert module_name == "capme.app" and attr == "create_app"
    assert callable(create_app)
