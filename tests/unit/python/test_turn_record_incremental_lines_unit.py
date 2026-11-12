"""Unit tests: lines reach L3 while the turn runs; SourceStore segments are the lines (A5, DA-6)."""

from __future__ import annotations

from pathlib import Path

import pytest

from capme.agent.turn_record import TurnRecord, flush_turn_record_lines, store_turn_record
from capme.memory.l3 import L3Store
from capme.memory.l4 import L4Store
from capme.sources.store import LocalFileSourceStore


@pytest.mark.asyncio
async def test_lines_are_appended_before_close_then_marked_final(tmp_path: Path) -> None:
    l3 = await L3Store.open(tmp_path / "l3.db")
    l4 = await L4Store.open(tmp_path / "l4.db")
    try:
        sources = LocalFileSourceStore("p", tmp_path / "snap", tmp_path / "l4.db", l4=l4, l3=l3)
        rec = TurnRecord("s1", 1, "hi", "DESKTOP_LANDSCAPE", "t0")
        assert await flush_turn_record_lines(rec, l3) == 1
        rec.append_event(1, "MESSAGE_CHUNK", "t1", {"text": "midturn"})
        assert await flush_turn_record_lines(rec, l3) == 1
        assert await flush_turn_record_lines(rec, l3) == 0
        rows = await l3.fetchall(
            "SELECT line_no, final FROM turn_record_lines WHERE agent_session_id = 's1' ORDER BY line_no"
        )
        assert rows == [(1, 0), (2, 0)]
        assert await l3.fetchall("SELECT 1 FROM turn_records") == []

        rec.close("completed", "t2", {})
        await store_turn_record(rec, l3, sources)
        rows = await l3.fetchall(
            "SELECT line_no, line, final FROM turn_record_lines WHERE agent_session_id = 's1' ORDER BY line_no"
        )
        assert [r[0] for r in rows] == [1, 2, 3]
        assert all(r[2] == 1 for r in rows)
        assert "".join(r[1] for r in rows).encode() == rec.canonical_bytes()
    finally:
        await l3.close()
        await l4.close()


@pytest.mark.asyncio
async def test_appended_lines_are_redacted(tmp_path: Path) -> None:
    l3 = await L3Store.open(tmp_path / "l3.db")
    try:
        rec = TurnRecord("s2", 1, "p", "DESKTOP_LANDSCAPE", "t0", secret_values=["hunter2-secret"])
        rec.append_event(1, "MESSAGE_CHUNK", "t1", {"text": "pw hunter2-secret"})
        await flush_turn_record_lines(rec, l3)
        rows = await l3.fetchall("SELECT line FROM turn_record_lines WHERE agent_session_id = 's2'")
        assert rows and all("hunter2-secret" not in r[0] for r in rows)
    finally:
        await l3.close()


@pytest.mark.asyncio
async def test_source_segments_are_the_record_lines(tmp_path: Path) -> None:
    l3 = await L3Store.open(tmp_path / "l3.db")
    l4 = await L4Store.open(tmp_path / "l4.db")
    try:
        sources = LocalFileSourceStore("p", tmp_path / "snap", tmp_path / "l4.db", l4=l4, l3=l3)
        rec = TurnRecord("s3", 1, "héllo. two sentences here. ok", "DESKTOP_LANDSCAPE", "t0")
        rec.append_event(1, "MESSAGE_CHUNK", "t1", {"text": "One. Two. Three."})
        rec.close("completed", "t2", {})
        await store_turn_record(rec, l3, sources)
        found = await sources.resolve("turn/s3/1")
        assert found is not None
        segs = await sources.segments(found.source_id)
        assert [(s.byte_start, s.byte_end) for s in segs] == rec.line_spans()
        assert [s.text for s in segs] == list(rec.lines)
        data = rec.canonical_bytes()
        for s in segs:
            assert data[s.byte_start : s.byte_end].decode() == s.text
        indexed = await l4.fetchall(
            "SELECT byte_start, byte_end FROM source_segments WHERE source_id = ? ORDER BY byte_start",
            (found.source_id,),
        )
        assert [(int(a), int(b)) for a, b in indexed] == rec.line_spans()
    finally:
        await l3.close()
        await l4.close()
