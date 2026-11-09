"""Reconnect replay, ordering, retention and end-to-end scenarios (Req 3.5, 3.6, 3.8)."""
from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest

from capme.bridge.envelope import Envelope, parse_envelope
from capme.bridge.events import Notice, TextInput
from capme.bridge.journal import Journal
from capme.bridge.server import CapmeBridge

from helpers import Clock, FakeWS, HandlerLog, ack_frame, frame

DAY_MS = 24 * 60 * 60 * 1000


def note(text: str) -> Notice:
    return Notice(code="SET_MODE", text=text)


# --- replay on reconnect (Req 3.6) -----------------------------------------------------------------


async def test_unacknowledged_envelopes_are_replayed_on_reconnect(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    client_id = uuid4()
    conn, first_ws = await connect("desktop", client_id)
    ids = [await bridge.send(conn, "notice", note(str(i))) for i in range(3)]
    _, second_ws = await connect("desktop", client_id)
    assert [e["id"] for e in second_ws.envelopes()] == [str(i) for i in ids]


async def test_replayed_frames_are_byte_identical_to_the_originals(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    client_id = uuid4()
    conn, first_ws = await connect("android", client_id)
    for i in range(4):
        await bridge.send(conn, "notice", note(f"héllo {i} ✓"))
    _, second_ws = await connect("android", client_id)
    assert second_ws.sent == first_ws.sent


async def test_replay_preserves_original_send_order(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    client_id = uuid4()
    conn, _ = await connect("desktop", client_id)
    for i in range(30):
        await bridge.send(conn, "notice", note(str(i)))
    _, ws = await connect("desktop", client_id)
    assert [e["payload"]["text"] for e in ws.envelopes()] == [str(i) for i in range(30)]


async def test_acknowledged_envelopes_are_not_replayed(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    client_id = uuid4()
    conn, _ = await connect("desktop", client_id)
    ids = [await bridge.send(conn, "notice", note(str(i))) for i in range(4)]
    await bridge.on_text_frame(conn, ack_frame(str(ids[0])))
    await bridge.on_text_frame(conn, ack_frame(str(ids[2])))
    _, ws = await connect("desktop", client_id)
    assert [e["id"] for e in ws.envelopes()] == [str(ids[1]), str(ids[3])]


async def test_fully_acknowledged_journal_replays_nothing(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    client_id = uuid4()
    conn, _ = await connect("desktop", client_id)
    for i in range(3):
        env_id = await bridge.send(conn, "notice", note(str(i)))
        await bridge.on_ack(conn, env_id)
    _, ws = await connect("desktop", client_id)
    assert ws.sent == []


async def test_replay_is_repeated_until_the_envelopes_are_acknowledged(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    client_id = uuid4()
    conn, _ = await connect("desktop", client_id)
    env_id = await bridge.send(conn, "notice", note("keep"))
    for _ in range(3):
        _, ws = await connect("desktop", client_id)
        assert [e["id"] for e in ws.envelopes()] == [str(env_id)]


async def test_replay_stops_after_ack_on_the_new_connection(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    client_id = uuid4()
    conn, _ = await connect("desktop", client_id)
    env_id = await bridge.send(conn, "notice", note("once"))
    conn2, ws2 = await connect("desktop", client_id)
    assert len(ws2.sent) == 1
    await bridge.on_text_frame(conn2, ack_frame(str(env_id)))
    _, ws3 = await connect("desktop", client_id)
    assert ws3.sent == []


async def test_replay_is_only_for_the_reconnecting_client(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    a_id, b_id = uuid4(), uuid4()
    a, _ = await connect("desktop", a_id)
    b, _ = await connect("android", b_id)
    a_env = await bridge.send(a, "notice", note("for a"))
    await bridge.send(b, "notice", note("for b"))
    _, a_ws = await connect("desktop", a_id)
    assert [e["id"] for e in a_ws.envelopes()] == [str(a_env)]


async def test_reconnect_of_one_client_sends_nothing_to_the_other(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    a_id = uuid4()
    a, _ = await connect("desktop", a_id)
    _, b_ws = await connect("android")
    await bridge.send(a, "notice", note("x"))
    await connect("desktop", a_id)
    assert b_ws.sent == []


async def test_new_client_gets_no_replay(connect: Callable[..., Any]) -> None:
    _, ws = await connect("desktop")
    assert ws.sent == []


async def test_replay_does_not_emit_acks_or_notices(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    client_id = uuid4()
    conn, _ = await connect("desktop", client_id)
    await bridge.send(conn, "notice", note("x"))
    _, ws = await connect("desktop", client_id)
    assert ws.acks() == []
    assert len(ws.notices()) == 1


async def test_replay_does_not_add_journal_rows(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    client_id = uuid4()
    conn, _ = await connect("desktop", client_id)
    for i in range(3):
        await bridge.send(conn, "notice", note(str(i)))
    await connect("desktop", client_id)
    assert len(await bridge.journal.pending(client_id)) == 3


async def test_replayed_envelopes_keep_their_original_ids_and_timestamps(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    client_id = uuid4()
    conn, first_ws = await connect("desktop", client_id)
    await bridge.send(conn, "notice", note("x"))
    _, second_ws = await connect("desktop", client_id)
    original, replayed = first_ws.envelopes()[0], second_ws.envelopes()[0]
    assert (original["id"], original["ts"]) == (replayed["id"], replayed["ts"])


async def test_replayed_frames_are_valid_envelopes(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    client_id = uuid4()
    conn, _ = await connect("desktop", client_id)
    for i in range(3):
        await bridge.send(conn, "notice", note(str(i)))
    _, ws = await connect("desktop", client_id)
    assert all(isinstance(parse_envelope(s), Envelope) for s in ws.sent)


# --- replay before new envelopes -----------------------------------------------------------------------


async def test_new_send_after_reconnect_follows_the_replay(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    client_id = uuid4()
    conn, _ = await connect("desktop", client_id)
    old = [await bridge.send(conn, "notice", note(f"old{i}")) for i in range(3)]
    conn2, ws2 = await connect("desktop", client_id)
    new = await bridge.send(conn2, "notice", note("new"))
    assert [e["id"] for e in ws2.envelopes()] == [str(i) for i in old] + [str(new)]


async def test_new_send_sequence_continues_after_replayed_rows(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    client_id = uuid4()
    conn, _ = await connect("desktop", client_id)
    for i in range(3):
        await bridge.send(conn, "notice", note(str(i)))
    conn2, _ = await connect("desktop", client_id)
    await bridge.send(conn2, "notice", note("new"))
    assert [r.seq for r in await bridge.journal.pending(client_id)] == [1, 2, 3, 4]


async def test_send_waits_for_replay_to_finish(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    client_id = uuid4()
    conn, _ = await connect("desktop", client_id)
    old_id = await bridge.send(conn, "notice", note("old"))

    release = asyncio.Event()
    started = asyncio.Event()

    class SlowWS(FakeWS):
        async def send_text(self, data: str) -> None:
            started.set()
            await release.wait()
            await super().send_text(data)

    slow = SlowWS()
    reconnect = asyncio.create_task(bridge.on_connect(slow, client_id, "desktop"))
    await started.wait()  # replay is mid-write and holds the per-client lock
    new_conn = bridge._connections[client_id]
    sender = asyncio.create_task(bridge.send(new_conn, "notice", note("new")))
    await asyncio.sleep(0.05)
    assert not sender.done()
    assert slow.sent == []
    release.set()
    await asyncio.gather(reconnect, sender)
    ids = [e["id"] for e in slow.envelopes()]
    assert ids[0] == str(old_id)
    assert len(ids) == 2


async def test_replay_after_bridge_restart(journal: Journal, db_path: Path, clock: Clock) -> None:
    client_id = uuid4()
    first = CapmeBridge(journal=journal)
    ws1 = FakeWS()
    await first.on_connect(ws1, client_id, "android")
    conn = first._connections[client_id]
    ids = [await first.send(conn, "notice", note(str(i))) for i in range(3)]

    second_journal = Journal(db_path, clock=clock)
    try:
        second = CapmeBridge(journal=second_journal)
        ws2 = FakeWS()
        await second.on_connect(ws2, client_id, "android")
        assert [e["id"] for e in ws2.envelopes()] == [str(i) for i in ids]
    finally:
        await second_journal.close()


# --- dead sockets during replay ------------------------------------------------------------------------------


async def test_replay_to_a_dead_socket_does_not_raise(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    client_id = uuid4()
    conn, _ = await connect("desktop", client_id)
    await bridge.send(conn, "notice", note("x"))
    await connect("desktop", client_id, FakeWS(fail=True))


async def test_replay_to_a_dead_socket_attempts_every_frame_and_keeps_the_journal(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    client_id = uuid4()
    conn, _ = await connect("desktop", client_id)
    for i in range(3):
        await bridge.send(conn, "notice", note(str(i)))
    dead = FakeWS(fail=True)
    await connect("desktop", client_id, dead)
    assert dead.attempts == 3
    assert len(await bridge.journal.pending(client_id)) == 3


async def test_envelopes_sent_to_a_dead_socket_arrive_on_the_next_connection(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    client_id = uuid4()
    conn, _ = await connect("desktop", client_id, FakeWS(fail=True))
    ids = [await bridge.send(conn, "notice", note(str(i))) for i in range(3)]
    _, live = await connect("desktop", client_id)
    assert [e["id"] for e in live.envelopes()] == [str(i) for i in ids]


async def test_dead_socket_during_replay_is_logged(
    bridge: CapmeBridge, connect: Callable[..., Any], caplog: pytest.LogCaptureFixture
) -> None:
    client_id = uuid4()
    conn, _ = await connect("desktop", client_id)
    await bridge.send(conn, "notice", note("x"))
    with caplog.at_level(logging.WARNING, logger="capme.bridge.server"):
        await connect("desktop", client_id, FakeWS(fail=True))
    assert any(r.levelno >= logging.WARNING for r in caplog.records)


async def test_replay_continues_after_a_single_failed_write(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    client_id = uuid4()
    conn, _ = await connect("desktop", client_id)
    for i in range(3):
        await bridge.send(conn, "notice", note(str(i)))

    class Flaky(FakeWS):
        async def send_text(self, data: str) -> None:
            self.attempts += 1
            if self.attempts == 2:
                raise ConnectionError("blip")
            self.sent.append(data)

    flaky = Flaky()
    await connect("desktop", client_id, flaky)
    assert flaky.attempts == 3
    assert [e["payload"]["text"] for e in flaky.envelopes()] == ["0", "2"]


# --- retention / purge on connect ----------------------------------------------------------------------------------


async def test_old_unacknowledged_envelopes_are_still_replayed(
    bridge: CapmeBridge, connect: Callable[..., Any], clock: Clock
) -> None:
    client_id = uuid4()
    conn, _ = await connect("desktop", client_id)
    env_id = await bridge.send(conn, "notice", note("ancient"))
    clock.now += 30 * DAY_MS
    _, ws = await connect("desktop", client_id)
    assert [e["id"] for e in ws.envelopes()] == [str(env_id)]


async def test_connect_expires_processed_ids_after_seven_days(
    bridge: CapmeBridge, connect: Callable[..., Any], clock: Clock
) -> None:
    log = HandlerLog()
    bridge.register(TextInput, log)
    client_id = uuid4()
    conn, _ = await connect("desktop", client_id)
    text = frame("text.input")
    await bridge.on_text_frame(conn, text)
    clock.now += 7 * DAY_MS + 1
    conn2, _ = await connect("desktop", client_id)
    await bridge.on_text_frame(conn2, text)
    assert len(log.calls) == 2  # id aged out of the dedupe set


async def test_connect_keeps_processed_ids_younger_than_seven_days(
    bridge: CapmeBridge, connect: Callable[..., Any], clock: Clock
) -> None:
    log = HandlerLog()
    bridge.register(TextInput, log)
    client_id = uuid4()
    conn, _ = await connect("desktop", client_id)
    text = frame("text.input")
    await bridge.on_text_frame(conn, text)
    clock.now += 7 * DAY_MS - 1000
    conn2, _ = await connect("desktop", client_id)
    await bridge.on_text_frame(conn2, text)
    assert len(log.calls) == 1


async def test_processed_ids_are_stamped_with_the_journal_clock(
    bridge: CapmeBridge, connect: Callable[..., Any], clock: Clock
) -> None:
    conn, _ = await connect("desktop")
    text = frame("text.input")
    clock.now = 4_242_424
    await bridge.on_text_frame(conn, text)
    db = await bridge.journal._db()
    rows = await db.fetchall("SELECT processed_at FROM processed_envelopes")
    assert [r[0] for r in rows] == [4_242_424]


# --- end-to-end scenarios ------------------------------------------------------------------------------------------


async def test_full_conversation_round_trip(bridge: CapmeBridge, connect: Callable[..., Any]) -> None:
    """Client sends text, backend handler replies, client acks the reply."""
    inbox = HandlerLog()

    async def echo(conn: Any, payload: TextInput) -> None:
        inbox.calls.append((conn, payload))
        await bridge.send(conn, "notice", Notice(code="PLAIN_RESPONSE", text=payload.text))

    bridge.register(TextInput, echo)
    conn, ws = await connect("desktop")
    request = frame("text.input", {"text": "hello bridge"})
    await bridge.on_text_frame(conn, request)

    assert [p.text for p in inbox.payloads] == ["hello bridge"]
    assert ws.acked_ids() == [json.loads(request)["id"]]
    (reply,) = ws.notices()
    assert reply["payload"] == {"code": "PLAIN_RESPONSE", "text": "hello bridge"}
    assert len(await bridge.journal.pending(conn.client_id)) == 1

    await bridge.on_text_frame(conn, ack_frame(reply["id"]))
    assert await bridge.journal.pending(conn.client_id) == []


async def test_lost_reply_is_redelivered_once_after_reconnect(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    async def echo(conn: Any, payload: TextInput) -> None:
        await bridge.send(conn, "notice", Notice(code="PLAIN_RESPONSE", text=payload.text))

    bridge.register(TextInput, echo)
    client_id = uuid4()
    conn, dead_ws = await connect("android", client_id, FakeWS(fail=True))
    request = frame("text.input", {"text": "are you there"})
    await bridge.on_text_frame(conn, request)

    conn2, live = await connect("android", client_id)
    assert [e["payload"]["text"] for e in live.notices()] == ["are you there"]

    # the client resends its request because it never saw the ack; it must not be processed twice
    await bridge.on_text_frame(conn2, request)
    assert [e["payload"]["text"] for e in live.notices()] == ["are you there"]
    assert len(live.acks()) == 1


async def test_client_retransmits_until_acked_without_double_processing(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    log = HandlerLog()
    bridge.register(Notice, log)  # wrong model on purpose: never invoked for text.input
    text_log = HandlerLog()
    bridge.register(TextInput, text_log)
    conn, ws = await connect("desktop")
    request = frame("text.input")
    for _ in range(5):
        await bridge.on_text_frame(conn, request)
    assert len(text_log.calls) == 1
    assert log.calls == []
    assert len(ws.acks()) == 5


async def test_interleaved_clients_do_not_see_each_others_traffic(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    a, ws_a = await connect("desktop")
    b, ws_b = await connect("android")
    await bridge.send(a, "notice", note("to a"))
    await bridge.send(b, "notice", note("to b"))
    await bridge.on_text_frame(a, frame("text.input"))
    assert [e["payload"]["text"] for e in ws_a.notices()] == ["to a"]
    assert [e["payload"]["text"] for e in ws_b.notices()] == ["to b"]
    assert len(ws_a.acks()) == 1
    assert ws_b.acks() == []


async def test_messages_interleaved_with_acks_replay_only_what_is_unacked(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    client_id = uuid4()
    conn, _ = await connect("desktop", client_id)
    first = await bridge.send(conn, "notice", note("first"))
    second = await bridge.send(conn, "notice", note("second"))
    await bridge.on_text_frame(conn, ack_frame(str(first)))
    third = await bridge.send(conn, "notice", note("third"))
    _, ws = await connect("desktop", client_id)
    assert [e["id"] for e in ws.envelopes()] == [str(second), str(third)]


async def test_mixed_valid_and_invalid_traffic_is_handled_frame_by_frame(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    log = HandlerLog()
    bridge.register(TextInput, log)
    conn, ws = await connect("desktop")
    frames = [
        frame("text.input", {"text": "one"}),
        "garbage",
        frame("text.input", {"text": ""}),
        frame("text.input", {"text": "two"}, v=3),
        frame("mystery", {}),
        frame("text.input", {"text": "three"}),
    ]
    for text in frames:
        await bridge.on_text_frame(conn, text)
    assert [p.text for p in log.payloads] == ["one", "three"]
    assert ws.notice_codes() == ["INVALID_ENVELOPE", "INVALID_PAYLOAD", "PROTOCOL_VERSION_MISMATCH"]
    assert len(ws.acks()) == 5  # everything except the garbage frame


async def test_notice_ids_can_be_acknowledged_by_the_client(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    conn, ws = await connect("desktop")
    await bridge.on_text_frame(conn, "garbage")
    notice_id = ws.notices()[0]["id"]
    assert UUID(notice_id).version == 4
    await bridge.on_text_frame(conn, ack_frame(notice_id))
    assert await bridge.journal.pending(conn.client_id) == []
