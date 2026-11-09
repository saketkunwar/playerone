"""CapmeBridge.on_text_frame: the receive algorithm (Req 3.4, 3.8 to 3.12)."""
from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any
from uuid import UUID, uuid4

import pytest

from capme.bridge.envelope import Envelope, parse_envelope, parse_payload
from capme.bridge.events import (
    EVENT_MODELS,
    Control,
    HitlAnswer,
    ModeState,
    Notice,
    TextInput,
)
from capme.bridge.server import CapmeBridge

from helpers import (
    ALL_TYPES,
    INBOUND_NON_ACK,
    OUTBOUND_TYPES,
    FakeWS,
    HandlerLog,
    ack_frame,
    frame,
    payload_for,
    raw_envelope,
    uid,
)


def register_all(bridge: CapmeBridge) -> dict[str, HandlerLog]:
    logs: dict[str, HandlerLog] = {}
    for event_type in INBOUND_NON_ACK:
        log = HandlerLog()
        bridge.register(EVENT_MODELS[event_type], log)
        logs[event_type] = log
    return logs


# --- ack of every valid non-ack envelope (Req 3.4) ----------------------------------------------------


@pytest.mark.parametrize("event_type", INBOUND_NON_ACK)
async def test_valid_inbound_envelope_is_acked(
    bridge: CapmeBridge, connect: Callable[..., Any], event_type: str
) -> None:
    conn, ws = await connect("desktop")
    text = frame(event_type)
    await bridge.on_text_frame(conn, text)
    assert ws.acked_ids() == [json.loads(text)["id"]]


@pytest.mark.parametrize("event_type", INBOUND_NON_ACK)
async def test_valid_inbound_envelope_produces_no_notice(
    bridge: CapmeBridge, connect: Callable[..., Any], event_type: str
) -> None:
    conn, ws = await connect("android")
    await bridge.on_text_frame(conn, frame(event_type))
    assert ws.notices() == []


async def test_ack_envelope_has_the_envelope_shape(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, ws = await connect("desktop")
    text = frame("text.input")
    await bridge.on_text_frame(conn, text)
    ack = parse_envelope(ws.sent[0])
    assert isinstance(ack, Envelope)
    assert ack.type == "ack"
    assert ack.v == 1
    assert ack.id.version == 4
    assert ack.id != UUID(json.loads(text)["id"])
    assert isinstance(ack.ts, int)


async def test_ack_payload_validates_as_ack(bridge: CapmeBridge, connect: Callable[..., Any]) -> None:
    conn, ws = await connect("desktop")
    await bridge.on_text_frame(conn, frame("text.input"))
    ack = parse_envelope(ws.sent[0])
    assert isinstance(ack, Envelope)
    assert isinstance(parse_payload(ack), EVENT_MODELS["ack"])


async def test_acks_are_not_journaled(bridge: CapmeBridge, connect: Callable[..., Any]) -> None:
    conn, _ = await connect("desktop")
    await bridge.on_text_frame(conn, frame("text.input"))
    assert await bridge.journal.pending(conn.client_id) == []


async def test_each_ack_has_its_own_id(bridge: CapmeBridge, connect: Callable[..., Any]) -> None:
    conn, ws = await connect("desktop")
    for _ in range(5):
        await bridge.on_text_frame(conn, frame("text.input"))
    ack_ids = [e["id"] for e in ws.acks()]
    assert len(set(ack_ids)) == 5


async def test_ack_goes_to_the_sending_client_only(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    a, ws_a = await connect("desktop")
    _, ws_b = await connect("android")
    await bridge.on_text_frame(a, frame("text.input"))
    assert len(ws_a.acks()) == 1
    assert ws_b.sent == []


async def test_ack_is_sent_for_known_type_with_unprocessable_payload_too(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, ws = await connect("desktop")
    text = frame("control", {"action": "dance"})
    await bridge.on_text_frame(conn, text)
    assert ws.acked_ids() == [json.loads(text)["id"]]


async def test_ack_precedes_handler_processing(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, ws = await connect("desktop")
    seen_at_dispatch: list[int] = []

    async def handler(c: Any, p: Any) -> None:
        seen_at_dispatch.append(len(ws.acks()))

    bridge.register(TextInput, handler)
    await bridge.on_text_frame(conn, frame("text.input"))
    assert seen_at_dispatch == [1]


# --- dispatch ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("event_type", INBOUND_NON_ACK)
async def test_valid_inbound_payload_reaches_its_handler(
    bridge: CapmeBridge, connect: Callable[..., Any], event_type: str
) -> None:
    logs = register_all(bridge)
    conn, _ = await connect("desktop")
    await bridge.on_text_frame(conn, frame(event_type))
    assert len(logs[event_type].calls) == 1
    got_conn, payload = logs[event_type].calls[0]
    assert got_conn is conn
    assert isinstance(payload, EVENT_MODELS[event_type])
    for other, log in logs.items():
        if other != event_type:
            assert log.calls == []


async def test_handler_receives_parsed_values(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    log = HandlerLog()
    bridge.register(HitlAnswer, log)
    conn, _ = await connect("desktop")
    proposal = uid()
    await bridge.on_text_frame(
        conn,
        frame(
            "hitl.answer",
            {"proposal_id": proposal, "decision": "DECLINE", "surface": "DESKTOP_DIFF",
             "confirmation_step": 2},
        ),
    )
    (payload,) = log.payloads
    assert str(payload.proposal_id) == proposal
    assert payload.decision == "DECLINE"
    assert payload.surface == "DESKTOP_DIFF"
    assert payload.confirmation_step == 2


async def test_handler_receives_the_connection_that_sent_the_frame(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    log = HandlerLog()
    bridge.register(TextInput, log)
    a, _ = await connect("desktop")
    b, _ = await connect("android")
    await bridge.on_text_frame(b, frame("text.input"))
    await bridge.on_text_frame(a, frame("text.input"))
    assert [c for c, _ in log.calls] == [b, a]


async def test_frame_without_a_registered_handler_is_acked_and_dropped(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, ws = await connect("desktop")
    await bridge.on_text_frame(conn, frame("text.input"))
    assert len(ws.acks()) == 1
    assert ws.notices() == []


async def test_register_replaces_an_earlier_handler(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    first, second = HandlerLog(), HandlerLog()
    bridge.register(Control, first)
    bridge.register(Control, second)
    conn, _ = await connect("desktop")
    await bridge.on_text_frame(conn, frame("control"))
    assert first.calls == []
    assert len(second.calls) == 1


async def test_handlers_are_registered_per_payload_model(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    text_log, mode_log = HandlerLog(), HandlerLog()
    bridge.register(TextInput, text_log)
    bridge.register(ModeState, mode_log)
    conn, _ = await connect("desktop")
    await bridge.on_text_frame(conn, frame("mode.state"))
    assert text_log.calls == []
    assert len(mode_log.calls) == 1


async def test_dispatch_calls_the_handler_for_the_payload_type(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    log = HandlerLog()
    bridge.register(Control, log)
    conn, _ = await connect("desktop")
    payload = Control(action="stop")
    await bridge.dispatch(conn, payload)
    assert log.calls == [(conn, payload)]


async def test_dispatch_without_handler_is_a_no_op(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, ws = await connect("desktop")
    await bridge.dispatch(conn, Control(action="stop"))
    assert ws.sent == []


async def test_handler_runs_once_per_frame(bridge: CapmeBridge, connect: Callable[..., Any]) -> None:
    log = HandlerLog()
    bridge.register(TextInput, log)
    conn, _ = await connect("desktop")
    for i in range(4):
        await bridge.on_text_frame(conn, frame("text.input", {"text": f"msg {i}"}))
    assert [p.text for p in log.payloads] == ["msg 0", "msg 1", "msg 2", "msg 3"]


async def test_processed_id_is_recorded_after_handling(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, _ = await connect("desktop")
    text = frame("text.input")
    await bridge.on_text_frame(conn, text)
    assert await bridge.journal.seen(UUID(json.loads(text)["id"]))


# --- deduplication (Req 3.8) ---------------------------------------------------------------------------------


@pytest.mark.parametrize("event_type", INBOUND_NON_ACK)
async def test_repeated_id_is_not_reprocessed(
    bridge: CapmeBridge, connect: Callable[..., Any], event_type: str
) -> None:
    logs = register_all(bridge)
    conn, _ = await connect("desktop")
    text = frame(event_type)
    await bridge.on_text_frame(conn, text)
    await bridge.on_text_frame(conn, text)
    assert len(logs[event_type].calls) == 1


@pytest.mark.parametrize("event_type", INBOUND_NON_ACK)
async def test_repeated_id_is_acked_again(
    bridge: CapmeBridge, connect: Callable[..., Any], event_type: str
) -> None:
    conn, ws = await connect("desktop")
    text = frame(event_type)
    await bridge.on_text_frame(conn, text)
    await bridge.on_text_frame(conn, text)
    assert ws.acked_ids() == [json.loads(text)["id"]] * 2


async def test_many_repeats_process_once_and_ack_every_time(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    log = HandlerLog()
    bridge.register(TextInput, log)
    conn, ws = await connect("desktop")
    text = frame("text.input")
    for _ in range(10):
        await bridge.on_text_frame(conn, text)
    assert len(log.calls) == 1
    assert len(ws.acks()) == 10


async def test_same_id_with_different_payload_is_still_a_duplicate(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    log = HandlerLog()
    bridge.register(TextInput, log)
    conn, ws = await connect("desktop")
    ident = uid()
    await bridge.on_text_frame(conn, frame("text.input", {"text": "first"}, id=ident))
    await bridge.on_text_frame(conn, frame("text.input", {"text": "second"}, id=ident))
    assert [p.text for p in log.payloads] == ["first"]
    assert len(ws.acks()) == 2


async def test_different_ids_are_all_processed(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    log = HandlerLog()
    bridge.register(TextInput, log)
    conn, _ = await connect("desktop")
    for _ in range(6):
        await bridge.on_text_frame(conn, frame("text.input"))
    assert len(log.calls) == 6


async def test_duplicate_is_discarded_after_reconnect(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    log = HandlerLog()
    bridge.register(TextInput, log)
    client_id = uuid4()
    first, ws1 = await connect("desktop", client_id)
    text = frame("text.input")
    await bridge.on_text_frame(first, text)
    second, ws2 = await connect("desktop", client_id)
    await bridge.on_text_frame(second, text)
    assert len(log.calls) == 1
    assert len(ws1.acks()) == 1
    assert len(ws2.acks()) == 1


async def test_duplicate_is_discarded_by_a_restarted_bridge(
    journal: Any, bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    text = frame("text.input")
    conn, _ = await connect("desktop")
    await bridge.on_text_frame(conn, text)

    restarted = CapmeBridge(journal=journal)
    log = HandlerLog()
    restarted.register(TextInput, log)
    ws = FakeWS()
    await restarted.on_connect(ws, conn.client_id, "desktop")
    await restarted.on_text_frame(restarted._connections[conn.client_id], text)
    assert log.calls == []
    assert len(ws.acks()) == 1


async def test_duplicate_invalid_payload_gives_one_notice(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, ws = await connect("desktop")
    text = frame("control", {"action": "dance"})
    await bridge.on_text_frame(conn, text)
    await bridge.on_text_frame(conn, text)
    assert ws.notice_codes() == ["INVALID_PAYLOAD"]
    assert len(ws.acks()) == 2


async def test_duplicate_version_mismatch_gives_one_notice(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, ws = await connect("desktop")
    text = frame("text.input", v=7)
    await bridge.on_text_frame(conn, text)
    await bridge.on_text_frame(conn, text)
    assert ws.notice_codes() == ["PROTOCOL_VERSION_MISMATCH"]
    assert len(ws.acks()) == 2


async def test_duplicate_unknown_type_is_acked_every_time(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, ws = await connect("desktop")
    text = frame("not.a.type", {"x": 1})
    await bridge.on_text_frame(conn, text)
    await bridge.on_text_frame(conn, text)
    assert len(ws.acks()) == 2
    assert ws.notices() == []


async def test_dedupe_applies_across_clients(bridge: CapmeBridge, connect: Callable[..., Any]) -> None:
    log = HandlerLog()
    bridge.register(TextInput, log)
    a, _ = await connect("desktop")
    b, ws_b = await connect("android")
    text = frame("text.input")
    await bridge.on_text_frame(a, text)
    await bridge.on_text_frame(b, text)
    assert len(log.calls) == 1
    assert len(ws_b.acks()) == 1


# --- version mismatch (Req 3.10) ----------------------------------------------------------------------------


@pytest.mark.parametrize("version", [0, 2, 3, 99, -1, 2**31])
async def test_version_mismatch_sends_notice(
    bridge: CapmeBridge, connect: Callable[..., Any], version: int
) -> None:
    conn, ws = await connect("desktop")
    await bridge.on_text_frame(conn, frame("text.input", v=version))
    assert ws.notice_codes() == ["PROTOCOL_VERSION_MISMATCH"]


@pytest.mark.parametrize("version", [0, 2, 99])
@pytest.mark.parametrize("event_type", INBOUND_NON_ACK)
async def test_version_mismatch_does_not_process_the_payload(
    bridge: CapmeBridge, connect: Callable[..., Any], event_type: str, version: int
) -> None:
    logs = register_all(bridge)
    conn, _ = await connect("desktop")
    await bridge.on_text_frame(conn, frame(event_type, v=version))
    assert all(log.calls == [] for log in logs.values())


@pytest.mark.parametrize("version", [0, 2, 99])
async def test_version_mismatch_is_still_acked(
    bridge: CapmeBridge, connect: Callable[..., Any], version: int
) -> None:
    conn, ws = await connect("desktop")
    text = frame("text.input", v=version)
    await bridge.on_text_frame(conn, text)
    assert ws.acked_ids() == [json.loads(text)["id"]]


async def test_version_mismatch_with_invalid_payload_reports_only_the_version(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, ws = await connect("desktop")
    await bridge.on_text_frame(conn, frame("control", {"action": "dance"}, v=2))
    assert ws.notice_codes() == ["PROTOCOL_VERSION_MISMATCH"]


async def test_version_mismatch_with_unknown_type_still_reports_the_version(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, ws = await connect("desktop")
    await bridge.on_text_frame(conn, frame("mystery", {"a": 1}, v=2))
    assert ws.notice_codes() == ["PROTOCOL_VERSION_MISMATCH"]


async def test_version_mismatch_notice_is_a_valid_journaled_envelope(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, ws = await connect("desktop")
    await bridge.on_text_frame(conn, frame("text.input", v=2))
    (notice,) = ws.notices()
    assert notice["v"] == 1
    assert notice["payload"]["code"] == "PROTOCOL_VERSION_MISMATCH"
    rows = await bridge.journal.pending(conn.client_id)
    assert [str(r.envelope_id) for r in rows] == [notice["id"]]


async def test_version_mismatch_id_is_marked_processed(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, _ = await connect("desktop")
    text = frame("text.input", v=2)
    await bridge.on_text_frame(conn, text)
    assert await bridge.journal.seen(UUID(json.loads(text)["id"]))


async def test_current_version_is_accepted(bridge: CapmeBridge, connect: Callable[..., Any]) -> None:
    log = HandlerLog()
    bridge.register(TextInput, log)
    conn, ws = await connect("desktop")
    await bridge.on_text_frame(conn, frame("text.input", v=1))
    assert len(log.calls) == 1
    assert ws.notices() == []


# --- invalid payload (Req 3.11) ---------------------------------------------------------------------------------


@pytest.mark.parametrize("event_type", INBOUND_NON_ACK)
async def test_empty_payload_for_known_type_sends_invalid_payload_notice(
    bridge: CapmeBridge, connect: Callable[..., Any], event_type: str
) -> None:
    conn, ws = await connect("desktop")
    await bridge.on_text_frame(conn, frame(event_type, {}))
    assert ws.notice_codes() == ["INVALID_PAYLOAD"]


@pytest.mark.parametrize("event_type", INBOUND_NON_ACK)
async def test_invalid_payload_is_acked_and_not_processed(
    bridge: CapmeBridge, connect: Callable[..., Any], event_type: str
) -> None:
    logs = register_all(bridge)
    conn, ws = await connect("desktop")
    text = frame(event_type, {})
    await bridge.on_text_frame(conn, text)
    assert ws.acked_ids() == [json.loads(text)["id"]]
    assert all(log.calls == [] for log in logs.values())


@pytest.mark.parametrize(
    ("event_type", "payload"),
    [
        ("text.input", {"text": ""}),
        ("text.input", {"text": "x" * 8001}),
        ("text.input", {"text": 5}),
        ("text.input", {"text": "ok", "extra": 1}),
        ("hitl.answer", {"proposal_id": "nope", "decision": "APPROVE", "surface": "TAP",
                         "confirmation_step": 1}),
        ("hitl.answer", {"proposal_id": "x", "decision": "MAYBE", "surface": "TAP",
                         "confirmation_step": 1}),
        ("control", {"action": "reboot"}),
        ("control", {}),
        ("control", {"action": None}),
        ("mode.state", {"cognitive_mode": "MODE_9", "device_class": "DESKTOP_LANDSCAPE",
                        "manual_override": False, "affect": None}),
        ("mode.state", {"cognitive_mode": "MODE_1_KINETIC", "device_class": "DESKTOP_LANDSCAPE",
                        "manual_override": "yes", "affect": None}),
        ("feedback.event", {"message_id": "x"}),
        ("pkm.snapshot", {"pkm": {}, "always_rules": "none"}),
    ],
)
async def test_specific_invalid_payloads_are_rejected(
    bridge: CapmeBridge, connect: Callable[..., Any], event_type: str, payload: dict[str, Any]
) -> None:
    log = HandlerLog()
    bridge.register(EVENT_MODELS[event_type], log)
    conn, ws = await connect("android")
    await bridge.on_text_frame(conn, frame(event_type, payload))
    assert ws.notice_codes() == ["INVALID_PAYLOAD"]
    assert log.calls == []
    assert len(ws.acks()) == 1


async def test_invalid_payload_notice_is_journaled(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, ws = await connect("desktop")
    await bridge.on_text_frame(conn, frame("control", {}))
    (notice,) = ws.notices()
    rows = await bridge.journal.pending(conn.client_id)
    assert [str(r.envelope_id) for r in rows] == [notice["id"]]


async def test_invalid_payload_id_is_marked_processed(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, _ = await connect("desktop")
    text = frame("control", {})
    await bridge.on_text_frame(conn, text)
    assert await bridge.journal.seen(UUID(json.loads(text)["id"]))


async def test_notice_payload_validates_as_notice(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, ws = await connect("desktop")
    await bridge.on_text_frame(conn, frame("control", {}))
    env = parse_envelope(ws.sent[-1])
    assert isinstance(env, Envelope)
    parsed = parse_payload(env)
    assert isinstance(parsed, Notice)
    assert parsed.code == "INVALID_PAYLOAD"


async def test_valid_frame_after_invalid_one_is_still_processed(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    log = HandlerLog()
    bridge.register(Control, log)
    conn, _ = await connect("desktop")
    await bridge.on_text_frame(conn, frame("control", {"action": "dance"}))
    await bridge.on_text_frame(conn, frame("control", {"action": "stop"}))
    assert [p.action for p in log.payloads] == ["stop"]


# --- unknown types (Req 3.9) ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("type_name", ["mystery", "text_input", "TEXT.INPUT", "a.b.c", "x", "csp.readyy", "ack2"])
async def test_unknown_type_is_acked_and_ignored(
    bridge: CapmeBridge, connect: Callable[..., Any], type_name: str
) -> None:
    logs = register_all(bridge)
    conn, ws = await connect("desktop")
    text = frame(type_name, {"anything": [1, 2, 3]})
    await bridge.on_text_frame(conn, text)
    assert ws.acked_ids() == [json.loads(text)["id"]]
    assert ws.notices() == []
    assert all(log.calls == [] for log in logs.values())


async def test_unknown_type_with_empty_payload_is_ignored(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, ws = await connect("desktop")
    await bridge.on_text_frame(conn, frame("mystery", {}))
    assert len(ws.acks()) == 1
    assert ws.notices() == []


async def test_unknown_type_id_is_marked_processed(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, _ = await connect("desktop")
    text = frame("mystery", {})
    await bridge.on_text_frame(conn, text)
    assert await bridge.journal.seen(UUID(json.loads(text)["id"]))


@pytest.mark.parametrize("event_type", OUTBOUND_TYPES)
async def test_backend_to_client_types_are_ignored_when_received(
    bridge: CapmeBridge, connect: Callable[..., Any], event_type: str
) -> None:
    logs = register_all(bridge)
    conn, ws = await connect("desktop")
    text = frame(event_type)
    await bridge.on_text_frame(conn, text)
    assert ws.acked_ids() == [json.loads(text)["id"]]
    assert ws.notices() == []
    assert all(log.calls == [] for log in logs.values())


@pytest.mark.parametrize("event_type", OUTBOUND_TYPES)
async def test_backend_to_client_types_with_invalid_payload_give_no_notice(
    bridge: CapmeBridge, connect: Callable[..., Any], event_type: str
) -> None:
    conn, ws = await connect("desktop")
    await bridge.on_text_frame(conn, frame(event_type, {}))
    assert ws.notices() == []


# --- invalid envelopes (Req 3.12) ------------------------------------------------------------------------------------


def _bad_frames() -> list[str]:
    good = raw_envelope("text.input")

    def without(key: str) -> str:
        return json.dumps({k: v for k, v in good.items() if k != key})

    def with_(**changes: Any) -> str:
        return json.dumps({**good, **changes})

    return [
        "",
        "not json",
        "{",
        "null",
        "[]",
        "[1,2]",
        '"text"',
        "42",
        "true",
        "{}",
        without("v"),
        without("id"),
        without("type"),
        without("ts"),
        without("payload"),
        with_(v="1"),
        with_(v=1.0),
        with_(v=None),
        with_(id="not-a-uuid"),
        with_(id=123),
        with_(id="6ba7b810-9dad-11d1-80b4-00c04fd430c8"),  # version 1 uuid
        with_(type=""),
        with_(type=5),
        with_(type="x" * 65),
        with_(ts="123"),
        with_(ts=1.5),
        with_(ts=None),
        with_(payload=[]),
        with_(payload="x"),
        with_(payload=None),
        with_(extra=1),
        '{"v":1,"id":"%s","type":"x","ts":1,"payload":{"n":NaN}}' % uid(),
    ]


BAD_FRAMES = _bad_frames()


@pytest.mark.parametrize("text", BAD_FRAMES, ids=range(len(BAD_FRAMES)))
async def test_invalid_envelope_sends_notice_and_no_ack(
    bridge: CapmeBridge, connect: Callable[..., Any], text: str
) -> None:
    conn, ws = await connect("desktop")
    await bridge.on_text_frame(conn, text)
    assert ws.notice_codes() == ["INVALID_ENVELOPE"]
    assert ws.acks() == []


@pytest.mark.parametrize("text", BAD_FRAMES, ids=range(len(BAD_FRAMES)))
async def test_invalid_envelope_is_not_processed_or_recorded(
    bridge: CapmeBridge, connect: Callable[..., Any], text: str
) -> None:
    logs = register_all(bridge)
    conn, _ = await connect("desktop")
    await bridge.on_text_frame(conn, text)
    assert all(log.calls == [] for log in logs.values())
    rows = await bridge.journal._db()
    assert await rows.fetchall("SELECT * FROM processed_envelopes") == []


async def test_invalid_envelope_notice_text_is_empty_and_valid(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, ws = await connect("desktop")
    await bridge.on_text_frame(conn, "garbage")
    (notice,) = ws.notices()
    assert notice["payload"] == {"code": "INVALID_ENVELOPE", "text": ""}


async def test_invalid_envelope_notice_is_journaled(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, ws = await connect("desktop")
    await bridge.on_text_frame(conn, "garbage")
    rows = await bridge.journal.pending(conn.client_id)
    assert [str(r.envelope_id) for r in rows] == [ws.notices()[0]["id"]]


async def test_repeated_invalid_envelopes_each_get_a_notice(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, ws = await connect("desktop")
    for _ in range(3):
        await bridge.on_text_frame(conn, "garbage")
    assert ws.notice_codes() == ["INVALID_ENVELOPE"] * 3


async def test_invalid_envelope_with_valid_looking_id_is_not_acked(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, ws = await connect("desktop")
    await bridge.on_text_frame(conn, frame("text.input", v="one"))
    assert ws.acks() == []
    assert ws.notice_codes() == ["INVALID_ENVELOPE"]


async def test_invalid_envelope_error_does_not_break_following_frames(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    log = HandlerLog()
    bridge.register(TextInput, log)
    conn, _ = await connect("desktop")
    await bridge.on_text_frame(conn, "garbage")
    await bridge.on_text_frame(conn, frame("text.input"))
    assert len(log.calls) == 1


# --- incoming ack frames (Req 3.5) -------------------------------------------------------------------------------------


async def test_incoming_ack_removes_the_journal_row(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, _ = await connect("desktop")
    env_id = await bridge.send(conn, "notice", Notice(code="SET_MODE", text="x"))
    await bridge.on_text_frame(conn, ack_frame(str(env_id)))
    assert await bridge.journal.pending(conn.client_id) == []


async def test_incoming_ack_removes_only_the_matching_row(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, _ = await connect("desktop")
    ids = [await bridge.send(conn, "notice", Notice(code="SET_MODE", text=str(i))) for i in range(3)]
    await bridge.on_text_frame(conn, ack_frame(str(ids[1])))
    rows = await bridge.journal.pending(conn.client_id)
    assert [r.envelope_id for r in rows] == [ids[0], ids[2]]


async def test_incoming_ack_is_never_acked_back(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, ws = await connect("desktop")
    env_id = await bridge.send(conn, "notice", Notice(code="SET_MODE", text="x"))
    await bridge.on_text_frame(conn, ack_frame(str(env_id)))
    assert ws.acks() == []
    assert len(ws.notices()) == 1  # only the notice we sent ourselves


async def test_incoming_ack_does_not_reach_handlers(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    logs = register_all(bridge)
    conn, _ = await connect("desktop")
    await bridge.on_text_frame(conn, ack_frame(uid()))
    assert all(log.calls == [] for log in logs.values())


async def test_ack_for_unknown_id_is_harmless(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, ws = await connect("desktop")
    await bridge.on_text_frame(conn, ack_frame(uid()))
    assert ws.sent == []


async def test_repeated_ack_is_harmless(bridge: CapmeBridge, connect: Callable[..., Any]) -> None:
    conn, ws = await connect("desktop")
    env_id = await bridge.send(conn, "notice", Notice(code="SET_MODE", text="x"))
    text = ack_frame(str(env_id))
    await bridge.on_text_frame(conn, text)
    await bridge.on_text_frame(conn, text)
    assert await bridge.journal.pending(conn.client_id) == []
    assert ws.notice_codes() == ["SET_MODE"]


async def test_ack_from_another_client_does_not_remove_the_row(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    owner, _ = await connect("desktop")
    other, _ = await connect("android")
    env_id = await bridge.send(owner, "notice", Notice(code="SET_MODE", text="x"))
    await bridge.on_text_frame(other, ack_frame(str(env_id)))
    assert [r.envelope_id for r in await bridge.journal.pending(owner.client_id)] == [env_id]


async def test_ack_ids_are_not_recorded_as_processed(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, _ = await connect("desktop")
    text = ack_frame(uid())
    await bridge.on_text_frame(conn, text)
    assert not await bridge.journal.seen(UUID(json.loads(text)["id"]))


async def test_ack_with_invalid_payload_sends_invalid_payload_notice(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, ws = await connect("desktop")
    await bridge.on_text_frame(conn, frame("ack", {"id": "not-a-uuid"}))
    assert ws.notice_codes() == ["INVALID_PAYLOAD"]
    assert ws.acks() == []


async def test_ack_with_empty_payload_sends_invalid_payload_notice(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, ws = await connect("desktop")
    await bridge.on_text_frame(conn, frame("ack", {}))
    assert ws.notice_codes() == ["INVALID_PAYLOAD"]


async def test_on_ack_removes_the_row_directly(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, _ = await connect("desktop")
    env_id = await bridge.send(conn, "notice", Notice(code="SET_MODE", text="x"))
    await bridge.on_ack(conn, env_id)
    assert await bridge.journal.pending(conn.client_id) == []


async def test_on_ack_for_unknown_id_is_harmless(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, _ = await connect("desktop")
    await bridge.on_ack(conn, uuid4())


# --- dead sockets while receiving ----------------------------------------------------------------------------------------------


async def test_receiving_on_a_dead_socket_does_not_raise_and_still_dispatches(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    log = HandlerLog()
    bridge.register(TextInput, log)
    conn, ws = await connect("desktop", None, FakeWS(fail=True))
    await bridge.on_text_frame(conn, frame("text.input"))
    assert len(log.calls) == 1
    assert ws.attempts == 1  # the ack write was attempted


async def test_notices_on_a_dead_socket_are_journaled_for_replay(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, _ = await connect("desktop", None, FakeWS(fail=True))
    await bridge.on_text_frame(conn, "garbage")
    rows = await bridge.journal.pending(conn.client_id)
    assert len(rows) == 1
    assert json.loads(rows[0].envelope_json)["payload"]["code"] == "INVALID_ENVELOPE"


# --- every catalogue type, sanity --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("event_type", ALL_TYPES)
async def test_every_type_with_valid_payload_never_raises(
    bridge: CapmeBridge, connect: Callable[..., Any], event_type: str
) -> None:
    register_all(bridge)
    conn, _ = await connect("desktop")
    await bridge.on_text_frame(conn, frame(event_type, payload_for(event_type)))
