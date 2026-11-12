"""Vanilla tests for Turn_Record (task 12.2; Req 7.1-7.9)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from capme.agent.turn_record import (
    MAX_EVENT_BYTES,
    ZERO_HASH,
    TurnRecord,
    TurnRecordClosedError,
    TurnRecordError,
    store_turn_record,
    verify_hash_chain,
)
from capme.memory.l3 import L3Store
from capme.memory.l4 import L4Store
from capme.sources.store import LocalFileSourceStore


def make_record(
    idx: int = 1,
    prev: str = ZERO_HASH,
    session: str = "s1",
    secrets: tuple[str, ...] = (),
    payloads: tuple[dict[str, Any], ...] = ({"text": "hello"},),
) -> TurnRecord:
    r = TurnRecord(session, idx, f"prompt {idx}", "DESKTOP_LANDSCAPE", "2026-01-01T00:00:00Z", prev, secret_values=secrets)
    for n, p in enumerate(payloads, start=1):
        r.append_event(n, "AGENT_MESSAGE", "2026-01-01T00:00:01Z", p)
    r.append_raw("2026-01-01T00:00:01Z", {"jsonrpc": "2.0", "method": "x"})
    r.append_decision("req1", "prop1", "DESK", "allow_once", "2026-01-01T00:00:02Z")
    r.close("completed", "2026-01-01T00:00:03Z", {"input_tokens": 3})
    return r


def chain(n: int) -> list[TurnRecord]:
    out: list[TurnRecord] = []
    prev = ZERO_HASH
    for i in range(1, n + 1):
        r = make_record(i, prev)
        out.append(r)
        prev = r.record_sha256 or ""
    return out


# --- record content ------------------------------------------------------------------------


def test_header_and_footer_fields() -> None:
    r = make_record()
    docs = [json.loads(line) for line in r.lines]
    assert docs[0]["type"] == "header"
    assert docs[0]["agent_session_id"] == "s1"
    assert docs[0]["turn_index"] == 1
    assert docs[0]["prompt"] == "prompt 1"
    assert docs[0]["input"] == "text"
    assert docs[0]["device_class"] == "DESKTOP_LANDSCAPE"
    assert docs[0]["started_at"] == "2026-01-01T00:00:00Z"
    assert docs[0]["prev_record_sha256"] == ZERO_HASH
    assert docs[-1]["type"] == "footer"
    assert docs[-1]["ended_at"] == "2026-01-01T00:00:03Z"
    assert docs[-1]["usage"] == {"input_tokens": 3}
    assert [d["type"] for d in docs[1:-1]] == ["event", "raw", "decision"]


def test_decision_fields() -> None:
    d = json.loads(make_record().lines[3])
    assert d["proposal_id"] == "prop1" and d["surface"] == "DESK" and d["option_kind"] == "allow_once"


def test_turn_index_starts_at_one() -> None:
    with pytest.raises(TurnRecordError):
        TurnRecord("s", 0, "p", "DESKTOP_LANDSCAPE", "t")


def test_events_kept_in_append_order() -> None:
    r = make_record(payloads=({"text": "a"}, {"text": "b"}, {"text": "c"}))
    seqs = [json.loads(line)["seq"] for line in r.lines if json.loads(line)["type"] == "event"]
    assert seqs == [1, 2, 3]


def test_canonical_bytes_are_jsonl_sorted_compact() -> None:
    r = make_record()
    data = r.canonical_bytes()
    assert data.endswith(b"\n")
    for line in data.decode().splitlines():
        doc = json.loads(line)
        assert line == json.dumps(doc, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def test_hash_is_sha256_of_bytes() -> None:
    r = make_record()
    assert r.record_sha256 == hashlib.sha256(r.canonical_bytes()).hexdigest()


def test_identical_inputs_give_identical_hash() -> None:
    assert make_record().record_sha256 == make_record().record_sha256


def test_open_record_has_no_hash_or_bytes() -> None:
    r = TurnRecord("s", 1, "p", "DESKTOP_LANDSCAPE", "t")
    assert r.record_sha256 is None
    with pytest.raises(TurnRecordError):
        r.canonical_bytes()


def test_line_spans_cover_bytes() -> None:
    r = make_record()
    data = r.canonical_bytes()
    spans = r.line_spans()
    assert spans[0][0] == 0 and spans[-1][1] == len(data)
    for (a, b), line in zip(spans, r.lines, strict=True):
        assert data[a:b].decode() == line


def test_title() -> None:
    assert make_record(idx=4, session="abc").title == "turn/abc/4"


# --- immutability in memory (Req 7.4) ------------------------------------------------------


def test_closed_record_rejects_changes() -> None:
    r = make_record()
    assert r.closed
    with pytest.raises(TurnRecordClosedError):
        r.append_event(9, "X", "t", {})
    with pytest.raises(TurnRecordClosedError):
        r.append_raw("t", {})
    with pytest.raises(TurnRecordClosedError):
        r.append_decision("r", None, "DESK", "reject_once", "t")
    with pytest.raises(TurnRecordClosedError):
        r.close()


# --- redaction (Req 7.6) -------------------------------------------------------------------


def test_secret_removed_from_every_field() -> None:
    secret = "sk-very-secret-value-123"
    r = TurnRecord("s", 1, f"use {secret}", "DESKTOP_LANDSCAPE", "t", secret_values=(secret,))
    r.append_event(1, "AGENT_MESSAGE", "t", {"text": f"key={secret}", "nested": {"a": [secret]}})
    r.append_raw("t", {"params": {"k": secret}})
    r.close("completed", "t", {"note": secret})
    assert secret.encode() not in r.canonical_bytes()
    assert b"[REDACTED]" in r.canonical_bytes()


def test_secret_in_dict_key_is_removed() -> None:
    secret = "topsecretkey99"
    r = TurnRecord("s", 1, "p", "DESKTOP_LANDSCAPE", "t", secret_values=(secret,))
    r.append_raw("t", {secret: 1})
    r.close()
    assert secret.encode() not in r.canonical_bytes()


# --- truncation (Req 7.7) ------------------------------------------------------------------


def test_small_payload_not_truncated() -> None:
    ev = json.loads(make_record().lines[1])
    assert "truncated" not in ev["payload"]


def test_large_payload_truncated_with_full_length() -> None:
    big = "a" * (MAX_EVENT_BYTES + 5000)
    r = make_record(payloads=({"text": big},))
    p = json.loads(r.lines[1])["payload"]
    assert p["truncated"] is True
    assert p["full_bytes"] == len(big)
    assert 0 < len(p["text"].encode()) <= MAX_EVENT_BYTES
    assert big.startswith(p["text"])
    assert len(r.lines[1].encode()) <= MAX_EVENT_BYTES + 1024


def test_payload_exactly_at_limit_ok_and_multibyte_truncates_cleanly() -> None:
    big = "é" * MAX_EVENT_BYTES  # 2 MiB in UTF-8
    r = make_record(payloads=({"text": big},))
    p = json.loads(r.lines[1])["payload"]
    assert p["truncated"] is True
    assert p["full_bytes"] == len(big.encode())
    assert big.startswith(p["text"])


def test_truncated_payload_with_escapes_fits() -> None:
    big = '"' * (MAX_EVENT_BYTES + 10)
    r = make_record(payloads=({"text": big},))
    p = json.loads(r.lines[1])["payload"]
    assert p["truncated"] is True
    assert len(json.dumps(p, separators=(",", ":")).encode()) <= MAX_EVENT_BYTES + 100


# --- hash chain (Req 7.3, 7.9) -------------------------------------------------------------


def test_first_record_links_to_zero_hash() -> None:
    assert chain(1)[0].prev_record_sha256 == "0" * 64


def test_valid_chain_verifies() -> None:
    assert verify_hash_chain(chain(4))
    assert verify_hash_chain([r.canonical_bytes() for r in chain(3)])
    assert verify_hash_chain([])


def test_each_record_links_to_previous_hash() -> None:
    recs = chain(3)
    assert recs[1].prev_record_sha256 == recs[0].record_sha256
    assert recs[2].prev_record_sha256 == recs[1].record_sha256


def test_changed_middle_record_detected() -> None:
    recs = [r.canonical_bytes() for r in chain(4)]
    recs[1] = recs[1].replace(b"prompt 2", b"prompt X")
    assert not verify_hash_chain(recs)


def test_removed_record_detected() -> None:
    recs = [r.canonical_bytes() for r in chain(4)]
    assert not verify_hash_chain(recs[:1] + recs[2:])
    assert not verify_hash_chain(recs[1:])


def test_reordered_records_detected() -> None:
    recs = [r.canonical_bytes() for r in chain(4)]
    recs[1], recs[2] = recs[2], recs[1]
    assert not verify_hash_chain(recs)


def test_malformed_record_detected() -> None:
    recs = [r.canonical_bytes() for r in chain(2)]
    assert not verify_hash_chain([recs[0], b"not json\n"])
    assert not verify_hash_chain([recs[0][:-1]])  # missing trailing newline
    assert not verify_hash_chain([b"\xff\xfe"])


def test_noncanonical_rewrite_detected() -> None:
    data = chain(1)[0].canonical_bytes().decode()
    spaced = data.replace('","', '", "', 1)
    assert not verify_hash_chain([spaced])


# --- storage (Req 7.3, 7.4, 7.5, 7.8) ------------------------------------------------------


def run(coro: Any) -> Any:
    return asyncio.run(coro)


async def _stores(tmp_path: Path) -> tuple[Any, ...]:
    l3 = await L3Store.open(tmp_path / "l3.db")
    l4 = await L4Store.open(tmp_path / "l4.db")
    src = LocalFileSourceStore("p", tmp_path / "snap", tmp_path / "l4.db", l4=l4, l3=l3)
    return l3, l4, src


def test_store_persists_row_lines_and_source(tmp_path: Path) -> None:
    async def go() -> None:
        l3, l4, src = await _stores(tmp_path)  # type: ignore[misc]
        rec = make_record()
        digest = await store_turn_record(rec, l3, src)
        assert digest == rec.record_sha256
        row = await l3.fetchone(
            "SELECT record_sha256, prev_record_sha256, byte_length FROM turn_records"
            " WHERE agent_session_id='s1' AND turn_index=1"
        )
        assert row is not None
        assert row[0] == digest and row[1] == ZERO_HASH and row[2] == len(rec.canonical_bytes())
        lines = await l3.fetchall(
            "SELECT line FROM turn_record_lines WHERE agent_session_id='s1' ORDER BY line_no"
        )
        assert "".join(x[0] for x in lines) == rec.canonical_bytes().decode()
        spans = await l3.fetchall("SELECT byte_start, byte_end FROM turn_record_spans ORDER BY byte_start")
        assert [tuple(s) for s in spans] == rec.line_spans()
        got = await src.resolve("turn/s1/1")
        assert got is not None
        assert await src.read_bytes(got.source_id, 0, len(rec.canonical_bytes())) == rec.canonical_bytes()
        await l3.close()
        await l4.close()

    run(go())


def test_store_open_record_rejected(tmp_path: Path) -> None:
    async def go() -> None:
        l3, l4, src = await _stores(tmp_path)  # type: ignore[misc]
        r = TurnRecord("s", 1, "p", "DESKTOP_LANDSCAPE", "t")
        with pytest.raises(TurnRecordError):
            await store_turn_record(r, l3, src)
        await l3.close()
        await l4.close()

    run(go())


def test_stored_record_cannot_be_changed_or_deleted(tmp_path: Path) -> None:
    async def go() -> None:
        l3, l4, src = await _stores(tmp_path)  # type: ignore[misc]
        await store_turn_record(make_record(), l3, src)
        stmts = [
            "UPDATE turn_records SET record_sha256='x' WHERE turn_index=1",
            "UPDATE turn_records SET prev_record_sha256='x' WHERE turn_index=1",
            "UPDATE turn_records SET byte_length=1 WHERE turn_index=1",
            "DELETE FROM turn_records WHERE turn_index=1",
            "UPDATE turn_record_lines SET line='x' WHERE line_no=1",
            "DELETE FROM turn_record_lines WHERE line_no=1",
        ]
        for sql in stmts:
            with pytest.raises((sqlite3.Error, Exception), match="immutable"):
                await l3.execute(sql)
        n = await l3.fetchone("SELECT COUNT(*) FROM turn_record_lines")
        assert n is not None and n[0] == len(make_record().lines)
        await l3.close()
        await l4.close()

    run(go())


def test_duplicate_store_rejected(tmp_path: Path) -> None:
    async def go() -> None:
        l3, l4, src = await _stores(tmp_path)  # type: ignore[misc]
        await store_turn_record(make_record(), l3, src)
        with pytest.raises(Exception):
            await store_turn_record(make_record(), l3, src)
        await l3.close()
        await l4.close()

    run(go())


def test_stored_chain_verifies_and_last_hash_matches_row(tmp_path: Path) -> None:
    async def go() -> None:
        l3, l4, src = await _stores(tmp_path)  # type: ignore[misc]
        recs = chain(3)
        for r in recs:
            await store_turn_record(r, l3, src)
        rows = await l3.fetchall(
            "SELECT group_concat(line, '') FROM (SELECT * FROM turn_record_lines ORDER BY turn_index, line_no)"
            " GROUP BY turn_index ORDER BY turn_index"
        )
        stored = [row[0].encode() for row in rows]
        assert verify_hash_chain(stored)
        hashes = await l3.fetchall("SELECT record_sha256 FROM turn_records ORDER BY turn_index")
        assert [h[0] for h in hashes] == [r.record_sha256 for r in recs]
        await l3.close()
        await l4.close()

    run(go())


def test_stored_record_is_full_text_searchable(tmp_path: Path) -> None:
    async def go() -> None:
        l3, l4, src = await _stores(tmp_path)  # type: ignore[misc]
        r = TurnRecord("s9", 1, "zyxwvuniqueterm please", "DESKTOP_LANDSCAPE", "t")
        r.close()
        await store_turn_record(r, l3, src)
        hits = await src.search("zyxwvuniqueterm")
        assert hits
        await l3.close()
        await l4.close()

    run(go())
