"""Derivation feeding Belnap aggregation: Req 11.1 to 11.15 end to end, with a fake classifier."""
from __future__ import annotations

import asyncio

import pytest

from capme.epistemic.belnap import claim_value, dominant
from capme.epistemic.belnap import Belnap
from capme.epistemic.derivation import derive

from helpers import (
    CONFLICT,
    DIRECT,
    MULTI,
    SPECULATIVE,
    FakeEntailment,
    make_claim,
    make_csp,
    make_node,
    spans_of,
)


def run(claim, spans, client, **kwargs):
    return asyncio.run(derive(claim, spans, client, **kwargs))


SPANS = spans_of(s1="Alpha fact holds", s2="Beta fact holds", s3="Unrelated")


def derive_all(specs):
    """specs: list of (statement, cited, table, allen_conflict)."""
    out = []
    for statement, cited, table, conflict in specs:
        out.append(
            run(make_claim(statement, SPECULATIVE, cited), SPANS, FakeEntailment(table), allen_conflict=conflict)
        )
    return out


def test_all_direct_claims_give_direct():
    claims = derive_all(
        [
            ("Alpha fact", ["s1"], {(0, 0): 0.9}, False),
            ("Beta fact", ["s2"], {(0, 0): 0.8}, False),
        ]
    )
    assert [c.derivation for c in claims] == [DIRECT, DIRECT]
    assert dominant(make_csp(claims)) is DIRECT


def test_derived_multi_hop_claim_is_valued_by_its_path():
    direct = run(make_claim("Alpha fact", SPECULATIVE, ["s1"]), SPANS, FakeEntailment({(0, 0): 0.9}))
    multi = run(
        make_claim("Alpha fact. Beta fact.", SPECULATIVE, ["s1", "s2"]),
        SPANS,
        FakeEntailment({(0, 0): 0.9, (1, 1): 0.9}),
    )
    assert direct.derivation is DIRECT
    assert multi.derivation is MULTI
    csp = make_csp([direct, multi])
    assert claim_value(multi, csp) is Belnap.T
    assert dominant(csp) is MULTI


def test_speculative_derived_claim_does_not_lift_a_direct_claim():
    direct = run(make_claim("Alpha fact", SPECULATIVE, ["s1"]), SPANS, FakeEntailment({(0, 0): 0.9}))
    spec = run(make_claim("Gamma fact", DIRECT, ["s3"]), SPANS, FakeEntailment({(0, 0): 0.0}))
    assert spec.derivation is SPECULATIVE
    assert dominant(make_csp([direct, spec])) is DIRECT


def test_all_claims_unsupported_gives_speculative():
    claims = derive_all(
        [
            ("Alpha fact", ["s1"], {(0, 0): 0.1}, False),
            ("Beta fact", [], {}, False),
        ]
    )
    assert dominant(make_csp(claims)) is SPECULATIVE


def test_classifier_down_gives_speculative_csp():
    claims = [
        run(make_claim("Alpha fact", DIRECT, ["s1"]), SPANS, FakeEntailment(raises=RuntimeError("down"))),
        run(make_claim("Beta fact", DIRECT, ["s2"]), SPANS, FakeEntailment(raises=RuntimeError("down"))),
    ]
    assert dominant(make_csp(claims)) is SPECULATIVE


def test_allen_conflict_flows_through_to_dominant():
    claims = derive_all(
        [
            ("Alpha fact", ["s1"], {(0, 0): 0.9}, False),
            ("Beta fact", ["s2"], {(0, 0): 0.9}, True),
        ]
    )
    assert claims[1].derivation is CONFLICT
    assert dominant(make_csp(claims)) is CONFLICT


def test_conflict_claim_with_removed_citations_still_gives_conflict():
    claims = derive_all([("Beta fact", ["s2"], {(0, 0): 0.0}, True)])
    assert claims[0].cited_span_ids == []
    assert dominant(make_csp(claims)) is CONFLICT


def test_conflict_in_a_node_overrides_derived_claims():
    claims = derive_all([("Alpha fact", ["s1"], {(0, 0): 0.9}, False)])
    node = make_node("n1", CONFLICT, ["s1"])
    assert dominant(make_csp(claims, [node])) is CONFLICT


def test_derived_multi_hop_claim_with_removed_path_citation_has_empty_path():
    # After derivation the claim cites only s2; the direct claim cites s1, so no shared span.
    direct = run(make_claim("Alpha fact", SPECULATIVE, ["s1"]), SPANS, FakeEntailment({(0, 0): 0.9}))
    multi = run(
        make_claim("Beta fact", SPECULATIVE, ["s2"]),
        SPANS,
        FakeEntailment({(0, 0): 0.9}),
    )
    multi = multi.model_copy(update={"derivation": MULTI})
    assert claim_value(multi, make_csp([direct, multi])) is Belnap.N


def test_derivation_then_aggregation_does_not_mutate_inputs():
    claim = make_claim("Alpha fact", DIRECT, ["s1", "s3"])
    snapshot = claim.model_copy(deep=True)
    derived = run(claim, SPANS, FakeEntailment({(0, 0): 0.9, (0, 1): 0.0}))
    csp = make_csp([derived])
    before = csp.model_dump()
    dominant(csp)
    assert claim == snapshot
    assert csp.model_dump() == before


def test_every_derivation_outcome_maps_into_a_belnap_value():
    cases = [
        (FakeEntailment({(0, 0): 0.9}), False, Belnap.T),
        (FakeEntailment({(0, 0): 0.0}), False, Belnap.N),
        (FakeEntailment(raises=RuntimeError("x")), False, Belnap.N),
        (FakeEntailment({(0, 0): 0.9}), True, Belnap.B),
    ]
    for client, conflict, expected in cases:
        claim = run(make_claim("Alpha fact", DIRECT, ["s1"]), SPANS, client, allen_conflict=conflict)
        assert claim_value(claim, make_csp([claim])) is expected


@pytest.mark.parametrize(
    ("table", "expected"),
    [
        ({(0, 0): 0.9, (1, 0): 0.9}, DIRECT),
        ({(0, 0): 0.9, (1, 0): 0.2}, SPECULATIVE),
        ({(0, 0): 0.2, (1, 0): 0.2}, SPECULATIVE),
    ],
)
def test_two_proposition_claim_cases(table, expected):
    claim = run(make_claim("Alpha fact. Beta fact.", DIRECT, ["s1"]), SPANS, FakeEntailment(table))
    assert claim.derivation is expected
    assert dominant(make_csp([claim])) is expected
