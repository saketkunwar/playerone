"""Task 9.2: sessions, backend Mode_Detector and the bridge's session handling, in process.

No sockets, no sleeping: time comes from an injected clock and the bridge runs against a fake
socket and a ``tmp_path`` L3 database. Requirements: 2.13-2.15, 3.2, 3.4, 5.1-5.4, 5.9-5.13,
6.1-6.3.
"""
from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, TypeVar
from uuid import UUID, uuid4

import pytest

from capme.bridge.envelope import PROTOCOL_VERSION, Envelope, envelope_to_json
from capme.bridge.events import (
    ActivityState,
    CognitiveMode,
    Control,
    DeviceClass,
    ModeState,
    RenderCell,
)
from capme.bridge.journal import Journal
from capme.bridge.mode_detector import (
    MIN_AUTO_SPACING_S,
    RENDER_CELL,
    default_mode_for,
    device_class_for,
    render_cell_for,
)
from capme.bridge.server import CapmeBridge, ClientConnection
from capme.csp.models import CSP
from capme.memory.l1 import SessionMemory
from capme.sessions import SessionManager

T = TypeVar("T")

M1 = CognitiveMode.MODE_1_KINETIC
M2 = CognitiveMode.MODE_2_GLANCEABLE
M3 = CognitiveMode.MODE_3_DEEP_AUDIT
IDLE_S = 1800.0


def run(coro: Awaitable[T]) -> T:
    return asyncio.run(coro)  # type: ignore[arg-type]


class Clock:
    def __init__(self, start: float = 1000.0) -> None:
        self.t = start

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


class FakeWs:
    def __init__(self) -> None:
        self.sent: list[str] = []
        self.on_send: Callable[[], None] | None = None

    async def send_text(self, data: str) -> None:
        self.sent.append(data)
        if self.on_send is not None:
            self.on_send()

    def frames(self, type_: str | None = None) -> list[dict[str, Any]]:
        out = [json.loads(f) for f in self.sent]
        return out if type_ is None else [f for f in out if f["type"] == type_]

    def payloads(self, type_: str) -> list[dict[str, Any]]:
        return [f["payload"] for f in self.frames(type_)]


def wire(type_: str, payload: dict[str, Any], *, v: int = PROTOCOL_VERSION) -> str:
    return envelope_to_json(Envelope(v=v, id=uuid4(), type=type_, ts=1, payload=payload))


def report(mode: CognitiveMode, *, override: bool, device: str = "DESKTOP_LANDSCAPE",
           activity: str | None = None) -> str:
    payload: dict[str, Any] = {
        "cognitive_mode": mode.value,
        "device_class": device,
        "manual_override": override,
        "affect": None,
    }
    if activity is not None:
        payload["activity_state"] = activity
    return wire("mode.state", payload)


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


def with_bridge(
    tmp_path: Path,
    body: Callable[[CapmeBridge, Clock], Awaitable[T]],
    *,
    idle_s: float = IDLE_S,
) -> T:
    async def go() -> T:
        clock = Clock()
        sessions = SessionManager(idle_s=idle_s, clock=clock)
        journal = Journal(tmp_path / "l3.db")
        try:
            return await body(CapmeBridge(journal=journal, sessions=sessions), clock)
        finally:
            await journal.close()

    return run(go())


# --- Render_Cell table (Req 6.1) ------------------------------------------------------------

EXPECTED_CELLS = {
    (M1, DeviceClass.MOBILE_PORTRAIT_TOUCH): RenderCell.KINETIC_MOBILE,
    (M1, DeviceClass.DESKTOP_LANDSCAPE): RenderCell.KINETIC_DESKTOP,
    (M2, DeviceClass.MOBILE_PORTRAIT_TOUCH): RenderCell.GLANCEABLE_MOBILE,
    (M2, DeviceClass.DESKTOP_LANDSCAPE): RenderCell.GLANCEABLE_DESKTOP,
    (M3, DeviceClass.MOBILE_PORTRAIT_TOUCH): RenderCell.DEEP_AUDIT_MOBILE,
    (M3, DeviceClass.DESKTOP_LANDSCAPE): RenderCell.DEEP_AUDIT_DESKTOP,
}


def test_render_cell_table_maps_each_pair_to_one_distinct_cell() -> None:
    assert dict(RENDER_CELL) == EXPECTED_CELLS
    assert len(set(RENDER_CELL.values())) == 6 == len(RenderCell)
    for (mode, device), cell in EXPECTED_CELLS.items():
        assert render_cell_for(mode, device) is cell
        assert render_cell_for(mode, device) is cell  # same pair, same cell


def test_device_class_and_default_mode_follow_client_type() -> None:
    assert device_class_for("android") is DeviceClass.MOBILE_PORTRAIT_TOUCH
    assert device_class_for("desktop") is DeviceClass.DESKTOP_LANDSCAPE
    assert default_mode_for("android") is M2
    assert default_mode_for("desktop") is M3
    with pytest.raises(ValueError):
        device_class_for("tablet")
    with pytest.raises(ValueError):
        default_mode_for("tablet")


# --- sessions (Req 2.15, 5.11, 20.1; design "Session") ---------------------------------------


def test_sessions_reject_non_positive_idle() -> None:
    with pytest.raises(ValueError):
        SessionManager(idle_s=0)
    with pytest.raises(ValueError):
        SessionManager(idle_s=-1)


def test_clients_share_the_active_session_and_a_new_session_enables_csp() -> None:
    sm = SessionManager(idle_s=IDLE_S, clock=Clock())
    a, b = uuid4(), uuid4()
    s1 = sm.join(a)
    s2 = sm.join(b)
    assert s1 is s2
    assert s1.clients == {a, b}
    assert s1.csp_enabled is True  # Req 2.15
    assert sm.session_ids() == {s1.session_id}
    assert sm.get(s1.session_id) is s1
    assert sm.get(uuid4()) is None


def test_session_idle_expiry_boundary_and_l1_clearing() -> None:
    clock = Clock()
    mem = SessionMemory()
    sm = SessionManager(idle_s=IDLE_S, clock=clock, memory=mem)
    client = uuid4()
    session = sm.join(client)
    sid = str(session.session_id)
    other = "another-session"
    mem.cognitive_mode[sid] = "MODE_1_KINETIC"
    mem.this_once[sid] = {"pacing": "slow"}
    mem.cognitive_mode[other] = "MODE_2_GLANCEABLE"

    sm.leave(session.session_id, client)
    assert session.idle_since == clock.t
    clock.advance(IDLE_S - 1)
    assert sm.sweep() == []
    assert sm.get(session.session_id) is session
    assert sid in mem.session_ids()

    clock.advance(1)  # exactly idle_s after the last client left
    assert sm.sweep() == [session.session_id]
    assert sm.get(session.session_id) is None
    assert sid not in mem.session_ids()  # Req 20.1: L1 cleared, THIS_ONCE overrides gone
    assert mem.cognitive_mode == {other: "MODE_2_GLANCEABLE"}  # other L1 keys untouched
    assert sm.sweep() == []


def test_session_with_a_connected_client_never_expires() -> None:
    clock = Clock()
    sm = SessionManager(idle_s=IDLE_S, clock=clock)
    a, b = uuid4(), uuid4()
    session = sm.join(a)
    sm.join(b)
    sm.leave(session.session_id, a)
    clock.advance(10 * IDLE_S)
    assert sm.sweep() == []
    assert session.idle_since is None  # b is still connected
    sm.leave(session.session_id, b)
    assert session.idle_since == clock.t


def test_reconnect_inside_idle_window_rejoins_and_after_expiry_starts_a_new_session() -> None:
    clock = Clock()
    sm = SessionManager(idle_s=IDLE_S, clock=clock)
    client = uuid4()
    first = sm.join(client)
    sm.set_csp_enabled(first.session_id, False)
    sm.leave(first.session_id, client)

    clock.advance(IDLE_S - 1)
    again = sm.join(client)
    assert again is first and again.idle_since is None
    assert again.csp_enabled is False  # same session, flag kept

    sm.leave(first.session_id, client)
    clock.advance(IDLE_S)
    fresh = sm.join(client)  # join sweeps first, so no explicit sweep is needed
    assert fresh.session_id != first.session_id
    assert sm.get(first.session_id) is None
    assert fresh.csp_enabled is True  # Req 2.15 again for the new session


def test_leave_and_end_are_safe_for_unknown_sessions() -> None:
    sm = SessionManager(idle_s=IDLE_S, clock=Clock())
    sm.leave(uuid4(), uuid4())
    sm.end(uuid4())
    assert sm.set_csp_enabled(uuid4(), False) is False
    assert sm.csp_enabled(uuid4()) is True


# --- connect: registration, Device_Class, initial mode.state (Req 5.10, 5.11) ----------------


def test_connect_registers_clients_with_device_class_and_initial_mode_state(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, clock: Clock) -> None:
        dws, aws = FakeWs(), FakeWs()
        d = await bridge.on_connect(dws, uuid4(), "desktop")
        a = await bridge.on_connect(aws, uuid4(), "android")
        assert d.session_id == a.session_id
        assert (d.device_class, d.cognitive_mode) == (DeviceClass.DESKTOP_LANDSCAPE, M3)
        assert (a.device_class, a.cognitive_mode) == (DeviceClass.MOBILE_PORTRAIT_TOUCH, M2)
        assert not d.manual_override and not a.manual_override
        assert a.activity_state is ActivityState.UNKNOWN
        assert bridge.connection(d.client_id) is d
        assert set(map(id, bridge.connections())) == {id(d), id(a)}
        assert dws.payloads("mode.state") == [
            {"cognitive_mode": "MODE_3_DEEP_AUDIT", "device_class": "DESKTOP_LANDSCAPE",
             "manual_override": False, "affect": None, "activity_state": "UNKNOWN"}
        ]
        assert aws.payloads("mode.state") == [
            {"cognitive_mode": "MODE_2_GLANCEABLE", "device_class": "MOBILE_PORTRAIT_TOUCH",
             "manual_override": False, "affect": None, "activity_state": "UNKNOWN"}
        ]

    with_bridge(tmp_path, body)


def test_connect_with_unknown_client_type_is_refused_without_starting_a_session(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, clock: Clock) -> None:
        with pytest.raises(ValueError):
            await bridge.on_connect(FakeWs(), uuid4(), "tablet")
        assert bridge.sessions is not None and bridge.sessions.session_ids() == set()
        assert bridge.connections() == []

    with_bridge(tmp_path, body)


def test_bridge_without_sessions_keeps_the_transport_core_behaviour(tmp_path: Path) -> None:
    async def go() -> None:
        journal = Journal(tmp_path / "l3.db")
        try:
            bridge = CapmeBridge(journal=journal)
            ws = FakeWs()
            c1 = await bridge.on_connect(ws, uuid4(), "desktop")
            c2 = await bridge.on_connect(FakeWs(), uuid4(), "android")
            assert c1.session_id != c2.session_id  # fresh id per connection, as in task 8.2
            assert ws.sent == []  # no mode.state without sessions
            await bridge.on_text_frame(c1, report(M1, override=True))
            assert c1.cognitive_mode is M3  # no built-in mode handling
            await bridge.tick()  # no-op
            await bridge.on_disconnect(c1)
            assert bridge.connection(c1.client_id) is None
            assert await bridge.send_csp_ready(c1.session_id, csp()) is True
        finally:
            await journal.close()

    run(go())


def test_modes_are_separate_per_client(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, clock: Clock) -> None:
        d = await bridge.on_connect(FakeWs(), uuid4(), "desktop")
        a = await bridge.on_connect(FakeWs(), uuid4(), "android")
        await bridge.on_text_frame(a, report(M1, override=True, device="MOBILE_PORTRAIT_TOUCH"))
        assert (a.cognitive_mode, a.manual_override) == (M1, True)
        assert (d.cognitive_mode, d.manual_override) == (M3, False)

    with_bridge(tmp_path, body)


def test_reconnect_in_same_session_keeps_mode_and_override_then_expiry_resets(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, clock: Clock) -> None:
        cid = uuid4()
        ws1 = FakeWs()
        conn = await bridge.on_connect(ws1, cid, "android")
        await bridge.on_text_frame(
            conn, report(M1, override=True, device="MOBILE_PORTRAIT_TOUCH", activity="WALKING")
        )
        await bridge.on_disconnect(conn)

        clock.advance(IDLE_S - 1)
        ws2 = FakeWs()
        back = await bridge.on_connect(ws2, cid, "android")
        assert back.session_id == conn.session_id
        assert (back.cognitive_mode, back.manual_override) == (M1, True)
        assert back.activity_state is ActivityState.WALKING
        # The unacknowledged connect-time mode.state is replayed first (Req 3.6), then the
        # current state follows.
        assert [p["cognitive_mode"] for p in ws2.payloads("mode.state")] == [
            "MODE_2_GLANCEABLE",
            "MODE_1_KINETIC",
        ]

        await bridge.on_disconnect(back)
        clock.advance(IDLE_S)
        ws3 = FakeWs()
        fresh = await bridge.on_connect(ws3, cid, "android")
        assert fresh.session_id != conn.session_id
        assert (fresh.cognitive_mode, fresh.manual_override) == (M2, False)  # Req 5.11 defaults
        assert fresh.activity_state is ActivityState.UNKNOWN

    with_bridge(tmp_path, body)


def test_disconnect_forgets_the_connection_and_a_replaced_socket_is_ignored(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, clock: Clock) -> None:
        assert bridge.sessions is not None
        cid = uuid4()
        old = await bridge.on_connect(FakeWs(), cid, "desktop")
        new = await bridge.on_connect(FakeWs(), cid, "desktop")  # reconnect before the old socket closed
        await bridge.on_disconnect(old)  # stale: must not remove the new connection
        assert bridge.connection(cid) is new
        assert bridge.sessions.get(new.session_id) is not None
        assert cid in bridge.sessions.get(new.session_id).clients  # type: ignore[union-attr]

        await bridge.on_disconnect(new)
        assert bridge.connection(cid) is None
        session = bridge.sessions.get(new.session_id)
        assert session is not None and session.idle_since == clock.t
        await bridge.on_disconnect(new)  # twice is harmless

    with_bridge(tmp_path, body)


# --- mode.state reports from clients (Req 5.1, 5.2, 5.10) ------------------------------------


def test_client_report_updates_the_connection_and_is_not_echoed(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, clock: Clock) -> None:
        ws = FakeWs()
        conn = await bridge.on_connect(ws, uuid4(), "android")
        before = len(ws.sent)
        await bridge.on_text_frame(
            conn, report(M3, override=False, device="MOBILE_PORTRAIT_TOUCH", activity="STILL")
        )
        assert (conn.cognitive_mode, conn.manual_override) == (M3, False)
        assert conn.activity_state is ActivityState.STILL
        assert ws.frames("mode.state")[1:] == []  # only the connect-time mode.state
        # one ack for the report, nothing else
        assert [f["type"] for f in ws.frames()[before:]] == ["ack"]

        await bridge.on_text_frame(conn, report(M1, override=True, device="MOBILE_PORTRAIT_TOUCH"))
        assert (conn.cognitive_mode, conn.manual_override) == (M1, True)  # Req 5.1
        assert conn.activity_state is ActivityState.UNKNOWN  # absent activity_state -> UNKNOWN

    with_bridge(tmp_path, body)


def test_report_cannot_change_the_device_class(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, clock: Clock) -> None:
        conn = await bridge.on_connect(FakeWs(), uuid4(), "desktop")
        await bridge.on_text_frame(conn, report(M2, override=False, device="MOBILE_PORTRAIT_TOUCH"))
        assert conn.device_class is DeviceClass.DESKTOP_LANDSCAPE  # Req 5.10
        assert conn.cognitive_mode is M2  # the mode itself is still taken

    with_bridge(tmp_path, body)


def test_registered_mode_state_handler_still_runs_after_the_built_in_handling(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, clock: Clock) -> None:
        seen: list[tuple[CognitiveMode, CognitiveMode]] = []

        async def handler(conn: ClientConnection, payload: Any) -> None:
            assert isinstance(payload, ModeState)
            seen.append((payload.cognitive_mode, conn.cognitive_mode))

        bridge.register(ModeState, handler)
        conn = await bridge.on_connect(FakeWs(), uuid4(), "desktop")
        await bridge.on_text_frame(conn, report(M1, override=True))
        assert seen == [(M1, M1)]  # connection already updated when the handler runs

    with_bridge(tmp_path, body)


# --- manual override vs auto-detection (Req 5.1-5.3) ----------------------------------------


def test_manual_override_beats_the_focus_rule_until_cleared(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, clock: Clock) -> None:
        assert bridge.modes is not None
        ws = FakeWs()
        conn = await bridge.on_connect(ws, uuid4(), "desktop")
        await bridge.modes.select_mode(conn, M1)  # Req 5.1
        assert (conn.cognitive_mode, conn.manual_override) == (M1, True)
        assert ws.payloads("mode.state")[-1] == {
            "cognitive_mode": "MODE_1_KINETIC", "device_class": "DESKTOP_LANDSCAPE",
            "manual_override": True, "affect": None, "activity_state": "UNKNOWN",
        }

        sent = len(ws.sent)
        await bridge.modes.set_desktop_focus(conn, True)  # Req 5.2: held
        clock.advance(10 * MIN_AUTO_SPACING_S)
        await bridge.tick()
        assert conn.cognitive_mode is M1 and len(ws.sent) == sent

        await bridge.modes.clear_override(conn)  # Req 5.3: rules evaluated at once
        assert (conn.cognitive_mode, conn.manual_override) == (M3, False)
        assert ws.payloads("mode.state")[-1]["cognitive_mode"] == "MODE_3_DEEP_AUDIT"
        assert ws.payloads("mode.state")[-1]["manual_override"] is False
        assert len(ws.sent) == sent + 1  # exactly one announcement

    with_bridge(tmp_path, body)


def test_clear_override_is_exempt_from_the_ten_second_spacing(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, clock: Clock) -> None:
        assert bridge.modes is not None
        conn = await bridge.on_connect(FakeWs(), uuid4(), "desktop")
        await bridge.on_text_frame(conn, report(M2, override=False))  # client auto change at t0
        await bridge.modes.set_desktop_focus(conn, True)  # deferred: inside 10 s
        assert conn.cognitive_mode is M2
        await bridge.modes.select_mode(conn, M1)
        clock.advance(1)  # still inside the 10 s window of the auto change
        await bridge.modes.clear_override(conn)
        assert conn.cognitive_mode is M3  # applied immediately

    with_bridge(tmp_path, body)


def test_client_clearing_its_override_is_evaluated_at_once(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, clock: Clock) -> None:
        assert bridge.modes is not None
        ws = FakeWs()
        conn = await bridge.on_connect(ws, uuid4(), "desktop")
        await bridge.modes.set_desktop_focus(conn, True)
        await bridge.on_text_frame(conn, report(M1, override=True))
        assert conn.cognitive_mode is M1
        await bridge.on_text_frame(conn, report(M1, override=False))  # the UI toggle is cleared
        assert (conn.cognitive_mode, conn.manual_override) == (M3, False)
        assert ws.payloads("mode.state")[-1]["cognitive_mode"] == "MODE_3_DEEP_AUDIT"

    with_bridge(tmp_path, body)


def test_clear_override_on_android_retains_the_mode_and_announces_the_override_change(
    tmp_path: Path,
) -> None:
    async def body(bridge: CapmeBridge, clock: Clock) -> None:
        assert bridge.modes is not None
        ws = FakeWs()
        conn = await bridge.on_connect(ws, uuid4(), "android")
        await bridge.modes.select_mode(conn, M1)
        await bridge.modes.clear_override(conn)
        # No backend rule applies to Android (rules 5.5-5.7 run on the phone): Req 5.9 retains M1.
        assert (conn.cognitive_mode, conn.manual_override) == (M1, False)
        assert ws.payloads("mode.state")[-1]["manual_override"] is False

    with_bridge(tmp_path, body)


def test_voice_mode_selection_also_sends_the_set_mode_notice(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, clock: Clock) -> None:
        assert bridge.modes is not None
        ws = FakeWs()
        conn = await bridge.on_connect(ws, uuid4(), "android")
        await bridge.modes.select_mode(conn, M3, voice=True)
        assert conn.manual_override is True and conn.cognitive_mode is M3
        assert ws.payloads("notice") == [{"code": "SET_MODE", "text": "MODE_3_DEEP_AUDIT"}]
        assert ws.payloads("mode.state")[-1]["manual_override"] is True
        await bridge.modes.select_mode(conn, M1)  # not a voice command: no notice
        assert len(ws.payloads("notice")) == 1

    with_bridge(tmp_path, body)


# --- desktop focus rule and spacing (Req 5.4, 5.9, 5.12, 5.13) -------------------------------


def test_focus_rule_sets_deep_audit_and_unfocus_retains_the_mode(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, clock: Clock) -> None:
        assert bridge.modes is not None
        ws = FakeWs()
        conn = await bridge.on_connect(ws, uuid4(), "desktop")
        await bridge.on_text_frame(conn, report(M2, override=False))
        clock.advance(MIN_AUTO_SPACING_S)  # leave the spacing window of the client's own change
        sent = len(ws.sent)
        await bridge.modes.set_desktop_focus(conn, True)  # Req 5.4
        assert conn.cognitive_mode is M3
        assert ws.payloads("mode.state")[-1]["cognitive_mode"] == "MODE_3_DEEP_AUDIT"  # Req 5.13
        assert len(ws.sent) == sent + 1

        await bridge.modes.set_desktop_focus(conn, False)  # Req 5.9: no rule applies, retain
        assert conn.cognitive_mode is M3 and len(ws.sent) == sent + 1

        await bridge.modes.set_desktop_focus(conn, True)  # already M3: nothing to announce
        assert len(ws.sent) == sent + 1

    with_bridge(tmp_path, body)


def test_focus_rule_change_is_deferred_until_ten_seconds_after_the_last_auto_change(
    tmp_path: Path,
) -> None:
    async def body(bridge: CapmeBridge, clock: Clock) -> None:
        assert bridge.modes is not None
        ws = FakeWs()
        conn = await bridge.on_connect(ws, uuid4(), "desktop")
        await bridge.on_text_frame(conn, report(M2, override=False))  # auto change at t = start
        start = clock.t
        await bridge.modes.set_desktop_focus(conn, True)
        sent = len(ws.sent)
        assert conn.cognitive_mode is M2  # Req 5.12: inside the window

        clock.advance(MIN_AUTO_SPACING_S - 0.001)
        await bridge.tick()
        assert conn.cognitive_mode is M2 and len(ws.sent) == sent

        clock.t = start + MIN_AUTO_SPACING_S  # the interval ends: re-evaluated
        await bridge.tick()
        assert conn.cognitive_mode is M3
        assert ws.payloads("mode.state")[-1]["cognitive_mode"] == "MODE_3_DEEP_AUDIT"
        assert len(ws.sent) == sent + 1

        await bridge.tick()  # nothing pending any more
        assert len(ws.sent) == sent + 1

    with_bridge(tmp_path, body)


def test_a_deferred_change_is_dropped_when_focus_is_lost_or_an_override_is_set(
    tmp_path: Path,
) -> None:
    async def body(bridge: CapmeBridge, clock: Clock) -> None:
        assert bridge.modes is not None
        conn = await bridge.on_connect(FakeWs(), uuid4(), "desktop")
        await bridge.on_text_frame(conn, report(M2, override=False))
        await bridge.modes.set_desktop_focus(conn, True)  # deferred
        await bridge.modes.set_desktop_focus(conn, False)  # rule no longer applies
        clock.advance(MIN_AUTO_SPACING_S)
        await bridge.tick()
        assert conn.cognitive_mode is M2

        await bridge.modes.set_desktop_focus(conn, True)  # deferred again? last change was 10 s ago
        assert conn.cognitive_mode is M3  # window already over: applied at once
        await bridge.on_text_frame(conn, report(M2, override=False))
        await bridge.modes.set_desktop_focus(conn, True)  # deferred
        await bridge.modes.select_mode(conn, M1)  # manual selection cancels it
        clock.advance(MIN_AUTO_SPACING_S)
        await bridge.tick()
        assert (conn.cognitive_mode, conn.manual_override) == (M1, True)

    with_bridge(tmp_path, body)


def test_focus_rule_does_not_apply_to_android(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, clock: Clock) -> None:
        assert bridge.modes is not None
        ws = FakeWs()
        conn = await bridge.on_connect(ws, uuid4(), "android")
        sent = len(ws.sent)
        await bridge.modes.set_desktop_focus(conn, True)  # Req 5.10
        clock.advance(100)
        await bridge.tick()
        assert conn.cognitive_mode is M2 and len(ws.sent) == sent

    with_bridge(tmp_path, body)


def test_report_while_focused_is_corrected_after_the_spacing_window(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, clock: Clock) -> None:
        assert bridge.modes is not None
        ws = FakeWs()
        conn = await bridge.on_connect(ws, uuid4(), "desktop")
        await bridge.modes.set_desktop_focus(conn, True)
        await bridge.on_text_frame(conn, report(M2, override=False))  # disagrees with the focus rule
        assert conn.cognitive_mode is M2
        clock.advance(MIN_AUTO_SPACING_S)
        await bridge.tick()
        assert conn.cognitive_mode is M3
        assert ws.payloads("mode.state")[-1]["cognitive_mode"] == "MODE_3_DEEP_AUDIT"

    with_bridge(tmp_path, body)


def test_tick_ends_idle_sessions(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, clock: Clock) -> None:
        assert bridge.sessions is not None
        conn = await bridge.on_connect(FakeWs(), uuid4(), "desktop")
        await bridge.on_disconnect(conn)
        clock.advance(IDLE_S)
        assert bridge.sessions.get(conn.session_id) is not None  # nothing runs on its own
        await bridge.tick()
        assert bridge.sessions.get(conn.session_id) is None

    with_bridge(tmp_path, body)


def test_tick_ignores_connections_whose_session_is_gone(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, clock: Clock) -> None:
        assert bridge.sessions is not None and bridge.modes is not None
        conn = await bridge.on_connect(FakeWs(), uuid4(), "desktop")
        bridge.sessions.end(conn.session_id)
        await bridge.tick()  # no record for the connection: skipped, no error
        await bridge.modes.set_desktop_focus(conn, True)
        await bridge.modes.select_mode(conn, M1)
        await bridge.modes.clear_override(conn)
        await bridge.modes.announce(conn)
        await bridge.on_text_frame(conn, report(M1, override=True))
        assert conn.cognitive_mode is M3  # unchanged

    with_bridge(tmp_path, body)


# --- control: CSP generation flag (Req 2.13-2.15) --------------------------------------------


def test_capme_disable_and_enable_set_the_session_flag(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, clock: Clock) -> None:
        assert bridge.sessions is not None
        d = await bridge.on_connect(FakeWs(), uuid4(), "desktop")
        a = await bridge.on_connect(FakeWs(), uuid4(), "android")
        sid = d.session_id
        assert bridge.sessions.csp_enabled(sid) is True  # Req 2.15

        await bridge.on_text_frame(d, wire("control", {"action": "capme_disable"}))
        assert bridge.sessions.csp_enabled(sid) is False  # Req 2.14, session-wide
        assert bridge.sessions.csp_enabled(a.session_id) is False

        for action in ("stop", "pause", "resume"):  # owned by the audio task: flag untouched
            await bridge.on_text_frame(d, wire("control", {"action": action}))
        assert bridge.sessions.csp_enabled(sid) is False

        await bridge.on_text_frame(a, wire("control", {"action": "capme_enable"}))
        assert bridge.sessions.csp_enabled(sid) is True  # Req 2.13

    with_bridge(tmp_path, body)


def test_control_handler_registered_by_a_later_task_still_runs(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, clock: Clock) -> None:
        assert bridge.sessions is not None
        actions: list[str] = []

        async def handler(conn: ClientConnection, payload: Any) -> None:
            assert isinstance(payload, Control)
            actions.append(payload.action)

        bridge.register(Control, handler)
        conn = await bridge.on_connect(FakeWs(), uuid4(), "desktop")
        await bridge.on_text_frame(conn, wire("control", {"action": "capme_disable"}))
        await bridge.on_text_frame(conn, wire("control", {"action": "stop"}))
        assert actions == ["capme_disable", "stop"]
        assert bridge.sessions.csp_enabled(conn.session_id) is False

    with_bridge(tmp_path, body)


def test_invalid_control_payload_leaves_the_flag_alone_and_sends_a_notice(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, clock: Clock) -> None:
        assert bridge.sessions is not None
        ws = FakeWs()
        conn = await bridge.on_connect(ws, uuid4(), "desktop")
        await bridge.on_text_frame(conn, wire("control", {"action": "capme_nope"}))
        assert bridge.sessions.csp_enabled(conn.session_id) is True
        assert ws.payloads("notice")[-1]["code"] == "INVALID_PAYLOAD"  # Req 3.11

    with_bridge(tmp_path, body)


# --- csp.ready with render_cell (Req 3.2, 6.2, 6.3) ------------------------------------------


def test_csp_ready_goes_to_every_client_with_its_own_render_cell(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, clock: Clock) -> None:
        dws, aws = FakeWs(), FakeWs()
        d = await bridge.on_connect(dws, uuid4(), "desktop")
        a = await bridge.on_connect(aws, uuid4(), "android")
        other = await bridge.on_connect(FakeWs(), uuid4(), "desktop")
        other.session_id = uuid4()  # a client of some other session gets nothing
        message = csp()

        assert await bridge.send_csp_ready(d.session_id, message) is True
        (df,), (af,) = dws.payloads("csp.ready"), aws.payloads("csp.ready")
        assert df["render_cell"] == "DEEP_AUDIT_DESKTOP"  # Req 6.3
        assert af["render_cell"] == "GLANCEABLE_MOBILE"
        assert df["message_id"] == af["message_id"] == str(message.message_id)
        assert df["csp"]["message_id"] == str(message.message_id)
        assert a.client_id != d.client_id

    with_bridge(tmp_path, body)


def test_render_cell_is_captured_before_any_frame_is_written(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, clock: Clock) -> None:
        dws, aws = FakeWs(), FakeWs()
        d = await bridge.on_connect(dws, uuid4(), "desktop")
        a = await bridge.on_connect(aws, uuid4(), "android")
        # While the desktop's csp.ready is written, the phone's mode changes (Req 6.2).
        dws.on_send = lambda: setattr(a, "cognitive_mode", M1)
        await bridge.send_csp_ready(d.session_id, csp())
        assert aws.payloads("csp.ready")[0]["render_cell"] == "GLANCEABLE_MOBILE"
        dws.on_send = None
        await bridge.send_csp_ready(d.session_id, csp())  # the next CSP uses the new mode
        assert aws.payloads("csp.ready")[1]["render_cell"] == "KINETIC_MOBILE"

    with_bridge(tmp_path, body)


def test_csp_ready_is_not_sent_while_csp_generation_is_disabled(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, clock: Clock) -> None:
        ws = FakeWs()
        conn = await bridge.on_connect(ws, uuid4(), "desktop")
        await bridge.on_text_frame(conn, wire("control", {"action": "capme_disable"}))
        assert await bridge.send_csp_ready(conn.session_id, csp()) is False
        assert ws.frames("csp.ready") == []
        await bridge.on_text_frame(conn, wire("control", {"action": "capme_enable"}))
        assert await bridge.send_csp_ready(conn.session_id, csp()) is True
        assert len(ws.frames("csp.ready")) == 1

    with_bridge(tmp_path, body)


def test_binary_frame_gets_an_invalid_envelope_notice_and_no_ack(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, clock: Clock) -> None:
        ws = FakeWs()
        conn = await bridge.on_connect(ws, uuid4(), "desktop")
        await bridge.on_binary_frame(conn)  # Req 3.12
        assert ws.payloads("notice")[-1]["code"] == "INVALID_ENVELOPE"
        assert ws.frames("ack") == []

    with_bridge(tmp_path, body)


def test_every_inbound_envelope_is_acked_including_a_duplicate(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, clock: Clock) -> None:
        ws = FakeWs()
        conn = await bridge.on_connect(ws, uuid4(), "desktop")
        text = report(M2, override=False)
        envelope_id = json.loads(text)["id"]
        await bridge.on_text_frame(conn, text)
        await bridge.on_text_frame(conn, text)  # replay: discarded, acked again (Req 3.4, 3.8)
        assert [p["id"] for p in ws.payloads("ack")] == [envelope_id, envelope_id]
        assert conn.cognitive_mode is M2

    with_bridge(tmp_path, body)



def test_connect_that_fails_part_way_leaves_no_connection_or_session_member(tmp_path: Path) -> None:
    class BrokenJournal(Journal):
        async def pending(self, client_id: UUID) -> list[Any]:
            raise RuntimeError("l3 unavailable")

    async def go() -> None:
        sessions = SessionManager(idle_s=IDLE_S, clock=Clock())
        journal = BrokenJournal(tmp_path / "l3.db")
        try:
            bridge = CapmeBridge(journal=journal, sessions=sessions)
            cid = uuid4()
            with pytest.raises(RuntimeError):
                await bridge.on_connect(FakeWs(), cid, "desktop")
            assert bridge.connection(cid) is None
            (session,) = [sessions.get(s) for s in sessions.session_ids()]
            assert session is not None and session.clients == set()
        finally:
            await journal.close()

    run(go())
