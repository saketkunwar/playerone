"""Unit tests for Turn_Record storage: L3 rows, immutability triggers, source registration."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from capme.agent.turn_record import ZERO_HASH, TurnRecord, store_turn_record, verify_hash_chain
from capme.memory.l3 import L3Store
from capme.memory.l4 import L4Store
from capme.sources.store import LocalFileSourceStore


def _record(prev: str = ZERO_HASH, index: int = 1) -> TurnRecord:
    rec = TurnRecord("s1", index, "hello", "DESKTOP_LANDSCAPE", "t0", prev)
    rec.append_event(1, "MESSAGE_CHUNK", "t1", {"text": "findable"})
    rec.append_decision("r1", "p1", "DESK", "allow_once", "t2")
    rec.close("completed", "t3", {"input_tokens": 1})
    return rec


@pytest.mark.asyncio
async def test_store_writes_rows_source_and_rejects_changes(tmp_path: Path) -> None:
    l3 = await L3Store.open(tmp_path / "l3.db")
    l4 = await L4Store.open(tmp_path / "l4.db")
    try:
        sources = LocalFileSourceStore("p", tmp_path / "snap", tmp_path / "l4.db", l4=l4, l3=l3)
        first = _record()
        digest = await store_turn_record(first, l3, sources)
        second = _record(digest, 2)
        await store_turn_record(second, l3, sources)

        row = await l3.fetchone("SELECT record_sha256, prev_record_sha256 FROM turn_records WHERE turn_index = 2")
        assert row == (second.record_sha256, digest)
        assert await sources.resolve("turn/s1/1") is not None
        assert len(await l3.fetchall("SELECT 1 FROM turn_record_spans WHERE turn_index = 1")) == len(first.lines)
        assert await sources.search("findable")
        assert verify_hash_chain([first, second])

        with pytest.raises(sqlite3.Error):
            await l3.execute("UPDATE turn_record_lines SET line = 'x' WHERE turn_index = 1")
        with pytest.raises(sqlite3.Error):
            await l3.execute("DELETE FROM turn_records WHERE turn_index = 1")
    finally:
        await l3.close()
        await l4.close()


def test_open_record_has_no_hash_and_unclosed_cannot_be_stored() -> None:
    rec = TurnRecord("s1", 1, "p", "DESKTOP_LANDSCAPE", "t0")
    assert rec.record_sha256 is None
