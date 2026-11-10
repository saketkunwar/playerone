from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from capme.csp.models import CSP, EdgeKind, NodeStatus, ProvenanceSpan
from capme.epistemic.allen import COMP, AllenRelation, Interval, PairClass, classify_pair, relation
from capme.epistemic.conflicts import enrich_conflicts, is_unresolved

R = AllenRelation


def _span(sid: str, value: str, f: int | None, t: int | None) -> ProvenanceSpan:
    d = lambda y: None if y is None else datetime(y, 1, 1, tzinfo=UTC)  # noqa: E731
    return ProvenanceSpan(
        span_id=sid, source_title="s", byte_start=0, byte_end=1,
        entity_key="e", claim_predicate="p", value=value, valid_from=d(f), valid_to=d(t),
    )


def _csp(spans: list[ProvenanceSpan]) -> CSP:
    return CSP.model_validate(
        {
            "epistemic_summary": {"earcon_cue": "CHIME_VERIFIED", "dominant_derivation": "DIRECT_EXTRACTION",
                                  "has_unresolved_conflict": False},
            "spoken_projection": {"bluf_headline": "h", "voice_options_prompt": "v", "grammar_triggers": []},
            "csp_version": "1", "message_id": str(uuid4()),
            "provenance_ledger": [s.model_dump(mode="json") for s in spans],
            "audit_claims": [{"statement": "x", "derivation": "DIRECT_EXTRACTION", "cited_span_ids": ["a"]}],
            "visual_topology": {
                "topology_kind": "TEMPORAL_TIMELINE",
                "nodes": [
                    {"id": "na", "status": "NOMINAL", "criticality_weight": 0.5,
                     "epistemic_type": "DIRECT_EXTRACTION", "provenance_span_ids": ["a"]},
                    {"id": "nb", "status": "NOMINAL", "criticality_weight": 0.5,
                     "epistemic_type": "DIRECT_EXTRACTION", "provenance_span_ids": ["b"]},
                ],
                "edges": [],
            },
        }
    )


def test_known_composition_entries() -> None:
    assert COMP[R.OVERLAPS, R.OVERLAPS] == {R.BEFORE, R.MEETS, R.OVERLAPS}
    assert COMP[R.DURING, R.CONTAINS] == frozenset(R)


def test_infinite_bounds_share_start() -> None:
    inf = float("inf")
    assert relation(Interval(-inf, 1.0), Interval(-inf, 2.0)) is R.STARTS


def test_classify_same_value_consistent() -> None:
    assert classify_pair(_span("a", "x", 2000, 2002), _span("b", "x", 2001, 2003)) is PairClass.CONSISTENT


def test_enrich_conflict() -> None:
    out = enrich_conflicts(_csp([_span("a", "x", 2000, 2002), _span("b", "y", 2001, 2003)]))
    assert out.epistemic_summary.has_unresolved_conflict
    assert out.epistemic_summary.earcon_cue.name == "ALERT_CONFLICT"
    assert out.audit_claims[0].derivation.name == "CONFLICT_DETECTED"
    assert all(n.status is NodeStatus.CONFLICT for n in out.visual_topology.nodes)  # type: ignore[union-attr]
    assert out.visual_topology.edges == []  # type: ignore[union-attr]


def test_enrich_temporal_evolution_adds_precedes_once() -> None:
    csp = _csp([_span("b", "y", 2005, 2006), _span("a", "x", 2000, 2002)])
    out = enrich_conflicts(enrich_conflicts(csp))
    edges = out.visual_topology.edges  # type: ignore[union-attr]
    assert [(e.source, e.target, e.kind) for e in edges] == [("na", "nb", EdgeKind.PRECEDES)]
    assert not out.epistemic_summary.has_unresolved_conflict


def test_reclassification_resolves_when_no_conflict_remains() -> None:
    spans = [_span("a", "x", 2000, 2002), _span("b", "y", 2001, 2003)]
    assert is_unresolved(spans)
    assert not is_unresolved([spans[0], _span("c", "y", 2005, 2006)])
