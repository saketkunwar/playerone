"""Conventional tests for task 12.2: Allen_Verifier and conflict classification (Req 12.1 to 12.10)."""
from __future__ import annotations

import time
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from capme.csp.models import (
    CSP,
    AuditClaim,
    Earcon,
    EdgeKind,
    EpistemicDerivation,
    EpistemicSummary,
    NodeStatus,
    ProvenanceSpan,
    SpokenProjection,
    TopologyEdge,
    TopologyKind,
    TopologyNode,
    VisualTopology,
)
from capme.epistemic.allen import (
    COMP,
    OVERLAP,
    SEQUENTIAL,
    AllenRelation as R,
    Interval,
    PairClass,
    classify_pair,
    compose,
    converse,
    interval_of,
    relation,
)
from capme.epistemic.conflicts import (
    classified_pairs,
    conflicting_span_ids,
    enrich_conflicts,
    is_unresolved,
)

INF = float("inf")


def iv(a: float, b: float) -> Interval:
    return Interval(a, b)


def t(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, tz=UTC)


def span(sid: str, value: str | None, vf: int | None = None, vt: int | None = None,
         key: str | None = "e", pred: str | None = "p") -> ProvenanceSpan:
    return ProvenanceSpan(
        span_id=sid, source_title="doc", byte_start=0, byte_end=1, entity_key=key,
        claim_predicate=pred, value=value,
        valid_from=None if vf is None else t(vf), valid_to=None if vt is None else t(vt),
    )


# ---------------------------------------------------------------- relation (Req 12.1, 12.2)

CASES = [
    (iv(0, 1), iv(2, 3), R.BEFORE),
    (iv(2, 3), iv(0, 1), R.AFTER),
    (iv(0, 2), iv(2, 3), R.MEETS),
    (iv(2, 3), iv(0, 2), R.MET_BY),
    (iv(0, 2), iv(1, 3), R.OVERLAPS),
    (iv(1, 3), iv(0, 2), R.OVERLAPPED_BY),
    (iv(0, 1), iv(0, 3), R.STARTS),
    (iv(0, 3), iv(0, 1), R.STARTED_BY),
    (iv(1, 2), iv(0, 3), R.DURING),
    (iv(0, 3), iv(1, 2), R.CONTAINS),
    (iv(2, 3), iv(0, 3), R.FINISHES),
    (iv(0, 3), iv(2, 3), R.FINISHED_BY),
    (iv(0, 3), iv(0, 3), R.EQUALS),
]


@pytest.mark.parametrize("a,b,expected", CASES)
def test_relation_all_thirteen(a: Interval, b: Interval, expected: R) -> None:
    assert relation(a, b) == expected


def test_thirteen_distinct_relations_covered() -> None:
    assert {c[2] for c in CASES} == set(R)
    assert len(R) == 13


@pytest.mark.parametrize("a,b,expected", CASES)
def test_converse_symmetry(a: Interval, b: Interval, expected: R) -> None:
    assert relation(b, a) == converse(expected)


def test_converse_is_involution() -> None:
    for r in R:
        assert converse(converse(r)) == r
    assert converse(R.EQUALS) == R.EQUALS


def test_relation_symbols() -> None:
    assert {r.value for r in R} == {"<", ">", "m", "mi", "o", "oi", "s", "si", "d", "di", "f", "fi", "="}


def test_overlap_and_sequential_sets() -> None:
    assert OVERLAP == {R.OVERLAPS, R.OVERLAPPED_BY, R.STARTS, R.STARTED_BY, R.DURING, R.CONTAINS,
                       R.FINISHES, R.FINISHED_BY, R.EQUALS}
    assert SEQUENTIAL == {R.BEFORE, R.AFTER, R.MEETS, R.MET_BY}
    assert not (OVERLAP & SEQUENTIAL)
    assert OVERLAP | SEQUENTIAL == set(R)


def test_exhaustive_grid_unique_relation_and_converse() -> None:
    ivs = [iv(s, e) for s in range(-1, 5) for e in range(s + 1, 6)]
    ivs += [iv(-INF, e) for e in range(5)] + [iv(s, INF) for s in range(5)] + [iv(-INF, INF)]
    for a in ivs:
        for b in ivs:
            r = relation(a, b)
            assert isinstance(r, R)
            assert relation(b, a) == converse(r)


def test_infinite_bounds() -> None:
    assert relation(iv(-INF, INF), iv(-INF, INF)) == R.EQUALS
    assert relation(iv(-INF, 5), iv(-INF, 9)) == R.STARTS
    assert relation(iv(-INF, 9), iv(-INF, 5)) == R.STARTED_BY
    assert relation(iv(3, INF), iv(5, INF)) == R.FINISHED_BY
    assert relation(iv(5, INF), iv(3, INF)) == R.FINISHES
    assert relation(iv(-INF, INF), iv(0, 1)) == R.CONTAINS
    assert relation(iv(0, 1), iv(-INF, INF)) == R.DURING
    assert relation(iv(-INF, 0), iv(1, INF)) == R.BEFORE
    assert relation(iv(-INF, 1), iv(1, INF)) == R.MEETS


# ---------------------------------------------------------------- interval_of (Req 12.2)

def test_interval_of_absent_bounds() -> None:
    assert interval_of(span("a", "x")) == Interval(-INF, INF)
    assert interval_of(span("a", "x", vf=1000)) == Interval(1000.0, INF)
    assert interval_of(span("a", "x", vt=2000)) == Interval(-INF, 2000.0)
    assert interval_of(span("a", "x", vf=1000, vt=2000)) == Interval(1000.0, 2000.0)


# ---------------------------------------------------------------- composition

def test_comp_has_169_entries() -> None:
    assert len(COMP) == 169
    assert set(COMP) == {(a, b) for a in R for b in R}
    assert all(COMP[k] for k in COMP)


def test_comp_known_entries() -> None:
    assert COMP[R.OVERLAPS, R.OVERLAPS] == {R.BEFORE, R.MEETS, R.OVERLAPS}
    assert COMP[R.DURING, R.CONTAINS] == frozenset(R)
    assert COMP[R.BEFORE, R.BEFORE] == {R.BEFORE}
    assert COMP[R.BEFORE, R.AFTER] == frozenset(R)
    assert COMP[R.MEETS, R.MEETS] == {R.BEFORE}


def test_comp_equals_is_identity() -> None:
    for r in R:
        assert COMP[R.EQUALS, r] == {r}
        assert COMP[r, R.EQUALS] == {r}


def test_comp_soundness_on_grid() -> None:
    ivs = [iv(s, e) for s in range(0, 7) for e in range(s + 1, 8)]
    for a in ivs[::2]:
        for b in ivs[1::3]:
            for c in ivs[::3]:
                assert relation(a, c) in COMP[relation(a, b), relation(b, c)]


def test_compose_union_of_pairs() -> None:
    got = compose(frozenset({R.BEFORE, R.MEETS}), frozenset({R.BEFORE}))
    assert got == COMP[R.BEFORE, R.BEFORE] | COMP[R.MEETS, R.BEFORE]
    assert compose(frozenset(), frozenset({R.BEFORE})) == frozenset()


# ---------------------------------------------------------------- classify_pair (Req 12.4 to 12.7)

def test_same_value_is_consistent_even_when_overlapping() -> None:
    assert classify_pair(span("a", "x", 0, 10), span("b", "x", 5, 15)) is PairClass.CONSISTENT


def test_same_value_none_is_consistent() -> None:
    assert classify_pair(span("a", None), span("b", None)) is PairClass.CONSISTENT


def test_different_value_overlap_is_conflict() -> None:
    assert classify_pair(span("a", "x", 0, 10), span("b", "y", 5, 15)) is PairClass.CONFLICT_DETECTED


def test_different_value_sequential_is_temporal_evolution() -> None:
    assert classify_pair(span("a", "x", 0, 5), span("b", "y", 10, 15)) is PairClass.TEMPORAL_EVOLUTION


def test_meets_is_temporal_evolution() -> None:
    assert classify_pair(span("a", "x", 0, 5), span("b", "y", 5, 15)) is PairClass.TEMPORAL_EVOLUTION
    assert classify_pair(span("b", "y", 5, 15), span("a", "x", 0, 5)) is PairClass.TEMPORAL_EVOLUTION


def test_both_unbounded_different_values_conflict() -> None:
    assert classify_pair(span("a", "x"), span("b", "y")) is PairClass.CONFLICT_DETECTED


def test_open_ended_overlaps_conflict() -> None:
    assert classify_pair(span("a", "x", vt=10), span("b", "y", vf=5)) is PairClass.CONFLICT_DETECTED
    assert classify_pair(span("a", "x", vt=5), span("b", "y", vf=10)) is PairClass.TEMPORAL_EVOLUTION


@pytest.mark.parametrize("a,b,expected", CASES)
def test_classification_partitions_every_relation(a: Interval, b: Interval, expected: R) -> None:
    sa = span("a", "x", int(a.start) * 1000, int(a.end) * 1000)
    sb = span("b", "y", int(b.start) * 1000, int(b.end) * 1000)
    got = classify_pair(sa, sb)
    assert got is (PairClass.CONFLICT_DETECTED if expected in OVERLAP else PairClass.TEMPORAL_EVOLUTION)
    assert classify_pair(sb, sa) is got


def test_classify_symmetric() -> None:
    a, b = span("a", "x", 0, 10), span("b", "y", 5, 15)
    assert classify_pair(a, b) is classify_pair(b, a)


# ---------------------------------------------------------------- classified_pairs / helpers

def test_pairs_group_by_key_and_predicate() -> None:
    spans = [
        span("a", "x", 0, 10), span("b", "y", 5, 15), span("c", "z", 0, 10, pred="other"),
        span("d", "q", 0, 10, key="other"), span("e", "x", 0, 10, key=None), span("f", "x", 0, 10, pred=None),
    ]
    pairs = classified_pairs(spans)
    assert len(pairs) == 1
    assert {pairs[0][0].span_id, pairs[0][1].span_id} == {"a", "b"}


def test_pairs_count_is_n_choose_2() -> None:
    spans = [span(f"s{i}", str(i), i * 10, i * 10 + 5) for i in range(5)]
    assert len(classified_pairs(spans)) == 10


def test_pairs_empty_and_single() -> None:
    assert classified_pairs([]) == []
    assert classified_pairs([span("a", "x")]) == []


def test_every_pair_gets_exactly_one_class() -> None:
    spans = [span("a", "x", 0, 10), span("b", "y", 5, 15), span("c", "x", 20, 30), span("d", "z", None, None)]
    for _, _, c in classified_pairs(spans):
        assert c in set(PairClass)


def test_conflicting_span_ids() -> None:
    spans = [span("a", "x", 0, 10), span("b", "y", 5, 15), span("c", "z", 100, 200)]
    assert conflicting_span_ids(spans) == {"a", "b"}


def test_is_unresolved() -> None:
    assert is_unresolved([span("a", "x", 0, 10), span("b", "y", 5, 15)])
    assert not is_unresolved([span("a", "x", 0, 10), span("b", "y", 10, 15)])
    assert not is_unresolved([])


def test_req_12_10_adding_span_keeps_conflict_until_none_remain() -> None:
    a, b = span("a", "x", 0, 10), span("b", "y", 5, 15)
    assert is_unresolved([a, b])
    c = span("c", "z", 20, 30)
    assert is_unresolved([a, b, c])  # old conflict persists
    # a corrected span replacing b (as a superseding record) resolves it
    b2 = span("b2", "y", 10, 15)
    assert not is_unresolved([a, b2, c])


# ---------------------------------------------------------------- enrich_conflicts

def csp_with(spans: list[ProvenanceSpan], claims: list[AuditClaim] | None = None,
             topo: VisualTopology | None = None) -> CSP:
    return CSP(
        epistemic_summary=EpistemicSummary(
            earcon_cue=Earcon.CHIME_VERIFIED,
            dominant_derivation=EpistemicDerivation.DIRECT_EXTRACTION,
            has_unresolved_conflict=False,
        ),
        spoken_projection=SpokenProjection(bluf_headline="h", voice_options_prompt="v", grammar_triggers=[]),
        csp_version="1.0",
        message_id=uuid4(),
        provenance_ledger=spans,
        audit_claims=claims or [],
        visual_topology=topo,
    )


def node(nid: str, spans: list[str]) -> TopologyNode:
    return TopologyNode(id=nid, status=NodeStatus.NOMINAL, criticality_weight=0.5,
                        epistemic_type=EpistemicDerivation.DIRECT_EXTRACTION, provenance_span_ids=spans)


def claim(cites: list[str]) -> AuditClaim:
    return AuditClaim(statement="s", derivation=EpistemicDerivation.DIRECT_EXTRACTION, cited_span_ids=cites)


def topo(nodes: list[TopologyNode], edges: list[TopologyEdge] | None = None) -> VisualTopology:
    return VisualTopology(topology_kind=TopologyKind.CAUSAL_CHAIN, nodes=nodes, edges=edges or [])


def test_enrich_marks_conflicts() -> None:
    c = csp_with(
        [span("a", "x", 0, 10), span("b", "y", 5, 15), span("c", "z", 100, 200, key="k2")],
        [claim(["a"]), claim(["b"]), claim(["c"])],
        topo([node("n1", ["a"]), node("n2", ["b"]), node("n3", ["c"])]),
    )
    out = enrich_conflicts(c)
    assert [x.derivation for x in out.audit_claims] == [
        EpistemicDerivation.CONFLICT_DETECTED, EpistemicDerivation.CONFLICT_DETECTED,
        EpistemicDerivation.DIRECT_EXTRACTION,
    ]
    assert out.visual_topology is not None
    n = {x.id: x for x in out.visual_topology.nodes}
    for k in ("n1", "n2"):
        assert n[k].epistemic_type is EpistemicDerivation.CONFLICT_DETECTED
        assert n[k].status is NodeStatus.CONFLICT
    assert n["n3"].status is NodeStatus.NOMINAL
    assert n["n3"].epistemic_type is EpistemicDerivation.DIRECT_EXTRACTION
    assert out.epistemic_summary.has_unresolved_conflict is True
    assert out.epistemic_summary.earcon_cue is Earcon.ALERT_CONFLICT


def test_enrich_does_not_mutate_input() -> None:
    c = csp_with([span("a", "x", 0, 10), span("b", "y", 5, 15)], [claim(["a"])], topo([node("n1", ["a"])]))
    before = c.model_dump()
    out = enrich_conflicts(c)
    assert c.model_dump() == before
    assert out is not c


def test_enrich_without_conflicts_leaves_summary() -> None:
    c = csp_with([span("a", "x", 0, 10), span("b", "x", 5, 15)], [claim(["a"])])
    out = enrich_conflicts(c)
    assert out.epistemic_summary.has_unresolved_conflict is False
    assert out.epistemic_summary.earcon_cue is Earcon.CHIME_VERIFIED
    assert out.audit_claims[0].derivation is EpistemicDerivation.DIRECT_EXTRACTION


def test_enrich_without_topology_conflict_only_claims() -> None:
    c = csp_with([span("a", "x", 0, 10), span("b", "y", 5, 15)], [claim(["a", "zzz"])])
    out = enrich_conflicts(c)
    assert out.visual_topology is None
    assert out.audit_claims[0].derivation is EpistemicDerivation.CONFLICT_DETECTED
    assert out.epistemic_summary.has_unresolved_conflict is True


def test_precedes_edge_added_from_earlier_to_later() -> None:
    c = csp_with([span("a", "x", 0, 5), span("b", "y", 10, 15)], topo=topo([node("n1", ["a"]), node("n2", ["b"])]))
    out = enrich_conflicts(c)
    assert out.visual_topology is not None
    edges = out.visual_topology.edges
    assert len(edges) == 1
    e = edges[0]
    assert (e.source, e.target, e.kind, e.weight) == ("n1", "n2", EdgeKind.PRECEDES, 1.0)
    assert out.epistemic_summary.has_unresolved_conflict is False


def test_precedes_direction_independent_of_ledger_order() -> None:
    c = csp_with([span("b", "y", 10, 15), span("a", "x", 0, 5)], topo=topo([node("n1", ["a"]), node("n2", ["b"])]))
    out = enrich_conflicts(c)
    assert out.visual_topology is not None
    assert [(e.source, e.target) for e in out.visual_topology.edges] == [("n1", "n2")]


def test_precedes_for_meets() -> None:
    c = csp_with([span("b", "y", 5, 15), span("a", "x", 0, 5)], topo=topo([node("n1", ["a"]), node("n2", ["b"])]))
    out = enrich_conflicts(c)
    assert out.visual_topology is not None
    assert [(e.source, e.target) for e in out.visual_topology.edges] == [("n1", "n2")]


def test_precedes_many_to_many() -> None:
    c = csp_with(
        [span("a", "x", 0, 5), span("b", "y", 10, 15)],
        topo=topo([node("n1", ["a"]), node("n2", ["a"]), node("n3", ["b"]), node("n4", ["b"])]),
    )
    out = enrich_conflicts(c)
    assert out.visual_topology is not None
    got = {(e.source, e.target) for e in out.visual_topology.edges}
    assert got == {("n1", "n3"), ("n1", "n4"), ("n2", "n3"), ("n2", "n4")}


def test_no_edge_when_a_side_has_no_node() -> None:
    c = csp_with([span("a", "x", 0, 5), span("b", "y", 10, 15)], topo=topo([node("n1", ["a"])]))
    out = enrich_conflicts(c)
    assert out.visual_topology is not None
    assert out.visual_topology.edges == []


def test_no_edge_without_topology() -> None:
    out = enrich_conflicts(csp_with([span("a", "x", 0, 5), span("b", "y", 10, 15)]))
    assert out.visual_topology is None


def test_no_self_edge_and_no_duplicate_edges() -> None:
    c = csp_with(
        [span("a", "x", 0, 5), span("b", "y", 10, 15)],
        topo=topo([node("n1", ["a", "b"]), node("n2", ["b"])]),
    )
    out = enrich_conflicts(c)
    assert out.visual_topology is not None
    pairs = [(e.source, e.target) for e in out.visual_topology.edges]
    assert ("n1", "n1") not in pairs
    assert len(pairs) == len(set(pairs))
    again = enrich_conflicts(out)
    assert again.visual_topology is not None
    assert len(again.visual_topology.edges) == len(out.visual_topology.edges)


def test_existing_precedes_edge_not_duplicated() -> None:
    pre = TopologyEdge(source="n1", target="n2", weight=1.0, kind=EdgeKind.PRECEDES)
    c = csp_with([span("a", "x", 0, 5), span("b", "y", 10, 15)],
                 topo=topo([node("n1", ["a"]), node("n2", ["b"])], [pre]))
    out = enrich_conflicts(c)
    assert out.visual_topology is not None
    assert len(out.visual_topology.edges) == 1


def test_consistent_pair_adds_no_edge() -> None:
    c = csp_with([span("a", "x", 0, 5), span("b", "x", 10, 15)], topo=topo([node("n1", ["a"]), node("n2", ["b"])]))
    out = enrich_conflicts(c)
    assert out.visual_topology is not None
    assert out.visual_topology.edges == []


def test_conflict_adds_no_precedes_edges() -> None:
    c = csp_with([span("a", "x", 0, 10), span("b", "y", 5, 15)], topo=topo([node("n1", ["a"]), node("n2", ["b"])]))
    out = enrich_conflicts(c)
    assert out.visual_topology is not None
    assert out.visual_topology.edges == []


def test_mixed_conflict_and_evolution_three_spans() -> None:
    # a and b overlap (conflict); c is after both and differs -> evolution edges from a and b nodes to c
    c = csp_with(
        [span("a", "x", 0, 10), span("b", "y", 5, 12), span("c", "z", 20, 30)],
        topo=topo([node("na", ["a"]), node("nb", ["b"]), node("nc", ["c"])]),
    )
    out = enrich_conflicts(c)
    assert out.visual_topology is not None
    assert {(e.source, e.target) for e in out.visual_topology.edges} == {("na", "nc"), ("nb", "nc")}
    st = {n.id: n.status for n in out.visual_topology.nodes}
    assert st == {"na": NodeStatus.CONFLICT, "nb": NodeStatus.CONFLICT, "nc": NodeStatus.NOMINAL}
    assert out.epistemic_summary.has_unresolved_conflict is True


# ---------------------------------------------------------------- Req 12.3 (validator)

def test_req_12_3_inverted_or_empty_interval_rejected() -> None:
    from capme.csp.validator import CspRejection, _check_intervals

    for vf, vt in ((10, 5), (10, 10)):
        c = csp_with([span("a", "x", vf, vt)])
        with pytest.raises(CspRejection):
            _check_intervals(c)
    _check_intervals(csp_with([span("a", "x", 5, 10), span("b", "x", None, 10), span("c", "x", 5, None)]))


# ---------------------------------------------------------------- Req 12.8 performance

def test_classify_pair_p99_under_1ms() -> None:
    a, b = span("a", "x", 0, 10), span("b", "y", 5, 15)
    samples = []
    for _ in range(2000):
        t0 = time.perf_counter()
        classify_pair(a, b)
        samples.append(time.perf_counter() - t0)
    samples.sort()
    assert samples[int(len(samples) * 0.99) - 1] < 0.001
