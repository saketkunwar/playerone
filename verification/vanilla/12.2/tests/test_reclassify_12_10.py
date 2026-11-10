"""Conventional tests for Req 12.10: reclassification when a span is added for an open-conflict key.

WHEN a ProvenanceSpan is added for the same (entity_key, claim_predicate) as a pair classified
CONFLICT_DETECTED, every pair for that key is reclassified, and has_unresolved_conflict becomes
false only if no pair remains CONFLICT_DETECTED.

Pure-function tests use ``is_unresolved`` / ``enrich_conflicts``. Store tests use a real L4 store
in a temp directory through ``enrich_with_open_conflicts``.
"""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from datetime import UTC, datetime
from pathlib import Path
from typing import TypeVar
from uuid import uuid4

from capme.csp.models import (
    CSP,
    AuditClaim,
    Earcon,
    EpistemicDerivation,
    EpistemicSummary,
    NodeStatus,
    ProvenanceSpan,
    SpokenProjection,
    TopologyKind,
    TopologyNode,
    VisualTopology,
)
from capme.epistemic.conflicts import (
    KeyResolution,
    enrich_conflicts,
    enrich_with_open_conflicts,
    is_unresolved,
)
from capme.memory.l4 import L4Store

T = TypeVar("T")
NOW = 1_000_000
KEY = ("e", "p")


def run(coro: Awaitable[T]) -> T:
    return asyncio.run(coro)  # type: ignore[arg-type]


def t(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, tz=UTC)


def span(sid: str, value: str | None, vf: int | None, vt: int | None, title: str = "doc",
         key: str = "e", pred: str = "p") -> ProvenanceSpan:
    return ProvenanceSpan(
        span_id=sid, source_title=title, byte_start=0, byte_end=1, entity_key=key,
        claim_predicate=pred, value=value,
        valid_from=None if vf is None else t(vf), valid_to=None if vt is None else t(vt),
    )


def make_csp(spans: list[ProvenanceSpan], claims: list[AuditClaim] | None = None,
             nodes: list[TopologyNode] | None = None, flag: bool = False) -> CSP:
    return CSP(
        epistemic_summary=EpistemicSummary(
            earcon_cue=Earcon.CHIME_VERIFIED,
            dominant_derivation=EpistemicDerivation.DIRECT_EXTRACTION,
            has_unresolved_conflict=flag,
        ),
        spoken_projection=SpokenProjection(bluf_headline="h", voice_options_prompt="v", grammar_triggers=[]),
        csp_version="1.0",
        message_id=uuid4(),
        provenance_ledger=spans,
        audit_claims=claims or [],
        visual_topology=(
            VisualTopology(topology_kind=TopologyKind.CAUSAL_CHAIN, nodes=nodes, edges=[]) if nodes else None
        ),
    )


def claim(cites: list[str]) -> AuditClaim:
    return AuditClaim(statement="s", derivation=EpistemicDerivation.DIRECT_EXTRACTION, cited_span_ids=cites)


def node(nid: str, spans: list[str]) -> TopologyNode:
    return TopologyNode(id=nid, status=NodeStatus.NOMINAL, criticality_weight=0.5,
                        epistemic_type=EpistemicDerivation.DIRECT_EXTRACTION, provenance_span_ids=spans)


# ------------------------------------------------------------------ store helpers

async def open_store(tmp: Path) -> L4Store:
    return await L4Store.open(tmp / "l4.db")


async def seed(store: L4Store, stored: list[tuple[str, ProvenanceSpan]], open_keys: list[tuple[str, str]]) -> None:
    """Insert sources, current provenance records (message_id, span) and open conflict rows."""
    titles = {s.source_title for _, s in stored}
    for title in titles:
        await store.execute(
            "INSERT INTO sources (source_id, title, path, byte_length, registered_at) VALUES (?, ?, ?, ?, ?)",
            (f"sha-{title}", title, f"/x/{title}", 10, 0),
        )
    for msg, s in stored:
        await store.execute(
            "INSERT INTO provenance_spans (message_id, span_id, source_id, source_title, byte_start, byte_end, "
            "entity_key, claim_predicate, value, valid_from_ms, valid_to_ms, recorded_at_ms, tx_from_ms) "
            "VALUES (?, ?, ?, ?, 0, 1, ?, ?, ?, ?, ?, NULL, 1)",
            (msg, s.span_id, f"sha-{s.source_title}", s.source_title, s.entity_key, s.claim_predicate, s.value,
             None if s.valid_from is None else round(s.valid_from.timestamp() * 1000),
             None if s.valid_to is None else round(s.valid_to.timestamp() * 1000)),
        )
    for k in open_keys:
        await store.execute("INSERT INTO open_conflicts (entity_key, claim_predicate, opened_at) VALUES (?, ?, 1)", k)


async def register(store: L4Store, title: str) -> None:
    await store.execute(
        "INSERT OR IGNORE INTO sources (source_id, title, path, byte_length, registered_at) VALUES (?, ?, ?, ?, ?)",
        (f"sha-{title}", title, f"/x/{title}", 10, 0),
    )


async def open_rows(store: L4Store, key: tuple[str, str] = KEY) -> int:
    row = await store.fetchone(
        "SELECT count(*) FROM open_conflicts WHERE entity_key=? AND claim_predicate=? AND closed_at IS NULL", key)
    assert row is not None
    return int(row[0])


async def current_ids(store: L4Store, key: tuple[str, str] = KEY) -> list[str]:
    rows = await store.fetchall(
        "SELECT span_id FROM provenance_spans WHERE entity_key=? AND claim_predicate=? AND tx_to_ms IS NULL "
        "ORDER BY row_id", key)
    return [str(r[0]) for r in rows]


# Base conflict used by many tests: A=x[0,10) and B=y[5,15) overlap with different values.
def base() -> list[tuple[str, ProvenanceSpan]]:
    return [("m1", span("a", "x", 0, 10, title="A")), ("m1", span("b", "y", 5, 15, title="B"))]


# ================================================================== pure functions (no store)

def test_adding_non_conflicting_span_keeps_unresolved() -> None:
    a, b = span("a", "x", 0, 10), span("b", "y", 5, 15)
    c = span("c", "z", 100, 200)
    assert is_unresolved([a, b])
    assert is_unresolved([a, b, c])


def test_removing_conflict_participant_resolves_only_if_no_other_pair_conflicts() -> None:
    a, b, c = span("a", "x", 0, 10), span("b", "y", 5, 15), span("c", "z", 8, 12)
    # three mutual conflicts: replacing b alone leaves a-c in conflict
    b2 = span("b2", "y", 20, 30)
    assert is_unresolved([a, b2, c])
    # replacing both b and c clears every conflicting pair
    c2 = span("c2", "z", 40, 50)
    assert not is_unresolved([a, b2, c2])


def test_new_span_that_creates_additional_conflict_keeps_flag() -> None:
    a, b2 = span("a", "x", 0, 10), span("b2", "y", 10, 15)
    assert not is_unresolved([a, b2])
    assert is_unresolved([a, b2, span("c", "z", 5, 12)])


def test_resolution_via_same_value_is_not_conflict() -> None:
    a, b = span("a", "x", 0, 10), span("b", "x", 5, 15)
    assert not is_unresolved([a, b])


def test_enrich_with_resolution_false_clears_stale_flag() -> None:
    c = make_csp([span("c", "x", 10, 20)], flag=True)
    out = enrich_conflicts(c, resolutions={KEY: KeyResolution(unresolved=False)})
    assert out.epistemic_summary.has_unresolved_conflict is False


def test_enrich_with_unresolved_resolution_sets_flag_and_marks_cited() -> None:
    c = make_csp([span("c", "x", 10, 20)], [claim(["c"])], [node("n", ["c"])])
    out = enrich_conflicts(c, resolutions={KEY: KeyResolution(True, frozenset({"c"}))})
    assert out.epistemic_summary.has_unresolved_conflict is True
    assert out.epistemic_summary.earcon_cue is Earcon.ALERT_CONFLICT
    assert out.audit_claims[0].derivation is EpistemicDerivation.CONFLICT_DETECTED
    assert out.visual_topology is not None
    assert out.visual_topology.nodes[0].status is NodeStatus.CONFLICT
    assert out.visual_topology.nodes[0].epistemic_type is EpistemicDerivation.CONFLICT_DETECTED


def test_unresolved_resolution_without_own_span_ids_still_sets_flag() -> None:
    # a stored conflict between other records remains, though the new CSP's span is not in it
    c = make_csp([span("c", "x", 100, 200)], [claim(["c"])])
    out = enrich_conflicts(c, resolutions={KEY: KeyResolution(True)})
    assert out.epistemic_summary.has_unresolved_conflict is True
    assert out.audit_claims[0].derivation is EpistemicDerivation.DIRECT_EXTRACTION


def test_stored_resolution_overrides_local_conflict_for_that_key_only() -> None:
    # The CSP's own spans for key e/p conflict locally, but the store says resolved (e.g. the
    # conflicting record was superseded). A different key k/p still conflicts locally.
    c = make_csp([
        span("a", "x", 0, 10), span("b", "y", 5, 15),
        span("c", "x", 0, 10, key="k"), span("d", "y", 5, 15, key="k"),
    ])
    out = enrich_conflicts(c, resolutions={KEY: KeyResolution(False)})
    assert out.epistemic_summary.has_unresolved_conflict is True  # key k still conflicts


def test_stored_resolution_resolved_and_no_other_conflict_gives_false() -> None:
    c = make_csp([span("a", "x", 0, 10), span("b", "y", 5, 15)], flag=True)
    out = enrich_conflicts(c, resolutions={KEY: KeyResolution(False)})
    assert out.epistemic_summary.has_unresolved_conflict is False


# ================================================================== L4 store

def test_new_span_that_supersedes_conflicting_record_resolves_and_closes_row(tmp_path: Path) -> None:
    async def go() -> None:
        store = await open_store(tmp_path)
        try:
            await seed(store, base(), [KEY])
            # new message re-reports source B with a value that continues A (meets) -> no overlap
            c = make_csp([span("b2", "y", 10, 15, title="B")], flag=True)
            out = await enrich_with_open_conflicts(store, c, now_ms=NOW)
            assert out.epistemic_summary.has_unresolved_conflict is False
            assert await open_rows(store) == 0
            assert await current_ids(store) == ["a", "b2"]
            row = await store.fetchone("SELECT tx_to_ms FROM provenance_spans WHERE span_id='b'")
            assert row is not None and row[0] == NOW
        finally:
            await store.close()

    run(go())


def test_superseding_with_same_value_resolves(tmp_path: Path) -> None:
    async def go() -> None:
        store = await open_store(tmp_path)
        try:
            await seed(store, base(), [KEY])
            c = make_csp([span("b2", "x", 5, 15, title="B")], flag=True)  # now agrees with A
            out = await enrich_with_open_conflicts(store, c, now_ms=NOW)
            assert out.epistemic_summary.has_unresolved_conflict is False
            assert await open_rows(store) == 0
        finally:
            await store.close()

    run(go())


def test_unrelated_new_span_leaves_conflict_open(tmp_path: Path) -> None:
    async def go() -> None:
        store = await open_store(tmp_path)
        try:
            await seed(store, base(), [KEY])
            await register(store, "C")
            c = make_csp([span("c", "z", 100, 200, title="C")], [claim(["c"])])
            out = await enrich_with_open_conflicts(store, c, now_ms=NOW)
            assert out.epistemic_summary.has_unresolved_conflict is True
            assert out.epistemic_summary.earcon_cue is Earcon.ALERT_CONFLICT
            assert await open_rows(store) == 1
            assert await current_ids(store) == ["a", "b", "c"]
            # the new span is not part of a conflicting pair, so its claim is untouched
            assert out.audit_claims[0].derivation is EpistemicDerivation.DIRECT_EXTRACTION
        finally:
            await store.close()

    run(go())


def test_new_span_still_conflicting_after_supersession_keeps_open(tmp_path: Path) -> None:
    async def go() -> None:
        store = await open_store(tmp_path)
        try:
            await seed(store, base(), [KEY])
            c = make_csp([span("b2", "w", 6, 14, title="B")], [claim(["b2"])], [node("n", ["b2"])])
            out = await enrich_with_open_conflicts(store, c, now_ms=NOW)
            assert out.epistemic_summary.has_unresolved_conflict is True
            assert await open_rows(store) == 1
            assert out.audit_claims[0].derivation is EpistemicDerivation.CONFLICT_DETECTED
            assert out.visual_topology is not None
            assert out.visual_topology.nodes[0].status is NodeStatus.CONFLICT
            assert out.visual_topology.nodes[0].epistemic_type is EpistemicDerivation.CONFLICT_DETECTED
        finally:
            await store.close()

    run(go())


def test_every_pair_reclassified_not_just_pairs_with_new_span(tmp_path: Path) -> None:
    """A-B and A-C conflict. A new span superseding B leaves A-C in conflict, so the flag stays true."""
    async def go() -> None:
        store = await open_store(tmp_path)
        try:
            stored = base() + [("m1", span("c", "z", 8, 12, title="C"))]
            await seed(store, stored, [KEY])
            c = make_csp([span("b2", "y", 20, 30, title="B")], [claim(["b2"])])
            out = await enrich_with_open_conflicts(store, c, now_ms=NOW)
            assert out.epistemic_summary.has_unresolved_conflict is True
            assert out.epistemic_summary.earcon_cue is Earcon.ALERT_CONFLICT
            assert await open_rows(store) == 1
            assert await current_ids(store) == ["a", "c", "b2"]
        finally:
            await store.close()

    run(go())


def test_conflict_between_old_records_remains_flag_but_new_claim_not_marked(tmp_path: Path) -> None:
    async def go() -> None:
        store = await open_store(tmp_path)
        try:
            stored = base() + [("m1", span("c", "z", 8, 12, title="C"))]
            await seed(store, stored, [KEY])
            c = make_csp([span("b2", "y", 20, 30, title="B")], [claim(["b2"])], [node("n", ["b2"])])
            out = await enrich_with_open_conflicts(store, c, now_ms=NOW)
            assert out.audit_claims[0].derivation is EpistemicDerivation.DIRECT_EXTRACTION
            assert out.visual_topology is not None
            assert out.visual_topology.nodes[0].status is NodeStatus.NOMINAL
        finally:
            await store.close()

    run(go())


def test_open_row_closed_only_after_last_conflict_resolved(tmp_path: Path) -> None:
    async def go() -> None:
        store = await open_store(tmp_path)
        try:
            stored = base() + [("m1", span("c", "z", 8, 12, title="C"))]
            await seed(store, stored, [KEY])
            first = make_csp([span("b2", "y", 20, 30, title="B")])
            out1 = await enrich_with_open_conflicts(store, first, now_ms=NOW)
            assert out1.epistemic_summary.has_unresolved_conflict is True
            assert await open_rows(store) == 1
            second = make_csp([span("c2", "z", 40, 50, title="C")], flag=True)
            out2 = await enrich_with_open_conflicts(store, second, now_ms=NOW + 1)
            assert out2.epistemic_summary.has_unresolved_conflict is False
            assert await open_rows(store) == 0
            row = await store.fetchone("SELECT closed_at FROM open_conflicts WHERE entity_key='e'")
            assert row is not None and row[0] == NOW + 1
        finally:
            await store.close()

    run(go())


def test_new_span_added_without_supersession_can_create_new_conflict(tmp_path: Path) -> None:
    """Existing conflict A-B is superseded away by B2, but a different new span D collides with A."""
    async def go() -> None:
        store = await open_store(tmp_path)
        try:
            await seed(store, base(), [KEY])
            await register(store, "D")
            c = make_csp([span("b2", "y", 10, 15, title="B"), span("d", "q", 2, 4, title="D")],
                         [claim(["d"])])
            out = await enrich_with_open_conflicts(store, c, now_ms=NOW)
            assert out.epistemic_summary.has_unresolved_conflict is True
            assert out.audit_claims[0].derivation is EpistemicDerivation.CONFLICT_DETECTED
            assert await open_rows(store) == 1
        finally:
            await store.close()

    run(go())


def test_csp_without_open_conflict_key_does_not_touch_store(tmp_path: Path) -> None:
    async def go() -> None:
        store = await open_store(tmp_path)
        try:
            stored = [("m1", span("a", "x", 0, 10, title="A")), ("m1", span("b", "x", 5, 15, title="B"))]
            await seed(store, stored, [])
            c = make_csp([span("b2", "y", 5, 15, title="B")])
            out = await enrich_with_open_conflicts(store, c, now_ms=NOW)
            assert out.epistemic_summary.has_unresolved_conflict is False
            assert await current_ids(store) == ["a", "b"]
            row = await store.fetchone("SELECT count(*) FROM provenance_spans WHERE tx_to_ms IS NOT NULL")
            assert row is not None and row[0] == 0
        finally:
            await store.close()

    run(go())


def test_only_the_csps_key_is_reclassified(tmp_path: Path) -> None:
    async def go() -> None:
        store = await open_store(tmp_path)
        try:
            other = [("m1", span("k1", "x", 0, 10, title="A", key="k")),
                     ("m1", span("k2", "y", 5, 15, title="B", key="k"))]
            await seed(store, base() + other, [KEY, ("k", "p")])
            c = make_csp([span("b2", "y", 10, 15, title="B")], flag=True)
            out = await enrich_with_open_conflicts(store, c, now_ms=NOW)
            assert out.epistemic_summary.has_unresolved_conflict is False
            assert await open_rows(store, KEY) == 0
            assert await open_rows(store, ("k", "p")) == 1
            assert await current_ids(store, ("k", "p")) == ["k1", "k2"]
        finally:
            await store.close()

    run(go())


def test_csp_with_two_keys_one_resolved_one_not(tmp_path: Path) -> None:
    async def go() -> None:
        store = await open_store(tmp_path)
        try:
            other = [("m1", span("k1", "x", 0, 10, title="A", key="k")),
                     ("m1", span("k2", "y", 5, 15, title="B", key="k"))]
            await seed(store, base() + other, [KEY, ("k", "p")])
            c = make_csp([span("b2", "y", 10, 15, title="B"), span("k3", "y", 6, 9, title="B", key="k")],
                         [claim(["b2"]), claim(["k3"])])
            out = await enrich_with_open_conflicts(store, c, now_ms=NOW)
            assert out.epistemic_summary.has_unresolved_conflict is True
            assert await open_rows(store, KEY) == 0
            assert await open_rows(store, ("k", "p")) == 1
            assert out.audit_claims[0].derivation is EpistemicDerivation.DIRECT_EXTRACTION
        finally:
            await store.close()

    run(go())


def test_closed_conflict_row_is_not_reopened_or_reclassified(tmp_path: Path) -> None:
    async def go() -> None:
        store = await open_store(tmp_path)
        try:
            await seed(store, base(), [])
            await store.execute("INSERT INTO open_conflicts VALUES ('e','p',1,2)")
            c = make_csp([span("b2", "y", 10, 15, title="B")])
            out = await enrich_with_open_conflicts(store, c, now_ms=NOW)
            assert out.epistemic_summary.has_unresolved_conflict is False
            assert await current_ids(store) == ["a", "b"]  # store untouched for a closed key
        finally:
            await store.close()

    run(go())


def test_result_input_csp_not_mutated(tmp_path: Path) -> None:
    async def go() -> None:
        store = await open_store(tmp_path)
        try:
            await seed(store, base(), [KEY])
            c = make_csp([span("b2", "w", 6, 14, title="B")], [claim(["b2"])], [node("n", ["b2"])])
            before = c.model_dump()
            out = await enrich_with_open_conflicts(store, c, now_ms=NOW)
            assert c.model_dump() == before
            assert out is not c
        finally:
            await store.close()

    run(go())


def test_open_ended_stored_record_reclassified_with_infinite_bounds(tmp_path: Path) -> None:
    """Stored NULL valid_from/valid_to are -inf/+inf; a new bounded span inside it conflicts."""
    async def go() -> None:
        store = await open_store(tmp_path)
        try:
            stored = [("m1", span("a", "x", None, None, title="A")), ("m1", span("b", "y", 5, 15, title="B"))]
            await seed(store, stored, [KEY])
            c = make_csp([span("b2", "z", 6, 7, title="B")])  # inside A's unbounded interval
            out = await enrich_with_open_conflicts(store, c, now_ms=NOW)
            assert out.epistemic_summary.has_unresolved_conflict is True
            assert await open_rows(store) == 1
        finally:
            await store.close()

    run(go())


def test_new_span_after_unbounded_start_record_resolves_when_disjoint(tmp_path: Path) -> None:
    async def go() -> None:
        store = await open_store(tmp_path)
        try:
            stored = [("m1", span("a", "x", None, 10, title="A")), ("m1", span("b", "y", 5, 15, title="B"))]
            await seed(store, stored, [KEY])
            c = make_csp([span("b2", "y", 20, None, title="B")], flag=True)
            out = await enrich_with_open_conflicts(store, c, now_ms=NOW)
            assert out.epistemic_summary.has_unresolved_conflict is False
            assert await open_rows(store) == 0
        finally:
            await store.close()

    run(go())
