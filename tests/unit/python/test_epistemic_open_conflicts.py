"""Task 12.2: Req 12.10, reclassification of a key against stored L4 records."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypeVar
from uuid import uuid4

import pytest

from capme.csp.models import CSP, NodeStatus, ProvenanceSpan
from capme.epistemic.conflicts import enrich_with_open_conflicts
from capme.memory.l4 import L4Store
from capme.memory.sqlite import MemoryStoreError

T = TypeVar("T")
KEY = ("e", "p")
NOW = 5_000_000


def run(coro: Awaitable[T]) -> T:
    return asyncio.run(coro)  # type: ignore[arg-type]


def _ms(year: int | None) -> int | None:
    return None if year is None else int(datetime(year, 1, 1, tzinfo=UTC).timestamp() * 1000)


def _span(sid: str, title: str, value: str, f: int | None, t: int | None) -> ProvenanceSpan:
    d = lambda y: None if y is None else datetime(y, 1, 1, tzinfo=UTC)  # noqa: E731
    return ProvenanceSpan(
        span_id=sid, source_title=title, byte_start=0, byte_end=1, entity_key="e",
        claim_predicate="p", value=value, valid_from=d(f), valid_to=d(t),
    )


def _csp(spans: list[ProvenanceSpan], *, flag: bool = False) -> CSP:
    return CSP.model_validate(
        {
            "epistemic_summary": {"earcon_cue": "CHIME_VERIFIED", "dominant_derivation": "DIRECT_EXTRACTION",
                                  "has_unresolved_conflict": flag},
            "spoken_projection": {"bluf_headline": "h", "voice_options_prompt": "v", "grammar_triggers": []},
            "csp_version": "1", "message_id": str(uuid4()),
            "provenance_ledger": [s.model_dump(mode="json") for s in spans],
            "audit_claims": [
                {"statement": "x", "derivation": "DIRECT_EXTRACTION", "cited_span_ids": [s.span_id]}
                for s in spans
            ],
            "visual_topology": {
                "topology_kind": "TEMPORAL_TIMELINE",
                "nodes": [
                    {"id": "n" + s.span_id, "status": "NOMINAL", "criticality_weight": 0.5,
                     "epistemic_type": "DIRECT_EXTRACTION", "provenance_span_ids": [s.span_id]}
                    for s in spans
                ],
                "edges": [],
            },
        }
    )


async def _store(tmp_path: Path, *, open_conflict: bool = True) -> L4Store:
    store = await L4Store.open(tmp_path / "l4.db")
    await store.executemany(
        "INSERT INTO source_snapshots VALUES (?, 1, 'TEXT', 0)", [(f"id-{t}",) for t in ("s", "t", "u")]
    )
    await store.executemany(
        "INSERT INTO source_titles VALUES ('p', ?, ?, ?, 0, NULL)",
        [(t, f"id-{t}", f"/{t}") for t in ("s", "t", "u")],
    )
    old = [("m0", "r1", "s", "x", 2000, 2002), ("m0", "r2", "t", "y", 2001, 2003)]
    await store.executemany(
        "INSERT INTO provenance_spans (message_id, span_id, source_id, source_title, byte_start, "
        "byte_end, entity_key, claim_predicate, value, valid_from_ms, valid_to_ms, tx_from_ms) "
        "VALUES (?, ?, ?, ?, 0, 1, 'e', 'p', ?, ?, ?, 1)",
        [(m, sid, f"id-{t}", t, v, _ms(f), _ms(to)) for m, sid, t, v, f, to in old],
    )
    if open_conflict:
        await store.execute("INSERT INTO open_conflicts VALUES ('e', 'p', 1, NULL)")
    return store


async def _state(store: L4Store) -> tuple[list[tuple[Any, ...]], list[tuple[Any, ...]]]:
    spans = await store.fetchall(
        "SELECT span_id, tx_to_ms FROM provenance_spans WHERE message_id != 'm0' ORDER BY row_id"
    )
    old = await store.fetchall(
        "SELECT span_id, tx_to_ms FROM provenance_spans WHERE message_id = 'm0' ORDER BY row_id"
    )
    return old, spans


def test_conflict_remains_when_new_span_also_conflicts(tmp_path: Path) -> None:
    async def go() -> None:
        store = await _store(tmp_path)
        try:
            out = await enrich_with_open_conflicts(
                store, _csp([_span("a", "u", "z", 2001, 2002)]), now_ms=NOW
            )
            assert out.epistemic_summary.has_unresolved_conflict
            assert out.epistemic_summary.earcon_cue.name == "ALERT_CONFLICT"
            assert out.audit_claims[0].derivation.name == "CONFLICT_DETECTED"
            assert out.visual_topology.nodes[0].status is NodeStatus.CONFLICT  # type: ignore[union-attr]
            closed = await store.fetchone("SELECT closed_at FROM open_conflicts")
            assert closed == (None,)
            _, new = await _state(store)
            assert new == [("a", None)]
        finally:
            await store.close()

    run(go())


def test_supersession_resolves_conflict_and_closes_row(tmp_path: Path) -> None:
    async def go() -> None:
        store = await _store(tmp_path)
        try:
            # The new span from source "t" supersedes r2 and agrees with r1.
            csp = _csp([_span("a", "t", "x", 2001, 2003)], flag=True)
            out = await enrich_with_open_conflicts(store, csp, now_ms=NOW)
            assert not out.epistemic_summary.has_unresolved_conflict
            assert out.audit_claims[0].derivation.name == "DIRECT_EXTRACTION"
            assert out.visual_topology.nodes[0].status is NodeStatus.NOMINAL  # type: ignore[union-attr]
            old, new = await _state(store)
            assert old == [("r1", None), ("r2", NOW)]
            assert new == [("a", None)]
            assert await store.fetchone("SELECT closed_at FROM open_conflicts") == (NOW,)
        finally:
            await store.close()

    run(go())


def test_stored_conflict_between_old_records_keeps_flag_true(tmp_path: Path) -> None:
    async def go() -> None:
        store = await _store(tmp_path)
        try:
            out = await enrich_with_open_conflicts(
                store, _csp([_span("a", "u", "x", 2010, 2011)]), now_ms=NOW
            )
            assert out.epistemic_summary.has_unresolved_conflict
            assert out.epistemic_summary.earcon_cue.name == "ALERT_CONFLICT"
            assert out.audit_claims[0].derivation.name == "DIRECT_EXTRACTION"  # span a is not in a conflict
            assert await store.fetchone("SELECT closed_at FROM open_conflicts") == (None,)
        finally:
            await store.close()

    run(go())


def test_new_conflict_free_span_leaves_other_keys_flag(tmp_path: Path) -> None:
    async def go() -> None:
        store = await _store(tmp_path)
        try:
            other = _span("b", "u", "q", 2000, 2002).model_copy(update={"entity_key": "f"})
            other2 = _span("c", "u", "r", 2001, 2003).model_copy(update={"entity_key": "f"})
            csp = _csp([_span("a", "t", "x", 2001, 2003), other, other2])
            out = await enrich_with_open_conflicts(store, csp, now_ms=NOW)
            # Key (e, p) resolved, but key (f, p) conflicts within the CSP.
            assert out.epistemic_summary.has_unresolved_conflict
            assert [c.derivation.name for c in out.audit_claims] == [
                "DIRECT_EXTRACTION", "CONFLICT_DETECTED", "CONFLICT_DETECTED",
            ]
            assert await store.fetchone("SELECT closed_at FROM open_conflicts") == (NOW,)
        finally:
            await store.close()

    run(go())


def test_no_open_conflict_changes_nothing_in_store(tmp_path: Path) -> None:
    async def go() -> None:
        store = await _store(tmp_path, open_conflict=False)
        try:
            out = await enrich_with_open_conflicts(
                store, _csp([_span("a", "t", "x", 2001, 2003)]), now_ms=NOW
            )
            assert not out.epistemic_summary.has_unresolved_conflict
            old, new = await _state(store)
            assert old == [("r1", None), ("r2", None)]
            assert new == []
        finally:
            await store.close()

    run(go())


def test_repeat_call_for_same_message_is_stable(tmp_path: Path) -> None:
    async def go() -> None:
        store = await _store(tmp_path)
        try:
            csp = _csp([_span("a", "u", "z", 2001, 2002)])
            first = await enrich_with_open_conflicts(store, csp, now_ms=NOW)
            second = await enrich_with_open_conflicts(store, csp, now_ms=NOW + 1)
            assert first == second
            old, new = await _state(store)
            assert old == [("r1", None), ("r2", None)]
            assert new == [("a", None)]
        finally:
            await store.close()

    run(go())


def test_unregistered_source_rolls_back(tmp_path: Path) -> None:
    async def go() -> None:
        store = await _store(tmp_path)
        try:
            with pytest.raises(MemoryStoreError):
                await enrich_with_open_conflicts(
                    store, _csp([_span("a", "unknown", "x", 2001, 2003)]), now_ms=NOW
                )
            old, new = await _state(store)
            assert old == [("r1", None), ("r2", None)]
            assert new == []
        finally:
            await store.close()

    run(go())
