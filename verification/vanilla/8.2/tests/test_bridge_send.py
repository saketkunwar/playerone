"""CapmeBridge.send / broadcast: journal first, then write (Req 3.1, 3.5)."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Callable
from typing import Any
from uuid import UUID, uuid4

import pytest
from pydantic import BaseModel

from capme.bridge.envelope import PROTOCOL_VERSION, Envelope, parse_envelope, parse_payload
from capme.bridge.events import (
    EVENT_MODELS,
    CspReady,
    EarconCue,
    LedgerUpdate,
    Notice,
    PkmChangeEvent,
    TextInput,
)
from capme.bridge.server import CapmeBridge

from helpers import FakeWS, OUTBOUND_TYPES, payload_for


def _model(event_type: str) -> BaseModel:
    return EVENT_MODELS[event_type].model_validate(payload_for(event_type))


# --- written frame -----------------------------------------------------------------------------


@pytest.mark.parametrize("event_type", OUTBOUND_TYPES)
async def test_send_writes_one_valid_envelope_per_event(
    bridge: CapmeBridge, connect: Callable[..., Any], event_type: str
) -> None:
    conn, ws = await connect("desktop")
    env_id = await bridge.send(conn, event_type, _model(event_type))
    assert len(ws.sent) == 1
    env = parse_envelope(ws.sent[0])
    assert isinstance(env, Envelope)
    assert env.id == env_id
    assert env.type == event_type
    assert env.v == PROTOCOL_VERSION


@pytest.mark.parametrize("event_type", OUTBOUND_TYPES)
async def test_sent_payload_is_valid_for_its_type(
    bridge: CapmeBridge, connect: Callable[..., Any], event_type: str
) -> None:
    conn, ws = await connect("android")
    await bridge.send(conn, event_type, _model(event_type))
    env = parse_envelope(ws.sent[0])
    assert isinstance(env, Envelope)
    assert isinstance(parse_payload(env), EVENT_MODELS[event_type])


async def test_send_returns_a_version_4_uuid(bridge: CapmeBridge, connect: Callable[..., Any]) -> None:
    conn, _ = await connect("desktop")
    env_id = await bridge.send(conn, "notice", Notice(code="SET_MODE", text="MODE_1_KINETIC"))
    assert isinstance(env_id, UUID)
    assert env_id.version == 4


async def test_each_send_gets_a_distinct_id(bridge: CapmeBridge, connect: Callable[..., Any]) -> None:
    conn, _ = await connect("desktop")
    ids = [await bridge.send(conn, "notice", Notice(code="CLARIFICATION", text="")) for _ in range(10)]
    assert len(set(ids)) == 10


async def test_sent_timestamp_is_current_epoch_ms(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, ws = await connect("desktop")
    before = int(time.time() * 1000)
    await bridge.send(conn, "notice", Notice(code="CLARIFICATION", text=""))
    after = int(time.time() * 1000)
    ts = json.loads(ws.sent[0])["ts"]
    assert before - 5 <= ts <= after + 5


async def test_notice_payload_content(bridge: CapmeBridge, connect: Callable[..., Any]) -> None:
    conn, ws = await connect("desktop")
    await bridge.send(conn, "notice", Notice(code="LLM_UNAVAILABLE", text="try later"))
    assert json.loads(ws.sent[0])["payload"] == {"code": "LLM_UNAVAILABLE", "text": "try later"}


async def test_payload_uuids_are_serialised_as_strings(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, ws = await connect("desktop")
    message_id = uuid4()
    await bridge.send(conn, "earcon.cue", EarconCue(message_id=message_id, cue="PROMPT_HITL"))
    assert json.loads(ws.sent[0])["payload"] == {"message_id": str(message_id), "cue": "PROMPT_HITL"}


async def test_hitl_request_risk_tier_travels_by_name(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, ws = await connect("android")
    await bridge.send(conn, "hitl.request", _model("hitl.request"))
    payload = json.loads(ws.sent[0])["payload"]
    assert payload["risk_tier"] == "HIGH_CRITICAL"
    assert payload["allowed_surfaces"] == ["TAP", "VOICE"]


async def test_csp_ready_carries_the_csp(bridge: CapmeBridge, connect: Callable[..., Any]) -> None:
    conn, ws = await connect("desktop")
    model = _model("csp.ready")
    assert isinstance(model, CspReady)
    await bridge.send(conn, "csp.ready", model)
    payload = json.loads(ws.sent[0])["payload"]
    assert payload["render_cell"] == "GLANCEABLE_MOBILE"
    assert payload["csp"]["spoken_projection"]["bluf_headline"] == "All good."
    assert payload["csp"]["message_id"] == payload["message_id"]


async def test_ledger_update_and_pkm_change_pass_objects_through(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, ws = await connect("desktop")
    await bridge.send(conn, "ledger.update", LedgerUpdate(entry={"a": [1, 2], "b": None}))
    await bridge.send(conn, "pkm.change", PkmChangeEvent(change={"k": {"n": 1}}))
    first, second = ws.envelopes()
    assert first["payload"] == {"entry": {"a": [1, 2], "b": None}}
    assert second["payload"] == {"change": {"k": {"n": 1}}}


async def test_frame_is_compact_single_line_json(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, ws = await connect("desktop")
    await bridge.send(conn, "notice", Notice(code="SET_MODE", text="a b"))
    assert "\n" not in ws.sent[0]
    assert ", " not in ws.sent[0]


async def test_non_ascii_text_survives_the_wire(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, ws = await connect("desktop")
    await bridge.send(conn, "notice", Notice(code="PLAIN_RESPONSE", text="héllo ✓ 世界"))
    assert json.loads(ws.sent[0])["payload"]["text"] == "héllo ✓ 世界"


# --- journaling -----------------------------------------------------------------------------------


async def test_send_journals_the_envelope(bridge: CapmeBridge, connect: Callable[..., Any]) -> None:
    conn, ws = await connect("desktop")
    env_id = await bridge.send(conn, "notice", Notice(code="SET_MODE", text="x"))
    rows = await bridge.journal.pending(conn.client_id)
    assert [r.envelope_id for r in rows] == [env_id]
    assert rows[0].envelope_json == ws.sent[0]


async def test_journal_row_is_removed_only_by_ack(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, _ = await connect("desktop")
    env_id = await bridge.send(conn, "notice", Notice(code="SET_MODE", text="x"))
    assert len(await bridge.journal.pending(conn.client_id)) == 1
    await bridge.on_ack(conn, env_id)
    assert await bridge.journal.pending(conn.client_id) == []


async def test_envelope_is_journaled_before_it_is_written(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    class InspectingWS(FakeWS):
        journal_rows_at_write: list[int] = []

        async def send_text(self, data: str) -> None:
            rows = await bridge.journal.pending(conn.client_id)
            self.journal_rows_at_write.append(len(rows))
            await super().send_text(data)

    ws = InspectingWS()
    ws.journal_rows_at_write = []
    conn, _ = await connect("desktop", None, ws)
    await bridge.send(conn, "notice", Notice(code="SET_MODE", text="x"))
    assert ws.journal_rows_at_write == [1]


async def test_journal_sequence_follows_send_order(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, ws = await connect("desktop")
    ids = [await bridge.send(conn, "notice", Notice(code="SET_MODE", text=str(i))) for i in range(5)]
    rows = await bridge.journal.pending(conn.client_id)
    assert [r.envelope_id for r in rows] == ids
    assert [r.envelope_json for r in rows] == ws.sent


async def test_journal_is_per_client(bridge: CapmeBridge, connect: Callable[..., Any]) -> None:
    a, _ = await connect("desktop")
    b, _ = await connect("android")
    a_id = await bridge.send(a, "notice", Notice(code="SET_MODE", text="a"))
    b_id = await bridge.send(b, "notice", Notice(code="SET_MODE", text="b"))
    assert [r.envelope_id for r in await bridge.journal.pending(a.client_id)] == [a_id]
    assert [r.envelope_id for r in await bridge.journal.pending(b.client_id)] == [b_id]


async def test_ack_envelopes_are_never_sent_through_send(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, ws = await connect("desktop")
    with pytest.raises(ValueError):
        await bridge.send(conn, "ack", TextInput(text="x"))
    assert ws.sent == []
    assert await bridge.journal.pending(conn.client_id) == []


async def test_send_does_not_validate_that_type_matches_payload_model(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    # the bridge is a transport: it serialises what it is given
    conn, ws = await connect("desktop")
    await bridge.send(conn, "custom.event", TextInput(text="x"))
    assert json.loads(ws.sent[0])["type"] == "custom.event"


async def test_sends_are_written_in_call_order(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, ws = await connect("desktop")
    for i in range(8):
        await bridge.send(conn, "notice", Notice(code="SET_MODE", text=str(i)))
    assert [e["payload"]["text"] for e in ws.envelopes()] == [str(i) for i in range(8)]


async def test_concurrent_sends_keep_journal_and_socket_order_identical(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, ws = await connect("desktop")
    await asyncio.gather(
        *(bridge.send(conn, "notice", Notice(code="SET_MODE", text=str(i))) for i in range(20))
    )
    rows = await bridge.journal.pending(conn.client_id)
    assert [r.envelope_json for r in rows] == ws.sent
    assert len(ws.sent) == 20


# --- dead sockets ------------------------------------------------------------------------------------


async def test_send_to_dead_socket_does_not_raise(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, ws = await connect("desktop", None, FakeWS(fail=True))
    env_id = await bridge.send(conn, "notice", Notice(code="SET_MODE", text="x"))
    assert isinstance(env_id, UUID)
    assert ws.attempts == 1


async def test_send_to_dead_socket_keeps_the_journal_row(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, _ = await connect("desktop", None, FakeWS(fail=True))
    env_id = await bridge.send(conn, "notice", Notice(code="SET_MODE", text="x"))
    assert [r.envelope_id for r in await bridge.journal.pending(conn.client_id)] == [env_id]


async def test_dead_socket_failure_is_logged_as_warning(
    bridge: CapmeBridge, connect: Callable[..., Any], caplog: pytest.LogCaptureFixture
) -> None:
    conn, _ = await connect("desktop", None, FakeWS(fail=True))
    with caplog.at_level(logging.WARNING, logger="capme.bridge.server"):
        await bridge.send(conn, "notice", Notice(code="SET_MODE", text="x"))
    assert any(r.levelno == logging.WARNING for r in caplog.records)


@pytest.mark.parametrize("exc", [ConnectionError("x"), RuntimeError("closed"), OSError("pipe"),
                                 ValueError("bad")])
async def test_any_socket_exception_is_swallowed(
    bridge: CapmeBridge, connect: Callable[..., Any], exc: Exception
) -> None:
    class Boom:
        async def send_text(self, data: str) -> None:
            raise exc

    conn, _ = await connect("desktop", None, Boom())  # type: ignore[arg-type]
    await bridge.send(conn, "notice", Notice(code="SET_MODE", text="x"))
    assert len(await bridge.journal.pending(conn.client_id)) == 1


async def test_dead_socket_keeps_every_envelope_in_order(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, _ = await connect("desktop", None, FakeWS(fail=True))
    ids = [await bridge.send(conn, "notice", Notice(code="SET_MODE", text=str(i))) for i in range(4)]
    assert [r.envelope_id for r in await bridge.journal.pending(conn.client_id)] == ids


async def test_socket_that_recovers_receives_later_sends(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    ws = FakeWS(fail=True)
    conn, _ = await connect("desktop", None, ws)
    await bridge.send(conn, "notice", Notice(code="SET_MODE", text="lost"))
    ws.fail = False
    await bridge.send(conn, "notice", Notice(code="SET_MODE", text="kept"))
    assert [e["payload"]["text"] for e in ws.envelopes()] == ["kept"]
    assert len(await bridge.journal.pending(conn.client_id)) == 2


# --- broadcast -------------------------------------------------------------------------------------------


async def test_broadcast_reaches_the_connection_in_the_session(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, ws = await connect("desktop")
    await bridge.broadcast(conn.session_id, "notice", Notice(code="SET_MODE", text="x"))
    assert len(ws.sent) == 1
    assert len(await bridge.journal.pending(conn.client_id)) == 1


async def test_broadcast_skips_other_sessions(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    a, ws_a = await connect("desktop")
    _, ws_b = await connect("android")
    await bridge.broadcast(a.session_id, "notice", Notice(code="SET_MODE", text="x"))
    assert len(ws_a.sent) == 1
    assert ws_b.sent == []


async def test_broadcast_to_unknown_session_sends_nothing(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, ws = await connect("desktop")
    await bridge.broadcast(uuid4(), "notice", Notice(code="SET_MODE", text="x"))
    assert ws.sent == []
    assert await bridge.journal.pending(conn.client_id) == []


async def test_broadcast_reaches_every_connection_sharing_a_session(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    desktop, ws_d = await connect("desktop")
    phone, ws_p = await connect("android")
    phone.session_id = desktop.session_id
    await bridge.broadcast(desktop.session_id, "notice", Notice(code="SET_MODE", text="x"))
    assert len(ws_d.sent) == 1
    assert len(ws_p.sent) == 1


async def test_broadcast_envelopes_are_distinct_per_client(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    desktop, ws_d = await connect("desktop")
    phone, ws_p = await connect("android")
    phone.session_id = desktop.session_id
    await bridge.broadcast(desktop.session_id, "notice", Notice(code="SET_MODE", text="x"))
    assert ws_d.envelopes()[0]["id"] != ws_p.envelopes()[0]["id"]


async def test_broadcast_with_a_dead_member_still_reaches_the_others(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    dead, _ = await connect("desktop", None, FakeWS(fail=True))
    live, ws_live = await connect("android")
    live.session_id = dead.session_id
    await bridge.broadcast(dead.session_id, "notice", Notice(code="SET_MODE", text="x"))
    assert len(ws_live.sent) == 1
    assert len(await bridge.journal.pending(dead.client_id)) == 1


async def test_broadcast_rejects_ack(bridge: CapmeBridge, connect: Callable[..., Any]) -> None:
    conn, _ = await connect("desktop")
    with pytest.raises(ValueError):
        await bridge.broadcast(conn.session_id, "ack", TextInput(text="x"))


async def test_broadcast_after_reconnect_goes_to_the_new_socket(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    client_id = uuid4()
    _, old_ws = await connect("desktop", client_id)
    new_conn, new_ws = await connect("desktop", client_id)
    await bridge.broadcast(new_conn.session_id, "notice", Notice(code="SET_MODE", text="x"))
    assert old_ws.sent == []
    assert len(new_ws.sent) == 1


async def test_send_uses_the_protocol_version_constant(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, ws = await connect("desktop")
    await bridge.send(conn, "notice", Notice(code="SET_MODE", text="x"))
    assert ws.envelopes()[0]["v"] == 1
