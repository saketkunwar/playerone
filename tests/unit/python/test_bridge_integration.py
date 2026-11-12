"""Task 9.3: end-to-end bridge scenarios through the FastAPI app, in process.

Everything runs against ``capme.app.build_app`` with Starlette's ``TestClient`` (no listening
port, no uvicorn.run). Tokens are dummies, databases live in ``tmp_path``, time is an injected
clock and the background maintenance loop is off: a test advances the clock and calls
``bridge.tick()`` itself, so nothing sleeps and nothing asserts on elapsed time.

Requirements: 3.5-3.8 (journal, replay, resend, dedupe, as far as the server observes them),
5.1-5.4 and 5.9-5.12 (desktop focus rule, manual override and the 10 s spacing over the wire),
23.1-23.3 (bearer token on every REST path and WebSocket handshake, constant-time comparison,
the token never in a response, a log line or the database).

Synchronisation. The server handles the frames of one socket in order. ``drain`` sends a
malformed frame and collects everything up to its ``INVALID_ENVELOPE`` notice, which is the last
thing the server does for that frame, so on return every earlier frame has been handled and the
server is idle. A ``TestClient`` socket block must end on such a point (see test_bridge_app.py).
That notice is a journaled envelope: it is replayed on the next connect unless acked, so
``connect`` reads exactly the number of frames the journal says are pending, plus the new
``mode.state``.

Drive the bridge from the test thread with ``client.portal.call``: it runs a coroutine on the
event loop the app runs on.
"""
from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.routing import APIWebSocketRoute
from pydantic import SecretStr
from starlette.testclient import TestClient, WebSocketDenialResponse, WebSocketTestSession
from starlette.types import ASGIApp, Message
from starlette.websockets import WebSocketDisconnect

from capme.app import AppParts, build_app
from capme.bridge.envelope import PROTOCOL_VERSION, Envelope, envelope_to_json
from capme.bridge.events import CognitiveMode, RenderCell, TextInput
from capme.bridge.mode_detector import MIN_AUTO_SPACING_S
from capme.bridge.server import ClientConnection
from capme.config import Settings
from capme.csp.models import CSP
from capme.security import auth as auth_module

TOKEN = "integration-token-" + "a" * 32
BAD_TOKEN = "integration-token-" + "b" * 32
AUTH = {"Authorization": f"Bearer {TOKEN}"}
M1 = CognitiveMode.MODE_1_KINETIC
M2 = CognitiveMode.MODE_2_GLANCEABLE
M3 = CognitiveMode.MODE_3_DEEP_AUDIT


class Clock:
    def __init__(self) -> None:
        self.t = 10_000.0

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


def make_settings(**kw: Any) -> Settings:
    return Settings(bearer_token=SecretStr(TOKEN), **kw)


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def parts(tmp_path: Path, clock: Clock) -> AppParts:
    built = build_app(make_settings(), l3_path=tmp_path / "l3.db", clock=clock, tick_interval_s=None)
    # These tests count engine envelopes exactly (Req 3.5-3.8); the agent frontend's journaled
    # project.list on connect is covered by its own tests, so it is detached here.
    assert built.projects is not None
    built.bridge.connect_hooks.remove(built.projects.send_list)
    return built


@pytest.fixture
def client(parts: AppParts) -> Iterator[TestClient]:
    with TestClient(parts.asgi) as c:
        yield c


# --- helpers --------------------------------------------------------------------------------


def ws_url(client_id: UUID, client_type: str = "desktop") -> str:
    return f"/ws?client_id={client_id}&client_type={client_type}"


def wire(type_: str, payload: dict[str, Any], *, v: int = PROTOCOL_VERSION) -> tuple[str, str]:
    env = Envelope(v=v, id=uuid4(), type=type_, ts=1, payload=payload)
    return str(env.id), envelope_to_json(env)


def mode_report(mode: CognitiveMode, *, override: bool, device: str = "DESKTOP_LANDSCAPE") -> str:
    return wire(
        "mode.state",
        {
            "cognitive_mode": mode.value,
            "device_class": device,
            "manual_override": override,
            "affect": None,
        },
    )[1]


def take(ws: WebSocketTestSession, n: int) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for _ in range(n):
        frame: dict[str, Any] = json.loads(ws.receive_text())
        out.append(frame)
    return out


def drain(ws: WebSocketTestSession) -> list[dict[str, Any]]:
    """Handle every frame sent so far; return all frames the server sent, notice last."""
    ws.send_text("not json")
    frames: list[dict[str, Any]] = []
    for _ in range(200):
        frame: dict[str, Any] = json.loads(ws.receive_text())
        frames.append(frame)
        if frame["type"] == "notice" and frame["payload"]["code"] == "INVALID_ENVELOPE":
            return frames
    raise AssertionError("no INVALID_ENVELOPE notice within 200 frames")


def of_type(frames: list[dict[str, Any]], type_: str) -> list[dict[str, Any]]:
    return [f for f in frames if f["type"] == type_]


def send_ack(ws: WebSocketTestSession, envelope_id: str) -> None:
    ws.send_text(wire("ack", {"id": envelope_id})[1])


def pending_ids(client: TestClient, parts: AppParts, cid: UUID) -> list[str]:
    rows = client.portal.call(parts.journal.pending, cid)  # type: ignore[union-attr]
    return [str(r.envelope_id) for r in rows]


@contextmanager
def connect(
    client: TestClient,
    parts: AppParts,
    cid: UUID,
    client_type: str = "desktop",
    headers: dict[str, str] | None = None,
) -> Iterator[tuple[WebSocketTestSession, list[dict[str, Any]]]]:
    """Open the socket; yield it with the connect frames (replayed envelopes, then mode.state)."""
    expected = len(pending_ids(client, parts, cid)) + 1
    with client.websocket_connect(ws_url(cid, client_type), headers=headers or AUTH) as ws:
        yield ws, take(ws, expected)


def csp() -> CSP:
    return CSP.model_validate(
        {
            "epistemic_summary": {
                "earcon_cue": "CHIME_VERIFIED",
                "dominant_derivation": "DIRECT_EXTRACTION",
                "has_unresolved_conflict": False,
            },
            "spoken_projection": {
                "bluf_headline": "Done",
                "voice_options_prompt": "",
                "grammar_triggers": [],
            },
            "csp_version": "1",
            "message_id": str(uuid4()),
            "provenance_ledger": [],
            "audit_claims": [],
        }
    )


def conn_of(parts: AppParts, cid: UUID) -> ClientConnection:
    conn = parts.bridge.connection(cid)
    assert conn is not None
    return conn


def call_http(
    app: ASGIApp,
    method: str,
    path: str,
    headers: list[tuple[bytes, bytes]] | None = None,
    query: bytes = b"",
) -> tuple[int, dict[str, str], bytes]:
    """Send one raw HTTP request to the ASGI app: (status, response headers, body)."""
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": query,
        "root_path": "",
        "headers": headers or [],
        "client": ("testclient", 5000),
        "server": ("testserver", 80),
    }
    sent: list[Message] = []

    async def receive() -> Message:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Message) -> None:
        sent.append(message)

    asyncio.run(app(scope, receive, send))  # type: ignore[arg-type]
    start = next(m for m in sent if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    hdrs = {k.decode().lower(): v.decode("latin-1") for k, v in start["headers"]}
    return int(start["status"]), hdrs, body


# --- connect -> mode.state -> csp / ack / dedupe / replay across two reconnects (3.5-3.8) -----


def test_journal_replays_in_order_and_acked_envelopes_drop_out_across_two_reconnects(
    parts: AppParts, client: TestClient
) -> None:
    cid = uuid4()

    # Connection 1: mode.state (E1) then csp.ready (E2). The client acks neither.
    with connect(client, parts, cid) as (ws, first):
        assert [f["type"] for f in first] == ["mode.state"]
        sid = conn_of(parts, cid).session_id
        assert client.portal.call(parts.bridge.send_csp_ready, sid, csp()) is True  # type: ignore[union-attr]
        e2 = take(ws, 1)[0]
        assert e2["type"] == "csp.ready"
        assert e2["payload"]["render_cell"] == RenderCell.DEEP_AUDIT_DESKTOP.value
    e1 = first[0]

    # Connection 2: replay [E1, E2] in original order, then the new mode.state (E3).
    with connect(client, parts, cid) as (ws, second):
        assert [f["id"] for f in second[:2]] == [e1["id"], e2["id"]]  # Req 3.6
        assert second[:2] == [e1, e2]  # byte-for-byte the same envelopes
        e3 = second[2]
        assert e3["type"] == "mode.state" and e3["id"] not in (e1["id"], e2["id"])
        send_ack(ws, e1["id"])  # acks only E1
        tail = drain(ws)
        n1 = tail[-1]  # the sync notice is journaled too
        assert of_type(tail, "ack") == []  # an ack is never itself acked (Req 3.4)
    assert pending_ids(client, parts, cid) == [e2["id"], e3["id"], n1["id"]]

    # Connection 3: E1 is gone, the rest replays in order, new frames come last.
    with connect(client, parts, cid) as (ws, third):
        assert [f["id"] for f in third[:3]] == [e2["id"], e3["id"], n1["id"]]
        e4 = third[3]
        assert e4["type"] == "mode.state" and e4["id"] not in (e1["id"], e2["id"], e3["id"])
        for f in third:
            send_ack(ws, f["id"])  # ack everything, including the replay
        drain(ws)
    assert len(pending_ids(client, parts, cid)) == 1  # only the notice of this last drain


def test_csp_ready_replays_with_the_render_cell_it_was_sent_with(
    parts: AppParts, client: TestClient
) -> None:
    """Req 6.3 across a reconnect: a later mode change does not rewrite a journaled csp.ready."""
    cid = uuid4()
    with connect(client, parts, cid, "android") as (ws, first):
        send_ack(ws, first[0]["id"])
        sid = conn_of(parts, cid).session_id
        client.portal.call(parts.bridge.send_csp_ready, sid, csp())  # type: ignore[union-attr]
        sent = take(ws, 1)[0]
        assert sent["payload"]["render_cell"] == RenderCell.GLANCEABLE_MOBILE.value
        ws.send_text(mode_report(M1, override=True, device="MOBILE_PORTRAIT_TOUCH"))
        drain(ws)
    with connect(client, parts, cid, "android") as (ws, frames):
        replayed = next(f for f in frames if f["type"] == "csp.ready")
        assert replayed == sent
        assert replayed["payload"]["render_cell"] == RenderCell.GLANCEABLE_MOBILE.value
        new_state = frames[-1]["payload"]
        assert new_state["cognitive_mode"] == M1.value and new_state["manual_override"] is True
        drain(ws)


def test_resent_client_envelopes_are_acked_again_but_processed_once_in_order(
    parts: AppParts, client: TestClient
) -> None:
    """Req 3.7 as the server observes it: a reconnecting client resends its unacked journal."""
    seen: list[str] = []

    async def handler(conn: ClientConnection, payload: Any) -> None:
        assert isinstance(payload, TextInput)
        seen.append(payload.text)

    parts.bridge.register(TextInput, handler)
    cid = uuid4()
    a_id, a = wire("text.input", {"text": "A"})
    b_id, b = wire("text.input", {"text": "B"})
    c_id, c = wire("text.input", {"text": "C"})
    d_id, d = wire("text.input", {"text": "D"})

    with connect(client, parts, cid) as (ws, _):
        for text in (a, b, c):
            ws.send_text(text)
        acks = of_type(drain(ws), "ack")
        # The client only saw the ack for A before the link dropped; B and C stay in its journal.
        assert [f["payload"]["id"] for f in acks] == [a_id, b_id, c_id]
    assert seen == ["A", "B", "C"]

    with connect(client, parts, cid) as (ws, _):
        for text in (b, c, d):  # journal resent in original order, then new traffic
            ws.send_text(text)
        acks = of_type(drain(ws), "ack")
        assert [f["payload"]["id"] for f in acks] == [b_id, c_id, d_id]  # duplicates are acked
    assert seen == ["A", "B", "C", "D"]  # Req 3.8: no reprocessing, new traffic keeps its order


def test_a_resent_rejected_envelope_is_acked_each_time_but_noticed_once(
    parts: AppParts, client: TestClient
) -> None:
    cid = uuid4()
    bad_id, bad = wire("text.input", {"text": "x"}, v=PROTOCOL_VERSION + 1)  # Req 3.10
    with connect(client, parts, cid) as (ws, _):
        ws.send_text(bad)
        first = drain(ws)
        ws.send_text(bad)
        second = drain(ws)
    assert [f["payload"]["id"] for f in of_type(first, "ack")] == [bad_id]
    assert [f["payload"]["id"] for f in of_type(second, "ack")] == [bad_id]
    codes_first = [f["payload"]["code"] for f in of_type(first, "notice")]
    codes_second = [f["payload"]["code"] for f in of_type(second, "notice")]
    assert codes_first.count("PROTOCOL_VERSION_MISMATCH") == 1
    assert "PROTOCOL_VERSION_MISMATCH" not in codes_second  # discarded as already processed


def test_dedupe_survives_session_expiry_and_a_server_restart(
    tmp_path: Path, clock: Clock
) -> None:
    """Processed ids and the journal live in L3, not in the session, so they outlive both."""
    db = tmp_path / "l3.db"
    cid = uuid4()
    x_id, x = wire("text.input", {"text": "X"})
    seen: list[str] = []

    async def handler(conn: ClientConnection, payload: Any) -> None:
        assert isinstance(payload, TextInput)
        seen.append(payload.text)

    first_app = build_app(make_settings(), l3_path=db, clock=clock, tick_interval_s=None)
    first_app.bridge.register(TextInput, handler)
    with TestClient(first_app.asgi) as client:
        with connect(client, first_app, cid) as (ws, frames):
            first_state = frames[0]
            ws.send_text(x)
            drain(ws)
        old_sid = next(iter(first_app.sessions.session_ids()))
        clock.advance(first_app.settings.session_idle_s)  # the session expires
        client.portal.call(first_app.bridge.tick)  # type: ignore[union-attr]
        assert old_sid not in first_app.sessions.session_ids()
        with connect(client, first_app, cid) as (ws, frames):
            assert frames[0] == first_state  # unacked journal row replays after the session died
            assert conn_of(first_app, cid).session_id != old_sid
            ws.send_text(x)
            drain(ws)
    assert seen == ["X"]

    # A new process on the same database: sessions are gone, the journal and processed ids stay.
    second_app = build_app(make_settings(), l3_path=db, clock=clock, tick_interval_s=None)
    second_app.bridge.register(TextInput, handler)
    with TestClient(second_app.asgi) as client:
        assert second_app.sessions.session_ids() == set()
        with connect(client, second_app, cid) as (ws, frames):
            assert frames[0] == first_state
            ws.send_text(x)
            acks = of_type(drain(ws), "ack")
            assert [f["payload"]["id"] for f in acks] == [x_id]
    assert seen == ["X"]


# --- desktop focus rule and manual override over the wire (Req 5.1-5.4, 5.9, 5.10, 5.12) ------


def set_focus(client: TestClient, parts: AppParts, cid: UUID, focused: bool) -> None:
    assert parts.bridge.modes is not None
    client.portal.call(parts.bridge.modes.set_desktop_focus, conn_of(parts, cid), focused)  # type: ignore[union-attr]


def tick(client: TestClient, parts: AppParts) -> None:
    client.portal.call(parts.bridge.tick)  # type: ignore[union-attr]


def mode_states(frames: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [f["payload"] for f in of_type(frames, "mode.state")]


def test_focus_rule_defers_inside_the_ten_second_window_and_applies_when_it_ends(
    parts: AppParts, client: TestClient, clock: Clock
) -> None:
    cid = uuid4()
    with connect(client, parts, cid) as (ws, first):
        assert first[0]["payload"]["cognitive_mode"] == M3.value  # Req 5.11 desktop default
        # The client's own detector moves to GLANCEABLE: an automatic change at time t0.
        ws.send_text(mode_report(M2, override=False))
        assert mode_states(drain(ws)) == []  # a report is not echoed back
        assert conn_of(parts, cid).cognitive_mode is M2

        set_focus(client, parts, cid, True)  # Req 5.4 wants M3, but t0 + 0 s < 10 s
        assert mode_states(drain(ws)) == []
        assert conn_of(parts, cid).cognitive_mode is M2

        clock.advance(MIN_AUTO_SPACING_S - 0.001)
        tick(client, parts)
        assert mode_states(drain(ws)) == []  # not yet: 9.999 s since the last automatic change
        assert conn_of(parts, cid).cognitive_mode is M2

        clock.advance(0.001)  # exactly 10 s: the interval has ended
        tick(client, parts)
        announced = mode_states(drain(ws))
        assert [p["cognitive_mode"] for p in announced] == [M3.value]  # Req 5.12, 5.13
        assert announced[0]["manual_override"] is False
        assert conn_of(parts, cid).cognitive_mode is M3

        tick(client, parts)  # nothing pending any more
        assert mode_states(drain(ws)) == []


def test_focus_rule_applies_at_once_when_no_automatic_change_happened_recently(
    parts: AppParts, client: TestClient, clock: Clock
) -> None:
    cid = uuid4()
    with connect(client, parts, cid) as (ws, _):
        ws.send_text(mode_report(M2, override=False))
        drain(ws)
        clock.advance(MIN_AUTO_SPACING_S)  # the client's change is now 10 s old
        set_focus(client, parts, cid, True)
        assert [p["cognitive_mode"] for p in mode_states(drain(ws))] == [M3.value]
        set_focus(client, parts, cid, False)  # Req 5.9: no rule applies, the mode is retained
        assert mode_states(drain(ws)) == []
        assert conn_of(parts, cid).cognitive_mode is M3


def test_manual_override_beats_the_focus_rule_and_clearing_it_applies_the_rule_at_once(
    parts: AppParts, client: TestClient, clock: Clock
) -> None:
    cid = uuid4()
    with connect(client, parts, cid) as (ws, _):
        ws.send_text(mode_report(M1, override=True))  # Req 5.1
        drain(ws)
        set_focus(client, parts, cid, True)
        clock.advance(10 * MIN_AUTO_SPACING_S)
        tick(client, parts)
        assert mode_states(drain(ws)) == []  # Req 5.2: held while the override is on
        conn = conn_of(parts, cid)
        assert (conn.cognitive_mode, conn.manual_override) == (M1, True)

        # The user clears the override with no time passed since the last report: Req 5.3 exempts
        # the evaluation from the 10 s spacing and the server announces the result.
        ws.send_text(mode_report(M1, override=False))
        announced = mode_states(drain(ws))
        assert [(p["cognitive_mode"], p["manual_override"]) for p in announced] == [(M3.value, False)]
        conn = conn_of(parts, cid)
        assert (conn.cognitive_mode, conn.manual_override) == (M3, False)


def test_a_manual_selection_cancels_a_deferred_focus_evaluation(
    parts: AppParts, client: TestClient, clock: Clock
) -> None:
    cid = uuid4()
    with connect(client, parts, cid) as (ws, _):
        ws.send_text(mode_report(M2, override=False))
        drain(ws)
        set_focus(client, parts, cid, True)  # deferred to t0 + 10 s
        record = parts.sessions.get(conn_of(parts, cid).session_id).modes[cid]  # type: ignore[union-attr]
        assert record.pending_reeval_at is not None
        ws.send_text(mode_report(M1, override=True))  # manual selection (exempt from spacing)
        drain(ws)
        assert record.pending_reeval_at is None
        clock.advance(MIN_AUTO_SPACING_S)
        tick(client, parts)
        assert mode_states(drain(ws)) == []
        assert conn_of(parts, cid).cognitive_mode is M1


def test_focus_never_changes_an_android_client_and_clients_keep_separate_modes(
    parts: AppParts, client: TestClient
) -> None:
    desktop_id, phone_id = uuid4(), uuid4()
    with connect(client, parts, desktop_id) as (dws, _):
        with connect(client, parts, phone_id, "android") as (pws, _):
            assert conn_of(parts, desktop_id).session_id == conn_of(parts, phone_id).session_id
            pws.send_text(mode_report(M1, override=True, device="MOBILE_PORTRAIT_TOUCH"))
            drain(pws)
            set_focus(client, parts, phone_id, True)  # Req 5.10: the focus rule is desktop-only
            set_focus(client, parts, desktop_id, True)
            assert mode_states(drain(pws)) == []
            assert conn_of(parts, phone_id).cognitive_mode is M1
            assert conn_of(parts, desktop_id).cognitive_mode is M3
            assert mode_states(drain(dws)) == []  # the desktop was already in M3: no change
        drain(dws)


def test_a_reconnecting_client_keeps_its_mode_and_override_inside_the_session(
    parts: AppParts, client: TestClient, clock: Clock
) -> None:
    cid = uuid4()
    with connect(client, parts, cid) as (ws, _):
        ws.send_text(mode_report(M1, override=True))
        drain(ws)
    clock.advance(parts.settings.session_idle_s - 1)
    with connect(client, parts, cid) as (ws, frames):
        state = frames[-1]["payload"]
        assert (state["cognitive_mode"], state["manual_override"]) == (M1.value, True)  # Req 5.11
        drain(ws)


# --- idle and expired sessions (Req 20.1, 5.11, 2.15) ---------------------------------------


def test_a_session_with_a_connected_client_never_expires(
    parts: AppParts, client: TestClient, clock: Clock
) -> None:
    cid = uuid4()
    with connect(client, parts, cid) as (ws, _):
        sid = conn_of(parts, cid).session_id
        clock.advance(10 * parts.settings.session_idle_s)
        tick(client, parts)
        assert parts.sessions.get(sid) is not None
        body = client.get("/api/status", headers=AUTH).json()
        assert (body["active_sessions"], body["connected_clients"]) == (1, 1)
        drain(ws)


def test_idle_clock_starts_when_the_last_client_leaves(
    parts: AppParts, client: TestClient, clock: Clock
) -> None:
    first, second = uuid4(), uuid4()
    idle = parts.settings.session_idle_s
    with connect(client, parts, first) as (fws, _):
        sid = conn_of(parts, first).session_id
        with connect(client, parts, second, "android") as (sws, _):
            drain(sws)
        clock.advance(idle)  # the second client left long ago, the first is still connected
        tick(client, parts)
        assert parts.sessions.get(sid) is not None
        drain(fws)
    clock.advance(idle - 1)  # the first client has now been gone for idle - 1 s
    tick(client, parts)
    assert parts.sessions.get(sid) is not None
    assert client.get("/api/status", headers=AUTH).json()["active_sessions"] == 1
    clock.advance(1)
    tick(client, parts)
    assert parts.sessions.get(sid) is None
    assert client.get("/api/status", headers=AUTH).json() == {
        "protocol_version": PROTOCOL_VERSION,
        "csp_version": "1.0.0",
        "active_sessions": 0,
        "connected_clients": 0,
    }


def test_an_expired_session_resets_mode_override_and_csp_switch(
    parts: AppParts, client: TestClient, clock: Clock
) -> None:
    cid = uuid4()
    with connect(client, parts, cid) as (ws, _):
        old_sid = conn_of(parts, cid).session_id
        ws.send_text(mode_report(M1, override=True))
        ws.send_text(wire("control", {"action": "capme_disable"})[1])
        drain(ws)
        assert parts.sessions.csp_enabled(old_sid) is False
        # Req 2.14: no csp.ready is sent while generation is disabled
        assert client.portal.call(parts.bridge.send_csp_ready, old_sid, csp()) is False  # type: ignore[union-attr]
        assert of_type(drain(ws), "csp.ready") == []
    clock.advance(parts.settings.session_idle_s)
    tick(client, parts)
    assert parts.sessions.get(old_sid) is None

    with connect(client, parts, cid) as (ws, frames):
        new_sid = conn_of(parts, cid).session_id
        assert new_sid != old_sid
        state = frames[-1]["payload"]
        assert (state["cognitive_mode"], state["manual_override"]) == (M3.value, False)  # Req 5.11
        assert parts.sessions.csp_enabled(new_sid) is True  # Req 2.15
        assert client.portal.call(parts.bridge.send_csp_ready, new_sid, csp()) is True  # type: ignore[union-attr]
        assert len(of_type(drain(ws), "csp.ready")) == 1


# --- authentication: every REST path and the WebSocket handshake (Req 23.1-23.3) ------------


def _walk(routes: Any, prefix: str = "") -> Iterator[tuple[str, set[str], bool]]:
    """(path, methods, is_websocket) for every route, descending into included routers.

    FastAPI releases keep included routers in a wrapper object, so look for its
    ``original_router`` rather than relying on ``app.routes`` being flat.
    """
    for route in routes:
        inner = getattr(route, "original_router", None)
        if inner is not None:
            yield from _walk(inner.routes, prefix + route.include_context.prefix)
        elif isinstance(route, APIWebSocketRoute):
            yield prefix + route.path, set(), True
        elif hasattr(route, "path"):
            yield prefix + route.path, set(getattr(route, "methods", None) or {"GET"}), False


def http_routes(parts: AppParts) -> list[tuple[str, set[str]]]:
    """Every HTTP route of the app (including FastAPI's own docs routes) with its methods."""
    found: dict[str, set[str]] = {}
    for path, methods, is_ws in _walk(parts.fastapi.router.routes):
        if not is_ws:
            found.setdefault(path, set()).update(methods)
    for path, ops in parts.fastapi.openapi()["paths"].items():  # also what the schema declares
        found.setdefault(path, set()).update(m.upper() for m in ops)
    return [(p.replace("{", "x").replace("}", "x"), m) for p, m in sorted(found.items())]


def test_the_app_registers_routes_this_suite_knows_how_to_probe(parts: AppParts) -> None:
    paths = {p for p, _ in http_routes(parts)}
    assert "/api/status" in paths
    assert ("/ws", set(), True) in list(_walk(parts.fastapi.router.routes))


def test_every_route_rejects_every_method_without_a_token_and_runs_no_handler(
    parts: AppParts, client: TestClient
) -> None:
    probe_methods = ("GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS")
    for path, _ in http_routes(parts):
        for method in probe_methods:
            res = client.request(method, path)
            assert res.status_code == 401, (method, path)
            assert res.headers["www-authenticate"] == "Bearer"
            assert res.text == "unauthorized"
    assert parts.sessions.session_ids() == set() and parts.bridge.connections() == []


def test_every_route_accepts_the_token_with_the_methods_it_declares(
    parts: AppParts, client: TestClient
) -> None:
    for path, methods in http_routes(parts):
        method = "GET" if "GET" in methods else sorted(methods)[0]
        assert client.request(method, path, headers=AUTH).status_code != 401, (method, path)


@pytest.mark.parametrize(
    "headers",
    [
        pytest.param({}, id="missing"),
        pytest.param({"Authorization": ""}, id="empty header"),
        pytest.param({"Authorization": "Bearer"}, id="scheme only"),
        pytest.param({"Authorization": "Bearer "}, id="empty token"),
        pytest.param({"Authorization": TOKEN}, id="no scheme"),
        pytest.param({"Authorization": f"Basic {TOKEN}"}, id="wrong scheme"),
        pytest.param({"Authorization": f"Token {TOKEN}"}, id="other scheme"),
        pytest.param({"Authorization": f"Bearer {BAD_TOKEN}"}, id="wrong token"),
        pytest.param({"Authorization": f"Bearer {TOKEN[:-1]}"}, id="prefix of the token"),
        pytest.param({"Authorization": f"Bearer {TOKEN}x"}, id="token plus suffix"),
        pytest.param({"Authorization": f"Bearer {TOKEN.upper()}"}, id="upper-cased token"),
        pytest.param({"Authorization": f"Bearer {TOKEN} {TOKEN}"}, id="token twice"),
        pytest.param({"Authorization": f"Bearer x{TOKEN}"}, id="token with a prefix"),
        pytest.param({"X-Api-Key": TOKEN}, id="other header"),
        pytest.param({"Cookie": f"token={TOKEN}"}, id="cookie"),
        pytest.param({"Proxy-Authorization": f"Bearer {TOKEN}"}, id="proxy header"),
    ],
)
def test_rest_rejects_every_wrong_way_to_present_a_token(
    client: TestClient, headers: dict[str, str]
) -> None:
    res = client.get("/api/status", headers=headers)
    assert res.status_code == 401
    assert TOKEN not in res.text and BAD_TOKEN not in res.text
    assert TOKEN not in str(dict(res.headers)) and BAD_TOKEN not in str(dict(res.headers))


@pytest.mark.parametrize("name", ["token", "access_token", "bearer_token", "authorization", "capme_token"])
def test_a_query_string_token_is_not_a_credential(client: TestClient, name: str) -> None:
    """The design allows only the Authorization header and the WebSocket subprotocol."""
    assert client.get(f"/api/status?{name}={TOKEN}").status_code == 401
    cid = uuid4()
    with pytest.raises(WebSocketDenialResponse) as denied:
        client.websocket_connect(f"{ws_url(cid)}&{name}={TOKEN}").__enter__()
    assert denied.value.status_code == 401


def test_bearer_scheme_is_case_insensitive_but_the_token_is_exact(client: TestClient) -> None:
    assert client.get("/api/status", headers={"Authorization": f"bearer {TOKEN}"}).status_code == 200
    assert client.get("/api/status", headers={"Authorization": f"BEARER {TOKEN}"}).status_code == 200
    assert client.get("/api/status", headers={"Authorization": f"Bearer   {TOKEN}  "}).status_code == 200
    assert client.get("/api/status", headers={"Authorization": f"bearer {TOKEN.swapcase()}"}).status_code == 401


def test_a_non_ascii_authorization_header_is_a_plain_401(client: TestClient) -> None:
    res = client.get("/api/status", headers=[(b"authorization", b"Bearer \xff\xfe\xc3\x28")])  # type: ignore[arg-type]
    assert res.status_code == 401


def test_static_asset_paths_are_the_only_exemption(parts: AppParts) -> None:
    app = parts.asgi
    for method, path in [("GET", "/"), ("GET", "/index.html"), ("GET", "/assets/app.js"),
                         ("GET", "/assets/css/main.css"), ("GET", "/favicon.ico"),
                         ("HEAD", "/assets/app.js")]:
        status, _, _ = call_http(app, method, path)
        assert status != 401, (method, path)  # no static files are mounted yet: 404, not 401
    for method, path in [
        ("POST", "/"),
        ("PUT", "/assets/app.js"),
        ("DELETE", "/index.html"),
        ("GET", "/assets/../api/status"),
        ("GET", "/assets/%2e%2e/api/status"),
        ("GET", "/assets/a b"),
        ("GET", "/assets/"),
        ("GET", "/index.html/"),
        ("GET", "/index.htm"),
        ("GET", "/api/status"),
        ("GET", "/docs"),
        ("GET", "/openapi.json"),
        ("GET", "/ws"),
    ]:
        status, _, _ = call_http(app, method, path)
        assert status == 401, (method, path)


def test_a_websocket_never_gets_the_static_exemption(client: TestClient) -> None:
    for path in ("/", "/assets/app.js", "/favicon.ico"):
        with pytest.raises(WebSocketDenialResponse) as denied:
            client.websocket_connect(path).__enter__()
        assert denied.value.status_code == 401


def test_websocket_handshake_variants(parts: AppParts, client: TestClient) -> None:
    cid = uuid4()
    bad = [
        {},
        {"headers": {"Authorization": ""}},
        {"headers": {"Authorization": f"Bearer {BAD_TOKEN}"}},
        {"headers": {"Authorization": f"Basic {TOKEN}"}},
        {"subprotocols": [f"capme.bearer.{BAD_TOKEN}"]},
        {"subprotocols": ["capme.bearer."]},
        {"subprotocols": [TOKEN]},
        {"subprotocols": [f"capme.bearer.{TOKEN}x"]},
        {"subprotocols": [f"CAPME.BEARER.{TOKEN}"]},
        {"subprotocols": ["json", "v1"]},
    ]
    for kwargs in bad:
        with pytest.raises(WebSocketDenialResponse) as denied:
            client.websocket_connect(ws_url(cid), **kwargs).__enter__()  # type: ignore[arg-type]
        assert denied.value.status_code == 401, kwargs
        assert denied.value.headers["www-authenticate"] == "Bearer"
        assert TOKEN not in denied.value.text and BAD_TOKEN not in denied.value.text
    assert parts.sessions.session_ids() == set()  # Req 23.2: no part of the request processed
    assert parts.bridge.connections() == []
    assert pending_ids(client, parts, cid) == []

    with connect(client, parts, cid, headers=AUTH) as (ws, frames):  # Android style
        assert ws.accepted_subprotocol is None
        assert frames[-1]["type"] == "mode.state"
        drain(ws)
    # Browser style: the bearer entry among other offered subprotocols.
    with client.websocket_connect(
        ws_url(uuid4()), subprotocols=["json", f"capme.bearer.{TOKEN}"]
    ) as ws:
        assert ws.accepted_subprotocol == f"capme.bearer.{TOKEN}"
        frames = take(ws, 1)
        assert TOKEN not in json.dumps(frames)
        drain(ws)


def test_the_comparison_is_made_with_hmac_compare_digest(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Req 23.3: every credential check, REST and WebSocket, goes through compare_digest."""
    calls: list[tuple[bytes, bytes]] = []
    real = auth_module.hmac.compare_digest

    def spy(a: Any, b: Any) -> bool:
        calls.append((bytes(a), bytes(b)))
        return bool(real(a, b))

    monkeypatch.setattr(auth_module.hmac, "compare_digest", spy)
    assert client.get("/api/status", headers={"Authorization": f"Bearer {BAD_TOKEN}"}).status_code == 401
    assert client.get("/api/status", headers={"Authorization": "Bearer short"}).status_code == 401
    assert client.get("/api/status", headers=AUTH).status_code == 200
    with pytest.raises(WebSocketDenialResponse):
        client.websocket_connect(ws_url(uuid4()), subprotocols=[f"capme.bearer.{BAD_TOKEN}"]).__enter__()
    with client.websocket_connect(ws_url(uuid4()), subprotocols=[f"capme.bearer.{TOKEN}"]) as ws:
        take(ws, 1)
        drain(ws)
    assert len(calls) == 5
    assert all(expected == TOKEN.encode() for _, expected in calls)
    assert [presented == TOKEN.encode() for presented, _ in calls] == [False, False, True, False, True]
    # A missing token is rejected without a comparison, which leaks nothing about the token.
    calls.clear()
    assert client.get("/api/status").status_code == 401
    assert calls == []


# --- the token never appears in a response, a log line, an error body or the database ------


def test_the_token_is_never_in_a_response_log_or_database(
    tmp_path: Path, clock: Clock, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    caplog.set_level(logging.DEBUG)
    db = tmp_path / "l3.db"
    parts = build_app(make_settings(), l3_path=db, clock=clock, tick_interval_s=None)

    async def boom(conn: ClientConnection, payload: Any) -> None:
        raise RuntimeError("handler failure")

    parts.bridge.register(TextInput, boom)  # exercises the app's log.exception path
    seen_responses: list[str] = []
    with TestClient(parts.asgi) as client:
        for headers in (None, {"Authorization": f"Bearer {BAD_TOKEN}"}, AUTH):
            for method, path in [
                ("GET", "/api/status"),
                ("GET", "/api/nope"),
                ("POST", "/api/status"),
                ("GET", "/docs"),
                ("GET", "/openapi.json"),
                ("GET", "/ws"),
            ]:
                res = client.request(method, path, headers=headers)
                seen_responses.append(res.text + str(dict(res.headers)))
        res = client.get(f"/api/status?token={TOKEN}")
        seen_responses.append(res.text + str(dict(res.headers)))
        for kwargs in (
            {},
            {"headers": {"Authorization": f"Bearer {BAD_TOKEN}"}},
            {"subprotocols": [f"capme.bearer.{BAD_TOKEN}"]},
        ):
            with pytest.raises(WebSocketDenialResponse) as denied:
                client.websocket_connect(ws_url(uuid4()), **kwargs).__enter__()  # type: ignore[arg-type]
            seen_responses.append(denied.value.text + str(dict(denied.value.headers)))
        with pytest.raises(WebSocketDisconnect):  # authenticated but bad parameters
            client.websocket_connect("/ws?client_id=nope&client_type=desktop", headers=AUTH).__enter__()

        cid = uuid4()
        frames: list[dict[str, Any]] = []
        with connect(client, parts, cid, headers=AUTH) as (ws, first):
            frames += first
            ws.send_text(wire("text.input", {"text": "boom"})[1])  # handler raises, socket lives
            ws.send_bytes(b"\x00")
            ws.send_text(wire("text.input", {"text": ""})[1])
            frames += drain(ws)
        with client.websocket_connect(
            ws_url(uuid4()), subprotocols=[f"capme.bearer.{TOKEN}"]
        ) as ws:
            frames += take(ws, 1)
            frames += drain(ws)
    assert any(f["type"] == "notice" for f in frames)

    for blob in [*seen_responses, json.dumps(frames)]:
        assert TOKEN not in blob and BAD_TOKEN not in blob

    # Log lines the server wrote (the test client's own httpx/httpcore lines are not the server).
    server_logs = "\n".join(
        r.getMessage() + (r.exc_text or "") + str(r.args)
        for r in caplog.records
        if not r.name.startswith(("httpx", "httpcore", "anyio"))
    )
    assert "handler failure" in server_logs  # the failing handler was logged, without the token
    assert TOKEN not in server_logs and BAD_TOKEN not in server_logs
    out = capsys.readouterr()
    assert TOKEN not in out.out + out.err and BAD_TOKEN not in out.out + out.err

    # Object representations and the database (journal, processed ids) hold no token.
    assert TOKEN not in repr(parts) and TOKEN not in repr(parts.settings)
    for suffix in ("", "-wal", "-shm"):
        path = Path(str(db) + suffix)
        if path.exists():
            assert TOKEN.encode() not in path.read_bytes(), path.name


def test_rest_error_bodies_do_not_echo_what_the_client_sent(client: TestClient) -> None:
    for res in (
        client.get("/api/nope", headers=AUTH),  # 404
        client.post("/api/status", headers=AUTH),  # 405
        client.get("/api/status", headers={"Authorization": f"Bearer {BAD_TOKEN}"}),  # 401
    ):
        assert res.status_code in (401, 404, 405)
        assert TOKEN not in res.text and BAD_TOKEN not in res.text


def test_tokens_do_not_expire_so_idle_sessions_and_credentials_are_independent(
    parts: AppParts, client: TestClient, clock: Clock
) -> None:
    """The bearer token is static (Req 23.6). Session expiry never invalidates it."""
    cid = uuid4()
    with connect(client, parts, cid) as (ws, _):
        drain(ws)
    clock.advance(100 * parts.settings.session_idle_s)
    tick(client, parts)
    assert parts.sessions.session_ids() == set()
    assert client.get("/api/status", headers=AUTH).status_code == 200
    with connect(client, parts, cid) as (ws, frames):
        assert frames[-1]["type"] == "mode.state"
        drain(ws)


def test_no_registered_callback_hooks_into_unauthenticated_traffic(
    parts: AppParts, client: TestClient
) -> None:
    calls: list[str] = []

    async def spy(conn: ClientConnection, payload: Any) -> None:
        calls.append("handled")

    parts.bridge.register(TextInput, spy)
    cid = uuid4()
    with pytest.raises(WebSocketDenialResponse):
        client.websocket_connect(ws_url(cid)).__enter__()
    assert client.get("/api/status").status_code == 401
    with connect(client, parts, cid) as (ws, _):
        ws.send_text(wire("text.input", {"text": "authorised"})[1])
        drain(ws)
    assert calls == ["handled"]  # only the authenticated frame reached a handler

