"""Conflict classification over a CSP's provenance ledger (Req 12.1, 12.4 to 12.7, 12.9, 12.10)."""

from __future__ import annotations

import copy
import time
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from itertools import combinations
from typing import Any

from capme.csp.models import (
    CSP,
    Earcon,
    EdgeKind,
    EpistemicDerivation,
    NodeStatus,
    ProvenanceSpan,
    TopologyEdge,
)
from capme.epistemic.allen import (
    Interval,
    PairClass,
    classify_intervals,
    classify_pair,
    interval_of,
    relation,
)
from capme.memory.l4 import L4Store
from capme.memory.sqlite import MemoryStoreError

__all__ = [
    "KeyResolution",
    "classified_pairs",
    "conflicting_span_ids",
    "enrich_conflicts",
    "enrich_with_open_conflicts",
    "mark_claim_conflict",
    "is_unresolved",
]

Key = tuple[str, str]

_Pair = tuple[ProvenanceSpan, ProvenanceSpan, PairClass]


def classified_pairs(spans: Iterable[ProvenanceSpan]) -> list[_Pair]:
    """Classify every pair of spans sharing (entity_key, claim_predicate)."""
    groups: dict[tuple[str, str], list[ProvenanceSpan]] = defaultdict(list)
    for s in spans:
        if s.entity_key is not None and s.claim_predicate is not None:
            groups[s.entity_key, s.claim_predicate].append(s)
    return [(a, b, classify_pair(a, b)) for g in groups.values() for a, b in combinations(g, 2)]


def conflicting_span_ids(spans: Iterable[ProvenanceSpan]) -> set[str]:
    return {
        sid
        for a, b, c in classified_pairs(spans)
        if c is PairClass.CONFLICT_DETECTED
        for sid in (a.span_id, b.span_id)
    }


def is_unresolved(spans: Sequence[ProvenanceSpan]) -> bool:
    """Req 12.10: true only while some pair remains CONFLICT_DETECTED."""
    return any(c is PairClass.CONFLICT_DETECTED for _, _, c in classified_pairs(spans))


@dataclass(frozen=True)
class KeyResolution:
    """Outcome of reclassifying one key against stored L4 records (Req 12.10).

    ``unresolved`` is true while any pair of current records is CONFLICT_DETECTED, even a pair
    that does not involve this CSP. ``span_ids`` are the CSP's own spans inside such a pair.
    """

    unresolved: bool
    span_ids: frozenset[str] = frozenset()


def mark_claim_conflict(claim: Any) -> Any:
    """Copy of ``claim`` with derivation CONFLICT_DETECTED (Req 8.5: a fact contradiction).

    This is the only place the Presenter's fact check assigns CONFLICT_DETECTED.
    """
    if hasattr(claim, "model_copy"):
        return claim.model_copy(update={"derivation": EpistemicDerivation.CONFLICT_DETECTED})
    clone = copy.copy(claim)
    clone.derivation = EpistemicDerivation.CONFLICT_DETECTED
    return clone


def enrich_conflicts(csp: CSP, *, resolutions: Mapping[Key, KeyResolution] | None = None) -> CSP:
    """Return a copy of ``csp`` with conflicts marked and ``precedes`` edges added.

    For a key in ``resolutions`` the stored reclassification replaces the CSP-local conflict
    result for that key. When it leaves no conflict anywhere, ``has_unresolved_conflict`` is set
    false (Req 12.10).
    """
    resolutions = resolutions or {}
    out = csp.model_copy(deep=True)
    pairs = classified_pairs(out.provenance_ledger)
    conflict_ids = {
        sid
        for a, b, c in pairs
        if c is PairClass.CONFLICT_DETECTED and (a.entity_key, a.claim_predicate) not in resolutions
        for sid in (a.span_id, b.span_id)
    }
    unresolved = bool(conflict_ids)
    for res in resolutions.values():
        conflict_ids |= res.span_ids
        unresolved = unresolved or res.unresolved
    topo = out.visual_topology

    if unresolved:
        for claim in out.audit_claims:
            if conflict_ids & set(claim.cited_span_ids):
                claim.derivation = EpistemicDerivation.CONFLICT_DETECTED
        if topo is not None:
            for node in topo.nodes:
                if conflict_ids & set(node.provenance_span_ids):
                    node.epistemic_type = EpistemicDerivation.CONFLICT_DETECTED
                    node.status = NodeStatus.CONFLICT
        out.epistemic_summary.has_unresolved_conflict = True
        out.epistemic_summary.earcon_cue = Earcon.ALERT_CONFLICT
    elif resolutions:
        out.epistemic_summary.has_unresolved_conflict = False

    if topo is not None:
        existing = {(e.source, e.target, e.kind) for e in topo.edges}
        for a, b, c in pairs:
            if c is not PairClass.TEMPORAL_EVOLUTION:
                continue
            earlier, later = (a, b) if relation(interval_of(a), interval_of(b)).value in ("<", "m") else (b, a)
            for src in topo.nodes:
                if earlier.span_id not in src.provenance_span_ids:
                    continue
                for dst in topo.nodes:
                    if dst.id == src.id or later.span_id not in dst.provenance_span_ids:
                        continue
                    key = (src.id, dst.id, EdgeKind.PRECEDES)
                    if key not in existing:
                        existing.add(key)
                        topo.edges.append(
                            TopologyEdge(source=src.id, target=dst.id, weight=1.0, kind=EdgeKind.PRECEDES)
                        )
    return out


def _bound(ms: int | None, absent: float) -> float:
    return absent if ms is None else float(ms)


def _ms(moment: datetime | None) -> int | None:
    return None if moment is None else round(moment.timestamp() * 1000)


async def enrich_with_open_conflicts(store: L4Store, csp: CSP, *, now_ms: int | None = None) -> CSP:
    """Req 12.10: reclassify every pair for each open-conflict key the CSP carries a span for.

    For each (entity_key, claim_predicate) of the CSP with an open row in ``open_conflicts``,
    inside one write transaction:

    1. a new span with the same ``source_title`` as a current record (another message) sets that
       record's ``tx_to_ms`` to ``now_ms``, and the CSP's spans are stored as current records;
    2. every pair among the current records (``tx_to_ms IS NULL``) is reclassified;
    3. if no pair is CONFLICT_DETECTED, the open row is closed (``closed_at``); otherwise it stays.

    The returned CSP is enriched as in ``enrich_conflicts`` with the stored result substituted
    for those keys, so ``has_unresolved_conflict`` is false only if no pair remains in conflict.
    A CSP with no open-conflict key is enriched locally and the store is not changed.
    """
    now = int(time.time() * 1000) if now_ms is None else now_ms
    message_id = str(csp.message_id)
    by_key: dict[Key, list[ProvenanceSpan]] = defaultdict(list)
    for span in csp.provenance_ledger:
        if span.entity_key is not None and span.claim_predicate is not None:
            by_key[span.entity_key, span.claim_predicate].append(span)

    resolutions: dict[Key, KeyResolution] = {}
    if by_key:
        async with store.write() as conn:
            for key, spans in by_key.items():
                async with conn.execute(
                    "SELECT 1 FROM open_conflicts WHERE entity_key = ? AND claim_predicate = ? "
                    "AND closed_at IS NULL",
                    key,
                ) as cur:
                    if await cur.fetchone() is None:
                        continue
                for title in {s.source_title for s in spans}:
                    await conn.execute(
                        "UPDATE provenance_spans SET tx_to_ms = ? WHERE entity_key = ? "
                        "AND claim_predicate = ? AND source_title = ? AND tx_to_ms IS NULL "
                        "AND message_id != ?",
                        (now, *key, title, message_id),
                    )
                for span in spans:
                    async with conn.execute(
                        "SELECT source_id FROM source_titles WHERE title = ? AND to_ms IS NULL", (span.source_title,)
                    ) as cur:
                        source = await cur.fetchone()
                    if source is None:
                        raise MemoryStoreError(f"source not registered: {span.source_title}")
                    await conn.execute(
                        "INSERT OR IGNORE INTO provenance_spans (message_id, span_id, source_id, "
                        "source_title, byte_start, byte_end, entity_key, claim_predicate, value, "
                        "valid_from_ms, valid_to_ms, recorded_at_ms, tx_from_ms) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            message_id, span.span_id, source[0], span.source_title,
                            span.byte_start, span.byte_end, *key, span.value,
                            _ms(span.valid_from), _ms(span.valid_to), _ms(span.recorded_at), now,
                        ),
                    )
                async with conn.execute(
                    "SELECT message_id, span_id, value, valid_from_ms, valid_to_ms "
                    "FROM provenance_spans WHERE entity_key = ? AND claim_predicate = ? "
                    "AND tx_to_ms IS NULL ORDER BY row_id",
                    key,
                ) as cur:
                    records = list(await cur.fetchall())
                inf = float("inf")
                intervals = [
                    Interval(_bound(r[3], -inf), _bound(r[4], inf)) for r in records
                ]
                mine: set[str] = set()
                unresolved = False
                for i, j in combinations(range(len(records)), 2):
                    cls = classify_intervals(
                        records[i][2], intervals[i], records[j][2], intervals[j]
                    )
                    if cls is PairClass.CONFLICT_DETECTED:
                        unresolved = True
                        mine.update(
                            str(records[n][1]) for n in (i, j) if records[n][0] == message_id
                        )
                if not unresolved:
                    await conn.execute(
                        "UPDATE open_conflicts SET closed_at = ? WHERE entity_key = ? "
                        "AND claim_predicate = ? AND closed_at IS NULL",
                        (now, *key),
                    )
                resolutions[key] = KeyResolution(unresolved, frozenset(mine))
    return enrich_conflicts(csp, resolutions=resolutions)
