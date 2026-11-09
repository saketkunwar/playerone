"""L3-backed journal and processed-id set (Req 3.5, 3.6, 3.8; design "Journal and replay")."""
from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from capme.bridge.journal import PROCESSED_RETENTION_MS, Journal, JournalRow
from capme.memory.l3 import L3Store

from helpers import Clock

DAY_MS = 24 * 60 * 60 * 1000


def _rows(db_path: Path, sql: str, params: tuple[object, ...] = ()) -> list[tuple[object, ...]]:
    con = sqlite3.connect(db_path)
    try:
        return con.execute(sql, params).fetchall()
    finally:
        con.close()


# --- constants and lifecycle ---------------------------------------------------------------------------


def test_processed_retention_is_seven_days() -> None:
    assert PROCESSED_RETENTION_MS == 7 * DAY_MS


async def test_journal_does_not_touch_disk_until_first_use(db_path: Path, clock: Clock) -> None:
    j = Journal(db_path, clock=clock)
    assert not db_path.exists()
    await j.close()
    assert not db_path.exists()


async def test_first_use_creates_database_and_parent_directory(journal: Journal, db_path: Path) -> None:
    assert not db_path.parent.exists()
    await journal.pending(uuid4())
    assert db_path.exists()


async def test_database_has_the_wire_tables(journal: Journal, db_path: Path) -> None:
    await journal.pending(uuid4())
    tables = {r[0] for r in _rows(db_path, "SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"wire_journal", "processed_envelopes"} <= tables


async def test_database_uses_wal(journal: Journal, db_path: Path) -> None:
    await journal.pending(uuid4())
    assert _rows(db_path, "PRAGMA journal_mode")[0][0] == "wal"


async def test_close_is_idempotent(journal: Journal) -> None:
    await journal.pending(uuid4())
    await journal.close()
    await journal.close()


async def test_close_before_use_is_harmless(journal: Journal) -> None:
    await journal.close()


async def test_journal_reopens_after_close(journal: Journal) -> None:
    client = uuid4()
    await journal.append(client, uuid4(), "{}")
    await journal.close()
    assert len(await journal.pending(client)) == 1


async def test_data_persists_across_journal_instances(db_path: Path, clock: Clock) -> None:
    client, env_id = uuid4(), uuid4()
    first = Journal(db_path, clock=clock)
    await first.append(client, env_id, '{"a":1}')
    await first.mark_processed(env_id, client)
    await first.close()

    second = Journal(db_path, clock=clock)
    try:
        assert [r.envelope_id for r in await second.pending(client)] == [env_id]
        assert await second.seen(env_id)
    finally:
        await second.close()


async def test_concurrent_first_use_opens_one_store(db_path: Path, clock: Clock) -> None:
    j = Journal(db_path, clock=clock)
    try:
        client = uuid4()
        await asyncio.gather(*(j.pending(client) for _ in range(10)))
        assert j._store is not None
    finally:
        await j.close()


async def test_from_store_shares_the_open_store(tmp_path: Path, clock: Clock) -> None:
    store = await L3Store.open(tmp_path / "shared.db")
    try:
        j = Journal.from_store(store, clock=clock)
        client = uuid4()
        await j.append(client, uuid4(), "{}")
        rows = await store.fetchall("SELECT client_id FROM wire_journal")
        assert [r[0] for r in rows] == [str(client)]
    finally:
        await store.close()


async def test_from_store_close_leaves_store_open(tmp_path: Path, clock: Clock) -> None:
    store = await L3Store.open(tmp_path / "shared.db")
    try:
        j = Journal.from_store(store, clock=clock)
        await j.close()
        # the owner still has a working store
        assert await store.fetchall("SELECT 1") == [(1,)]
    finally:
        await store.close()


# --- append / pending ----------------------------------------------------------------------------------------


async def test_pending_is_empty_for_unknown_client(journal: Journal) -> None:
    assert await journal.pending(uuid4()) == []


async def test_append_returns_sequence_starting_at_one(journal: Journal) -> None:
    assert await journal.append(uuid4(), uuid4(), "{}") == 1


async def test_append_sequence_increments_per_client(journal: Journal) -> None:
    client = uuid4()
    seqs = [await journal.append(client, uuid4(), "{}") for _ in range(5)]
    assert seqs == [1, 2, 3, 4, 5]


async def test_sequences_are_independent_per_client(journal: Journal) -> None:
    a, b = uuid4(), uuid4()
    assert await journal.append(a, uuid4(), "{}") == 1
    assert await journal.append(a, uuid4(), "{}") == 2
    assert await journal.append(b, uuid4(), "{}") == 1
    assert await journal.append(a, uuid4(), "{}") == 3
    assert await journal.append(b, uuid4(), "{}") == 2


async def test_pending_returns_rows_in_send_order(journal: Journal) -> None:
    client = uuid4()
    ids = [uuid4() for _ in range(6)]
    for i, env_id in enumerate(ids):
        await journal.append(client, env_id, f'{{"n":{i}}}')
    rows = await journal.pending(client)
    assert [r.envelope_id for r in rows] == ids
    assert [r.seq for r in rows] == [1, 2, 3, 4, 5, 6]
    assert [r.envelope_json for r in rows] == [f'{{"n":{i}}}' for i in range(6)]


async def test_pending_row_types(journal: Journal) -> None:
    client, env_id = uuid4(), uuid4()
    await journal.append(client, env_id, "payload")
    (row,) = await journal.pending(client)
    assert isinstance(row, JournalRow)
    assert isinstance(row.envelope_id, UUID)
    assert isinstance(row.seq, int)
    assert isinstance(row.envelope_json, str)


async def test_pending_only_returns_rows_for_the_client(journal: Journal) -> None:
    a, b = uuid4(), uuid4()
    a_id, b_id = uuid4(), uuid4()
    await journal.append(a, a_id, "for a")
    await journal.append(b, b_id, "for b")
    assert [r.envelope_id for r in await journal.pending(a)] == [a_id]
    assert [r.envelope_id for r in await journal.pending(b)] == [b_id]


async def test_pending_does_not_remove_rows(journal: Journal) -> None:
    client = uuid4()
    await journal.append(client, uuid4(), "x")
    assert len(await journal.pending(client)) == 1
    assert len(await journal.pending(client)) == 1


async def test_append_stores_envelope_text_unchanged(journal: Journal) -> None:
    client = uuid4()
    text = '{"v":1,"payload":{"t":"héllo ✓ \\n 世界"}}'
    await journal.append(client, uuid4(), text)
    (row,) = await journal.pending(client)
    assert row.envelope_json == text


async def test_append_handles_large_envelopes(journal: Journal) -> None:
    client = uuid4()
    text = "x" * 500_000
    await journal.append(client, uuid4(), text)
    (row,) = await journal.pending(client)
    assert row.envelope_json == text


async def test_append_records_clock_time(journal: Journal, clock: Clock, db_path: Path) -> None:
    clock.now = 1_234_567
    env_id = uuid4()
    await journal.append(uuid4(), env_id, "x")
    rows = _rows(db_path, "SELECT created_at FROM wire_journal WHERE envelope_id = ?", (str(env_id),))
    assert rows == [(1_234_567,)]


async def test_append_duplicate_envelope_id_is_rejected(journal: Journal) -> None:
    client, env_id = uuid4(), uuid4()
    await journal.append(client, env_id, "first")
    with pytest.raises(Exception):
        await journal.append(client, env_id, "second")
    rows = await journal.pending(client)
    assert [r.envelope_json for r in rows] == ["first"]


async def test_failed_append_does_not_burn_a_sequence_number(journal: Journal) -> None:
    client, env_id = uuid4(), uuid4()
    await journal.append(client, env_id, "first")
    with pytest.raises(Exception):
        await journal.append(client, env_id, "dup")
    assert await journal.append(client, uuid4(), "next") == 2


async def test_concurrent_appends_get_distinct_ordered_sequences(journal: Journal) -> None:
    client = uuid4()
    seqs = await asyncio.gather(*(journal.append(client, uuid4(), str(i)) for i in range(25)))
    assert sorted(seqs) == list(range(1, 26))
    rows = await journal.pending(client)
    assert [r.seq for r in rows] == list(range(1, 26))


async def test_rows_land_in_the_wire_journal_table(journal: Journal, db_path: Path) -> None:
    client, env_id = uuid4(), uuid4()
    await journal.append(client, env_id, "body")
    rows = _rows(db_path, "SELECT envelope_id, client_id, seq, envelope_json FROM wire_journal")
    assert rows == [(str(env_id), str(client), 1, "body")]


# --- ack ---------------------------------------------------------------------------------------------------------


async def test_ack_removes_row_and_returns_true(journal: Journal) -> None:
    client, env_id = uuid4(), uuid4()
    await journal.append(client, env_id, "x")
    assert await journal.ack(client, env_id) is True
    assert await journal.pending(client) == []


async def test_ack_unknown_id_returns_false(journal: Journal) -> None:
    assert await journal.ack(uuid4(), uuid4()) is False


async def test_ack_twice_returns_false_the_second_time(journal: Journal) -> None:
    client, env_id = uuid4(), uuid4()
    await journal.append(client, env_id, "x")
    assert await journal.ack(client, env_id) is True
    assert await journal.ack(client, env_id) is False


async def test_ack_from_wrong_client_does_not_remove_row(journal: Journal) -> None:
    owner, other, env_id = uuid4(), uuid4(), uuid4()
    await journal.append(owner, env_id, "x")
    assert await journal.ack(other, env_id) is False
    assert [r.envelope_id for r in await journal.pending(owner)] == [env_id]


async def test_ack_removes_only_the_acknowledged_row(journal: Journal) -> None:
    client = uuid4()
    ids = [uuid4() for _ in range(4)]
    for env_id in ids:
        await journal.append(client, env_id, str(env_id))
    await journal.ack(client, ids[1])
    rows = await journal.pending(client)
    assert [r.envelope_id for r in rows] == [ids[0], ids[2], ids[3]]
    assert [r.seq for r in rows] == [1, 3, 4]


async def test_ack_out_of_order_keeps_remaining_order(journal: Journal) -> None:
    client = uuid4()
    ids = [uuid4() for _ in range(5)]
    for env_id in ids:
        await journal.append(client, env_id, "x")
    for env_id in (ids[3], ids[0], ids[4]):
        await journal.ack(client, env_id)
    assert [r.envelope_id for r in await journal.pending(client)] == [ids[1], ids[2]]


async def test_ack_leaves_other_clients_untouched(journal: Journal) -> None:
    a, b = uuid4(), uuid4()
    a_id, b_id = uuid4(), uuid4()
    await journal.append(a, a_id, "x")
    await journal.append(b, b_id, "y")
    await journal.ack(a, a_id)
    assert await journal.pending(a) == []
    assert [r.envelope_id for r in await journal.pending(b)] == [b_id]


async def test_append_after_ack_continues_after_remaining_rows(journal: Journal) -> None:
    client = uuid4()
    first, second = uuid4(), uuid4()
    await journal.append(client, first, "1")
    await journal.append(client, second, "2")
    await journal.ack(client, first)
    assert await journal.append(client, uuid4(), "3") == 3


async def test_ack_all_rows_empties_the_journal(journal: Journal) -> None:
    client = uuid4()
    ids = [uuid4() for _ in range(3)]
    for env_id in ids:
        await journal.append(client, env_id, "x")
    for env_id in ids:
        await journal.ack(client, env_id)
    assert await journal.pending(client) == []


async def test_ack_does_not_touch_processed_set(journal: Journal) -> None:
    client, env_id = uuid4(), uuid4()
    await journal.mark_processed(env_id, client)
    await journal.ack(client, env_id)
    assert await journal.seen(env_id)


# --- processed ids ------------------------------------------------------------------------------------------------------


async def test_unknown_id_is_not_seen(journal: Journal) -> None:
    assert await journal.seen(uuid4()) is False


async def test_mark_processed_new_id_returns_true(journal: Journal) -> None:
    assert await journal.mark_processed(uuid4(), uuid4()) is True


async def test_mark_processed_then_seen(journal: Journal) -> None:
    env_id = uuid4()
    await journal.mark_processed(env_id, uuid4())
    assert await journal.seen(env_id) is True


async def test_mark_processed_repeat_returns_false(journal: Journal) -> None:
    env_id, client = uuid4(), uuid4()
    assert await journal.mark_processed(env_id, client) is True
    assert await journal.mark_processed(env_id, client) is False


async def test_mark_processed_repeat_from_other_client_returns_false(journal: Journal) -> None:
    env_id = uuid4()
    await journal.mark_processed(env_id, uuid4())
    assert await journal.mark_processed(env_id, uuid4()) is False


async def test_seen_is_global_not_per_client(journal: Journal) -> None:
    env_id = uuid4()
    await journal.mark_processed(env_id, uuid4())
    assert await journal.seen(env_id)


async def test_marking_one_id_does_not_mark_others(journal: Journal) -> None:
    client = uuid4()
    marked, other = uuid4(), uuid4()
    await journal.mark_processed(marked, client)
    assert await journal.seen(other) is False


async def test_many_ids_are_tracked_independently(journal: Journal) -> None:
    client = uuid4()
    ids = [uuid4() for _ in range(30)]
    for env_id in ids[:20]:
        await journal.mark_processed(env_id, client)
    assert [await journal.seen(i) for i in ids] == [True] * 20 + [False] * 10


async def test_mark_processed_records_client_and_time(
    journal: Journal, clock: Clock, db_path: Path
) -> None:
    clock.now = 777_000
    client, env_id = uuid4(), uuid4()
    await journal.mark_processed(env_id, client)
    rows = _rows(db_path, "SELECT envelope_id, client_id, processed_at FROM processed_envelopes")
    assert rows == [(str(env_id), str(client), 777_000)]


async def test_repeat_mark_keeps_original_time(journal: Journal, clock: Clock, db_path: Path) -> None:
    env_id, client = uuid4(), uuid4()
    clock.now = 1_000
    await journal.mark_processed(env_id, client)
    clock.now = 9_000
    await journal.mark_processed(env_id, client)
    rows = _rows(db_path, "SELECT processed_at FROM processed_envelopes")
    assert rows == [(1_000,)]


async def test_processed_and_journal_sets_are_separate(journal: Journal) -> None:
    client, env_id = uuid4(), uuid4()
    await journal.append(client, env_id, "x")
    assert await journal.seen(env_id) is False


# --- purge ---------------------------------------------------------------------------------------------------------------


async def test_purge_on_empty_table_removes_nothing(journal: Journal) -> None:
    assert await journal.purge_processed() == 0


async def test_purge_keeps_recent_ids(journal: Journal, clock: Clock) -> None:
    env_id = uuid4()
    await journal.mark_processed(env_id, uuid4())
    clock.now += DAY_MS
    assert await journal.purge_processed() == 0
    assert await journal.seen(env_id)


async def test_purge_removes_ids_older_than_seven_days(journal: Journal, clock: Clock) -> None:
    env_id = uuid4()
    await journal.mark_processed(env_id, uuid4())
    clock.now += 7 * DAY_MS + 1
    assert await journal.purge_processed() == 1
    assert await journal.seen(env_id) is False


async def test_purge_keeps_id_at_exactly_seven_days(journal: Journal, clock: Clock) -> None:
    env_id = uuid4()
    await journal.mark_processed(env_id, uuid4())
    clock.now += 7 * DAY_MS
    assert await journal.purge_processed() == 0
    assert await journal.seen(env_id)


async def test_purge_keeps_id_one_millisecond_before_cutoff(journal: Journal, clock: Clock) -> None:
    env_id = uuid4()
    await journal.mark_processed(env_id, uuid4())
    clock.now += 7 * DAY_MS - 1
    assert await journal.purge_processed() == 0


async def test_purge_removes_only_the_old_ids(journal: Journal, clock: Clock) -> None:
    client = uuid4()
    old_ids = [uuid4() for _ in range(3)]
    for env_id in old_ids:
        await journal.mark_processed(env_id, client)
    clock.now += 6 * DAY_MS
    fresh = uuid4()
    await journal.mark_processed(fresh, client)
    clock.now += 2 * DAY_MS
    assert await journal.purge_processed() == 3
    assert [await journal.seen(i) for i in old_ids] == [False] * 3
    assert await journal.seen(fresh)


async def test_purge_returns_count(journal: Journal, clock: Clock) -> None:
    for _ in range(7):
        await journal.mark_processed(uuid4(), uuid4())
    clock.now += 8 * DAY_MS
    assert await journal.purge_processed() == 7
    assert await journal.purge_processed() == 0


async def test_purged_id_can_be_marked_again(journal: Journal, clock: Clock) -> None:
    env_id, client = uuid4(), uuid4()
    await journal.mark_processed(env_id, client)
    clock.now += 8 * DAY_MS
    await journal.purge_processed()
    assert await journal.mark_processed(env_id, client) is True


async def test_purge_never_touches_unacknowledged_journal_rows(journal: Journal, clock: Clock) -> None:
    client, env_id = uuid4(), uuid4()
    await journal.append(client, env_id, "x")
    clock.now += 30 * DAY_MS
    await journal.purge_processed()
    assert [r.envelope_id for r in await journal.pending(client)] == [env_id]


async def test_default_clock_is_wall_time(db_path: Path) -> None:
    j = Journal(db_path)
    try:
        env_id = uuid4()
        await j.mark_processed(env_id, uuid4())
        (stamp,) = _rows(db_path, "SELECT processed_at FROM processed_envelopes")[0]
        import time

        assert abs(int(stamp) - time.time() * 1000) < 60_000  # type: ignore[call-overload]
    finally:
        await j.close()
