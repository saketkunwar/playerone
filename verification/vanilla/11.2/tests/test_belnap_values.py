"""node_value and claim_value: Req 11.8 and 11.9."""
from __future__ import annotations

import itertools

import pytest

from capme.epistemic.belnap import MEET, Belnap, claim_value, node_value

from helpers import (
    ALL_DERIVATIONS,
    CONFLICT,
    DIRECT,
    MULTI,
    SPECULATIVE,
    make_claim,
    make_csp,
    make_node,
)

N, T, B = Belnap.N, Belnap.T, Belnap.B

# Req 11.8
NODE_MAPPING = [
    (DIRECT, T),
    (MULTI, T),
    (SPECULATIVE, N),
    (CONFLICT, B),
]
NON_MULTI_CLAIM_MAPPING = [
    (DIRECT, T),
    (SPECULATIVE, N),
    (CONFLICT, B),
]


@pytest.mark.parametrize(("kind", "expected"), NODE_MAPPING)
def test_node_value(kind, expected):
    assert node_value(make_node(epistemic_type=kind)) is expected


@pytest.mark.parametrize(("kind", "expected"), NODE_MAPPING)
def test_node_value_does_not_depend_on_spans(kind, expected):
    assert node_value(make_node(epistemic_type=kind, spans=["a", "b"])) is expected


def test_node_value_never_false():
    assert all(node_value(make_node(epistemic_type=k)) is not Belnap.F for k in ALL_DERIVATIONS)


@pytest.mark.parametrize(("kind", "expected"), NON_MULTI_CLAIM_MAPPING)
def test_claim_value_non_multi_hop(kind, expected):
    claim = make_claim(derivation=kind, cited=["s1"])
    assert claim_value(claim, make_csp([claim])) is expected


@pytest.mark.parametrize(("kind", "expected"), NON_MULTI_CLAIM_MAPPING)
def test_claim_value_non_multi_hop_without_citations(kind, expected):
    claim = make_claim(derivation=kind, cited=[])
    assert claim_value(claim, make_csp([claim])) is expected


@pytest.mark.parametrize(("kind", "expected"), NON_MULTI_CLAIM_MAPPING)
def test_claim_value_non_multi_hop_ignores_neighbours(kind, expected):
    claim = make_claim(derivation=kind, cited=["s1"])
    other = make_claim("Other fact", CONFLICT, ["s1"])
    node = make_node("n1", SPECULATIVE, ["s1"])
    assert claim_value(claim, make_csp([claim, other], [node])) is expected


# --- MULTI_HOP claims: meet over the inference path (Req 11.9) --------------------------

def multi(cited):
    return make_claim("Multi fact", MULTI, cited)


def test_multi_hop_claim_with_empty_path_is_bottom():
    claim = multi(["s1"])
    assert claim_value(claim, make_csp([claim])) is N


def test_multi_hop_claim_with_no_citations_is_bottom():
    claim = multi([])
    other = make_claim("Other fact", DIRECT, ["s1"])
    node = make_node("n1", DIRECT, ["s1"])
    assert claim_value(claim, make_csp([claim, other], [node])) is N


def test_multi_hop_claim_empty_path_with_unrelated_neighbours():
    claim = multi(["s1"])
    other = make_claim("Other fact", CONFLICT, ["s2"])
    node = make_node("n1", CONFLICT, ["s3"])
    assert claim_value(claim, make_csp([claim, other], [node])) is N


@pytest.mark.parametrize(("kind", "expected"), NON_MULTI_CLAIM_MAPPING)
def test_multi_hop_claim_single_claim_on_path(kind, expected):
    claim = multi(["s1"])
    other = make_claim("Other fact", kind, ["s1"])
    assert claim_value(claim, make_csp([claim, other])) is expected


@pytest.mark.parametrize(("kind", "expected"), NODE_MAPPING)
def test_multi_hop_claim_single_node_on_path(kind, expected):
    claim = multi(["s1"])
    node = make_node("n1", kind, ["s1"])
    assert claim_value(claim, make_csp([claim], [node])) is expected


def test_other_multi_hop_claims_are_not_on_the_path():
    claim = multi(["s1"])
    other = make_claim("Other multi", MULTI, ["s1"])
    assert claim_value(claim, make_csp([claim, other])) is N


def test_other_multi_hop_claims_are_skipped_but_direct_ones_count():
    claim = multi(["s1"])
    other_multi = make_claim("Other multi", MULTI, ["s1"])
    direct = make_claim("Direct fact", DIRECT, ["s1"])
    assert claim_value(claim, make_csp([claim, other_multi, direct])) is T


def test_multi_hop_node_is_on_the_path_and_maps_to_t():
    claim = multi(["s1"])
    node = make_node("n1", MULTI, ["s1"])
    assert claim_value(claim, make_csp([claim], [node])) is T


def test_path_shares_a_single_span_out_of_several():
    claim = multi(["s1", "s2", "s3"])
    other = make_claim("Other fact", SPECULATIVE, ["s9", "s3"])
    assert claim_value(claim, make_csp([claim, other])) is N


def test_path_node_sharing_one_of_several_spans():
    claim = multi(["s1", "s2"])
    node = make_node("n1", CONFLICT, ["s0", "s2", "s7"])
    assert claim_value(claim, make_csp([claim], [node])) is B


def test_claim_with_disjoint_spans_not_on_path():
    claim = multi(["s1", "s2"])
    other = make_claim("Other fact", SPECULATIVE, ["s3", "s4"])
    direct = make_claim("Direct fact", DIRECT, ["s2"])
    assert claim_value(claim, make_csp([claim, other, direct])) is T


def test_path_membership_is_by_span_id_not_by_position():
    claim = multi(["s1"])
    direct = make_claim("Direct fact", DIRECT, ["S1"])  # ids are case sensitive
    assert claim_value(claim, make_csp([claim, direct])) is N


# meet over path elements, all pairs of criterion-8 values.
PATH_KINDS = [DIRECT, SPECULATIVE, CONFLICT]
KIND_VALUE = {DIRECT: T, SPECULATIVE: N, CONFLICT: B, MULTI: T}


@pytest.mark.parametrize(("k1", "k2"), list(itertools.product(PATH_KINDS, PATH_KINDS)))
def test_multi_hop_claim_two_claims_on_path(k1, k2):
    claim = multi(["s1"])
    c1 = make_claim("First fact", k1, ["s1"])
    c2 = make_claim("Second fact", k2, ["s1"])
    expected = MEET[KIND_VALUE[k1], KIND_VALUE[k2]]
    assert claim_value(claim, make_csp([claim, c1, c2])) is expected


@pytest.mark.parametrize(("k1", "k2"), list(itertools.product(PATH_KINDS, PATH_KINDS)))
def test_multi_hop_claim_one_claim_one_node_on_path(k1, k2):
    claim = multi(["s1"])
    c1 = make_claim("First fact", k1, ["s1"])
    n1 = make_node("n1", k2, ["s1"])
    expected = MEET[KIND_VALUE[k1], KIND_VALUE[k2]]
    assert claim_value(claim, make_csp([claim, c1], [n1])) is expected


@pytest.mark.parametrize(("k1", "k2"), list(itertools.product(ALL_DERIVATIONS, ALL_DERIVATIONS)))
def test_multi_hop_claim_two_nodes_on_path(k1, k2):
    claim = multi(["s1"])
    n1 = make_node("n1", k1, ["s1"])
    n2 = make_node("n2", k2, ["s1"])
    expected = MEET[KIND_VALUE[k1], KIND_VALUE[k2]]
    assert claim_value(claim, make_csp([claim], [n1, n2])) is expected


@pytest.mark.parametrize(
    ("kinds", "expected"),
    [
        ((DIRECT, DIRECT, DIRECT), T),
        ((DIRECT, DIRECT, SPECULATIVE), N),
        ((DIRECT, CONFLICT, DIRECT), T),
        ((CONFLICT, CONFLICT, CONFLICT), B),
        ((CONFLICT, CONFLICT, SPECULATIVE), N),
        ((SPECULATIVE, SPECULATIVE, SPECULATIVE), N),
        ((DIRECT, CONFLICT, SPECULATIVE), N),
        ((SPECULATIVE, DIRECT, CONFLICT), N),
        ((CONFLICT, SPECULATIVE, DIRECT), N),
    ],
)
def test_multi_hop_claim_three_path_members(kinds, expected):
    claim = multi(["s1"])
    others = [make_claim(f"Fact number {i}", k, ["s1"]) for i, k in enumerate(kinds)]
    assert claim_value(claim, make_csp([claim, *others])) is expected


@pytest.mark.parametrize("order", list(itertools.permutations([DIRECT, SPECULATIVE, CONFLICT])))
def test_multi_hop_path_order_does_not_change_the_meet(order):
    claim = multi(["s1"])
    others = [make_claim(f"Fact number {i}", k, ["s1"]) for i, k in enumerate(order)]
    assert claim_value(claim, make_csp([claim, *others])) is N


def test_conflict_on_path_does_not_make_the_claim_conflict_when_other_members_are_t():
    # T ⊗ ⊤ = T: a single conflicting path member does not lift the claim to ⊤.
    claim = multi(["s1"])
    direct = make_claim("Direct fact", DIRECT, ["s1"])
    conflict = make_claim("Conflict fact", CONFLICT, ["s1"])
    assert claim_value(claim, make_csp([claim, direct, conflict])) is T


def test_speculative_on_path_drags_the_claim_to_bottom():
    claim = multi(["s1"])
    direct = make_claim("Direct fact", DIRECT, ["s1"])
    speculative = make_claim("Speculative fact", SPECULATIVE, ["s1"])
    assert claim_value(claim, make_csp([claim, direct, speculative])) is N


def test_path_claims_and_nodes_together():
    claim = multi(["s1", "s2"])
    direct = make_claim("Direct fact", DIRECT, ["s1"])
    node_a = make_node("n1", DIRECT, ["s2"])
    node_b = make_node("n2", MULTI, ["s1"])
    assert claim_value(claim, make_csp([claim, direct], [node_a, node_b])) is T


def test_path_with_one_speculative_node_among_direct_claims():
    claim = multi(["s1", "s2"])
    direct = make_claim("Direct fact", DIRECT, ["s1"])
    node = make_node("n1", SPECULATIVE, ["s2"])
    assert claim_value(claim, make_csp([claim, direct], [node])) is N


def test_multi_hop_claim_without_topology():
    claim = multi(["s1"])
    direct = make_claim("Direct fact", DIRECT, ["s1"])
    csp = make_csp([claim, direct], topology=False)
    assert csp.visual_topology is None
    assert claim_value(claim, csp) is T


def test_multi_hop_claim_with_empty_topology():
    claim = multi(["s1"])
    csp = make_csp([claim], [], topology=True)
    assert csp.visual_topology is not None and csp.visual_topology.nodes == []
    assert claim_value(claim, csp) is N


def test_node_with_no_spans_is_never_on_a_path():
    claim = multi(["s1"])
    node = make_node("n1", CONFLICT, [])
    assert claim_value(claim, make_csp([claim], [node])) is N


def test_claim_value_does_not_use_a_multi_claims_own_value():
    # Two multi-hop claims citing the same span see an empty path each.
    a = multi(["s1"])
    b = make_claim("Other multi", MULTI, ["s1"])
    csp = make_csp([a, b])
    assert claim_value(a, csp) is N
    assert claim_value(b, csp) is N


def test_claim_value_does_not_modify_the_csp():
    claim = multi(["s1"])
    direct = make_claim("Direct fact", DIRECT, ["s1"])
    csp = make_csp([claim, direct])
    before = csp.model_dump()
    claim_value(claim, csp)
    assert csp.model_dump() == before


def test_claim_value_returns_belnap_members():
    claim = multi(["s1"])
    assert isinstance(claim_value(claim, make_csp([claim])), Belnap)
