"""Unit tests for the Span_Tool sink and mcpServers entry (Req 13.1, 13.5)."""

from __future__ import annotations

import asyncio
import json
import stat
from pathlib import Path

import pytest

from capme.agent.span_tool.sink import SpanReport, SpanSink, parse_report, span_tool_server_entry

SID = "a" * 64


def _line(**over: object) -> bytes:
    rec: dict[str, object] = {"source_title": "t", "source_id": SID, "byte_start": 0, "byte_end": 4}
    rec.update(over)
    return json.dumps(rec).encode() + b"\n"


def test_parse_report_accepts_valid_and_rejects_bad() -> None:
    assert parse_report(_line()) == SpanReport("t", SID, 0, 4)
    assert parse_report(_line(byte_end=0)) is None
    assert parse_report(_line(byte_end=70000)) is None
    assert parse_report(_line(source_id="zz")) is None
    assert parse_report(_line(byte_start=True)) is None
    assert parse_report(b"not json\n") is None
    assert parse_report(b'{"source_title": "t"}\n') is None


def test_server_entry_names_capme_sources() -> None:
    e = span_tool_server_entry("pid", Path("/d"), Path("/s.sock"))
    assert e["name"] == "capme-sources"
    assert e["args"][:2] == ["-m", "capme.agent.span_tool"]
    assert "/s.sock" in e["args"]


@pytest.mark.asyncio
async def test_sink_is_0600_and_filters_reports(tmp_path: Path) -> None:
    got: list[SpanReport] = []
    sink = SpanSink(tmp_path / "run" / "s.sock", got.append, lambda title, sid: title == "t")
    await sink.start()
    try:
        assert stat.S_IMODE(sink.path.stat().st_mode) == 0o600
        _, w = await asyncio.open_unix_connection(str(sink.path))
        w.write(_line() + _line(source_title="other") + b"junk\n")
        await w.drain()
        w.close()
        for _ in range(50):
            if sink.rejected >= 2:
                break
            await asyncio.sleep(0.02)
    finally:
        await sink.close()
    assert got == [SpanReport("t", SID, 0, 4)]
    assert sink.rejected == 2
    assert not sink.path.exists()


@pytest.mark.asyncio
async def test_accepted_report_becomes_span_line_in_turn_record(tmp_path: Path) -> None:
    from capme.agent.span_tool.sink import record_span_report
    from capme.agent.turn_record import TurnRecord

    rec = TurnRecord("sess", 1, "p", "DESKTOP_LANDSCAPE", "t0")
    sink = SpanSink(tmp_path / "run" / "r.sock", lambda r: record_span_report(rec, r), lambda t, s: t == "t")
    await sink.start()
    try:
        _, w = await asyncio.open_unix_connection(str(sink.path))
        w.write(_line() + _line(source_title="other"))
        await w.drain()
        w.close()
        for _ in range(50):
            if sink.rejected >= 1 and len(rec.unflushed_lines()) >= 2:
                break
            await asyncio.sleep(0.02)
    finally:
        await sink.close()
    spans = [d for d in (json.loads(ln) for _, ln in rec.unflushed_lines()) if d.get("type") == "span"]
    assert spans == [{"type": "span", "source_title": "t", "source_id": SID, "byte_start": 0, "byte_end": 4}]
