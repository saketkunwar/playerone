"""Unit tests for Turn_Record open fields, append order, title and cross-session search (Req 7.1, 7.2, 7.5, 7.8)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from capme.agent.turn_record import ZERO_HASH, TurnRecord, store_turn_record
from capme.memory.l3 import L3Store
from capme.memory.l4 import L4Store
from capme.sources.store import LocalFileSourceStore


def _parsed(rec: TurnRecord) -> list[dict[str, Any]]:
    return [json.loads(line) for line in rec.lines]


def test_open_record_header_holds_req_7_1_fields() -> None:
    rec = TurnRecord("sess-a", 1, "do the thing", "MOBILE_PORTRAIT_TOUCH", "2026-01-01T00:00:00Z", input="voice")
    header = _parsed(rec)[0]
    assert header["agent_session_id"] == "sess-a"
    assert header["turn_index"] == 1
    assert header["prompt"] == "do the thing"
    assert header["input"] == "voice"
    assert header["device_class"] == "MOBILE_PORTRAIT_TOUCH"
    assert header["started_at"] == "2026-01-01T00:00:00Z"
    assert header["prev_record_sha256"] == ZERO_HASH


def test_default_input_kind_is_text_and_turn_index_zero_rejected() -> None:
    assert _parsed(TurnRecord("s", 1, "p", "DESKTOP_LANDSCAPE", "t"))[0]["input"] == "text"
    with pytest.raises(Exception):
        TurnRecord("s", 0, "p", "DESKTOP_LANDSCAPE", "t")


def test_events_raw_and_decisions_are_stored_in_line_order() -> None:
    rec = TurnRecord("s", 1, "p", "DESKTOP_LANDSCAPE", "t0")
    rec.append_event(1, "MESSAGE_CHUNK", "t1", {"text": "a"})
    rec.append_raw("t2", {"jsonrpc": "2.0", "method": "session/update"})
    rec.append_decision("req-9", "prop-3", "DESK", "allow_once", "t3")
    rec.append_event(2, "TURN_END", "t4", {})
    rec.close("completed", "t5", {"input_tokens": 3})
    lines = _parsed(rec)
    assert [x["type"] for x in lines] == ["header", "event", "raw", "decision", "event", "footer"]
    assert [x["seq"] for x in lines if x["type"] == "event"] == [1, 2]
    assert lines[2]["message"] == {"jsonrpc": "2.0", "method": "session/update"}
    assert lines[3]["proposal_id"] == "prop-3"
    assert lines[3]["surface"] == "DESK"
    assert lines[3]["option_kind"] == "allow_once"
    assert lines[5]["usage"] == {"input_tokens": 3}
    assert lines[5]["ended_at"] == "t5"


def test_title_is_turn_session_index() -> None:
    assert TurnRecord("abc", 7, "p", "DESKTOP_LANDSCAPE", "t").title == "turn/abc/7"


@pytest.mark.asyncio
async def test_registered_source_title_and_search_across_two_sessions(tmp_path: Path) -> None:
    l3 = await L3Store.open(tmp_path / "l3.db")
    l4 = await L4Store.open(tmp_path / "l4.db")
    try:
        sources = LocalFileSourceStore("proj", tmp_path / "snap", tmp_path / "l4.db", l4=l4, l3=l3)
        for sid in ("sess-one", "sess-two"):
            rec = TurnRecord(sid, 1, "p", "DESKTOP_LANDSCAPE", "t0")
            rec.append_event(1, "MESSAGE_CHUNK", "t1", {"text": "zebrafinch marker"})
            rec.close("completed", "t2", {})
            await store_turn_record(rec, l3, sources)
        for sid in ("sess-one", "sess-two"):
            resolved = await sources.resolve(f"turn/{sid}/1")
            assert resolved is not None
        hits = await sources.search("zebrafinch")
        assert len(hits) >= 2
    finally:
        await l3.close()
        await l4.close()
