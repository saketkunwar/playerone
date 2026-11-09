"""dominant: Req 11.10 to 11.15."""
from __future__ import annotations

import itertools

import pytest

from capme.epistemic.belnap import dominant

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


def claims_of(*kinds, cited="s1"):
    return [make_claim(f"Claim number {i}", kind, [cited]) for i, kind in enumerate(kinds)]


def nodes_of(*kinds, spans=("s1",)):
    return [make_node(f"n{i}", kind, list(spans)) for i, kind in enumerate(kinds)]


# --- empty (Req 11.12) ---------------------------------------------------------------

def test_no_claims_no_nodes_is_speculative():
    assert dominant(make_csp()) is SPECULATIVE


def test_no_claims_and_empty_topology_is_speculative():
    assert dominant(make_csp([], [], topology=True)) is SPECULATIVE


def test_no_claims_and_no_topology_is_speculative():
    csp = make_csp([], topology=False)
    assert csp.visual_topology is None
    assert dominant(csp) is SPECULATIVE


def test_empty_result_ignores_summary_value():
    for kind in ALL_DERIVATIONS:
        assert dominant(make_csp(summary_derivation=kind)) is SPECULATIVE


# --- one contributor -------------------------------------------------------------------

@pytest.mark.parametrize(
    ("kind", "expected"),
    [(DIRECT, DIRECT), (SPECULATIVE, SPECULATIVE), (CONFLICT, CONFLICT)],
)
def test_single_claim(kind, expected):
    assert dominant(make_csp(claims_of(kind))) is expected


@pytest.mark.parametrize(
    ("kind", "expected"),
    [(DIRECT, DIRECT), (MULTI, MULTI), (SPECULATIVE, SPECULATIVE), (CONFLICT, CONFLICT)],
)
def test_single_node(kind, expected):
    assert dominant(make_csp(nodes=nodes_of(kind))) is expected


def test_single_multi_hop_claim_with_empty_path_is_speculative():
    assert dominant(make_csp(claims_of(MULTI))) is SPECULATIVE


def test_single_multi_hop_claim_with_no_citations_is_speculative():
    claim = make_claim("Multi fact", MULTI, [])
    assert dominant(make_csp([claim])) is SPECULATIVE


# --- claims only, pairs -------------------------------------------------------------------

PAIR_EXPECTED = {
    (DIRECT, DIRECT): DIRECT,
    (DIRECT, SPECULATIVE): DIRECT,
    (DIRECT, CONFLICT): CONFLICT,
    (SPECULATIVE, DIRECT): DIRECT,
    (SPECULATIVE, SPECULATIVE): SPECULATIVE,
    (SPECULATIVE, CONFLICT): CONFLICT,
    (CONFLICT, DIRECT): CONFLICT,
    (CONFLICT, SPECULATIVE): CONFLICT,
    (CONFLICT, CONFLICT): CONFLICT,
}


@pytest.mark.parametrize(("pair", "expected"), list(PAIR_EXPECTED.items()))
def test_two_claims_on_different_spans(pair, expected):
    claims = [
        make_claim("First fact", pair[0], ["a"]),
        make_claim("Second fact", pair[1], ["b"]),
    ]
    assert dominant(make_csp(claims)) is expected


@pytest.mark.parametrize(("pair", "expected"), list(PAIR_EXPECTED.items()))
def test_two_claims_on_the_same_span(pair, expected):
    assert dominant(make_csp(claims_of(*pair))) is expected


@pytest.mark.parametrize(("pair", "expected"), list(PAIR_EXPECTED.items()))
def test_two_nodes(pair, expected):
    assert dominant(make_csp(nodes=nodes_of(*pair))) is expected


@pytest.mark.parametrize(("claim_kind", "node_kind"), list(itertools.product(
    [DIRECT, SPECULATIVE, CONFLICT], [DIRECT, SPECULATIVE, CONFLICT])))
def test_claim_and_node_pair_matches_claim_pair(claim_kind, node_kind):
    claim = make_claim("Some fact", claim_kind, ["a"])
    node = make_node("n1", node_kind, ["b"])
    assert dominant(make_csp([claim], [node])) is PAIR_EXPECTED[(claim_kind, node_kind)]


# --- MULTI_HOP contributions ---------------------------------------------------------------

def test_direct_and_multi_hop_node_gives_multi_hop():
    csp = make_csp(claims_of(DIRECT), nodes_of(MULTI, spans=("z",)))
    assert dominant(csp) is MULTI


def test_multi_hop_node_and_speculative_node_gives_multi_hop():
    assert dominant(make_csp(nodes=nodes_of(MULTI, SPECULATIVE))) is MULTI


def test_multi_hop_claim_with_direct_path_gives_multi_hop():
    multi = make_claim("Multi fact", MULTI, ["s1"])
    direct = make_claim("Direct fact", DIRECT, ["s1"])
    assert dominant(make_csp([multi, direct])) is MULTI


def test_multi_hop_claim_with_direct_node_path_gives_multi_hop():
    multi = make_claim("Multi fact", MULTI, ["s1"])
    assert dominant(make_csp([multi], nodes_of(DIRECT))) is MULTI


def test_multi_hop_claim_with_speculative_path_contributes_bottom():
    multi = make_claim("Multi fact", MULTI, ["s1"])
    spec = make_claim("Spec fact", SPECULATIVE, ["s1"])
    assert dominant(make_csp([multi, spec])) is SPECULATIVE


def test_multi_hop_claim_with_empty_path_next_to_direct_claim_stays_direct():
    multi = make_claim("Multi fact", MULTI, ["s1"])
    direct = make_claim("Direct fact", DIRECT, ["s2"])
    assert dominant(make_csp([multi, direct])) is DIRECT


def test_multi_hop_claim_with_conflict_path_gives_conflict():
    multi = make_claim("Multi fact", MULTI, ["s1"])
    conflict = make_claim("Conflict fact", CONFLICT, ["s1"])
    assert dominant(make_csp([multi, conflict])) is CONFLICT


def test_multi_hop_claim_is_not_conflict_when_only_part_of_path_conflicts():
    # The claim's own value is T ⊗ ⊤ = T, but the conflicting claim itself still joins to ⊤.
    multi = make_claim("Multi fact", MULTI, ["s1"])
    direct = make_claim("Direct fact", DIRECT, ["s1"])
    conflict = make_claim("Conflict fact", CONFLICT, ["s1"])
    assert dominant(make_csp([multi, direct, conflict])) is CONFLICT


def test_two_multi_hop_claims_sharing_spans_with_each_other_only():
    a = make_claim("First multi", MULTI, ["s1"])
    b = make_claim("Second multi", MULTI, ["s1"])
    assert dominant(make_csp([a, b])) is SPECULATIVE


def test_all_direct_claims_and_nodes_is_direct():
    assert dominant(make_csp(claims_of(DIRECT, DIRECT, DIRECT), nodes_of(DIRECT, DIRECT))) is DIRECT


def test_direct_claims_with_speculative_ones_is_direct():
    csp = make_csp(claims_of(DIRECT, SPECULATIVE, SPECULATIVE, DIRECT))
    assert dominant(csp) is DIRECT


def test_only_speculative_contributors_is_speculative():
    assert dominant(make_csp(claims_of(SPECULATIVE, SPECULATIVE), nodes_of(SPECULATIVE))) is SPECULATIVE


# --- conflict is absorbing (Req 11.13) -----------------------------------------------------

OTHERS = [
    (),
    (DIRECT,),
    (SPECULATIVE,),
    (DIRECT, SPECULATIVE, DIRECT),
    (SPECULATIVE, SPECULATIVE),
]


@pytest.mark.parametrize("others", OTHERS)
@pytest.mark.parametrize("position", ["first", "middle", "last"])
def test_conflict_claim_at_any_position(others, position):
    claims = [make_claim(f"Other fact {i}", k, [f"o{i}"]) for i, k in enumerate(others)]
    conflict = make_claim("Conflict fact", CONFLICT, ["cx"])
    index = {"first": 0, "middle": len(claims) // 2, "last": len(claims)}[position]
    claims.insert(index, conflict)
    assert dominant(make_csp(claims)) is CONFLICT


@pytest.mark.parametrize("others", OTHERS)
def test_conflict_node_among_claims(others):
    claims = [make_claim(f"Other fact {i}", k, [f"o{i}"]) for i, k in enumerate(others)]
    node = make_node("nc", CONFLICT, ["cx"])
    assert dominant(make_csp(claims, [node])) is CONFLICT


@pytest.mark.parametrize("others", OTHERS)
def test_conflict_node_among_nodes(others):
    nodes = [make_node(f"n{i}", k, [f"o{i}"]) for i, k in enumerate(others)]
    nodes.insert(len(nodes) // 2, make_node("nc", CONFLICT, ["cx"]))
    assert dominant(make_csp(nodes=nodes)) is CONFLICT


def test_conflict_with_multi_hop_neighbours():
    claims = [
        make_claim("Multi fact", MULTI, ["s1"]),
        make_claim("Direct fact", DIRECT, ["s1"]),
        make_claim("Conflict fact", CONFLICT, ["s9"]),
    ]
    assert dominant(make_csp(claims, nodes_of(MULTI))) is CONFLICT


def test_conflict_claim_without_citations():
    claim = make_claim("Conflict fact", CONFLICT, [])
    assert dominant(make_csp([claim])) is CONFLICT


def test_conflict_node_without_spans():
    assert dominant(make_csp(nodes=[make_node("n1", CONFLICT, [])])) is CONFLICT


# --- no conflict from inputs without conflict (Req 11.15, 11.11) ---------------------------

NON_CONFLICT = [DIRECT, MULTI, SPECULATIVE]


@pytest.mark.parametrize("kinds", [c for n in (1, 2, 3) for c in itertools.product(NON_CONFLICT, repeat=n)])
def test_no_conflict_claims_never_give_conflict_shared_span(kinds):
    assert dominant(make_csp(claims_of(*kinds))) is not CONFLICT


@pytest.mark.parametrize("kinds", [c for n in (1, 2, 3) for c in itertools.product(NON_CONFLICT, repeat=n)])
def test_no_conflict_claims_never_give_conflict_distinct_spans(kinds):
    claims = [make_claim(f"Claim number {i}", k, [f"s{i}"]) for i, k in enumerate(kinds)]
    assert dominant(make_csp(claims)) is not CONFLICT


@pytest.mark.parametrize("kinds", [c for n in (1, 2, 3) for c in itertools.product(NON_CONFLICT, repeat=n)])
def test_no_conflict_nodes_never_give_conflict(kinds):
    assert dominant(make_csp(nodes=nodes_of(*kinds))) is not CONFLICT


@pytest.mark.parametrize("claim_kind", NON_CONFLICT)
@pytest.mark.parametrize("node_kind", NON_CONFLICT)
def test_no_conflict_mixed_claims_and_nodes(claim_kind, node_kind):
    csp = make_csp(claims_of(claim_kind, claim_kind), nodes_of(node_kind))
    assert dominant(csp) is not CONFLICT


def test_multi_hop_claim_with_empty_path_is_not_a_conflict():
    assert dominant(make_csp(claims_of(MULTI, MULTI, MULTI))) is not CONFLICT


# --- permutations (Req 11.14) --------------------------------------------------------------

def test_every_permutation_of_claims_gives_the_same_result():
    base = [
        make_claim("Multi fact", MULTI, ["s1", "s2"]),
        make_claim("Direct fact", DIRECT, ["s1"]),
        make_claim("Spec fact", SPECULATIVE, ["s4"]),
        make_claim("Other multi", MULTI, ["s3"]),
    ]
    expected = dominant(make_csp(base))
    assert expected is MULTI
    for perm in itertools.permutations(base):
        assert dominant(make_csp(list(perm))) is expected


def test_every_permutation_of_nodes_gives_the_same_result():
    nodes = [
        make_node("n1", DIRECT, ["s1"]),
        make_node("n2", MULTI, ["s2"]),
        make_node("n3", SPECULATIVE, ["s3"]),
        make_node("n4", DIRECT, ["s4"]),
    ]
    for perm in itertools.permutations(nodes):
        assert dominant(make_csp(nodes=list(perm))) is MULTI


def test_permuting_claims_and_nodes_together_keeps_conflict():
    claims = [
        make_claim("Multi fact", MULTI, ["s1"]),
        make_claim("Direct fact", DIRECT, ["s1"]),
    ]
    nodes = [make_node("n1", CONFLICT, ["s1"]), make_node("n2", DIRECT, ["s2"])]
    for cperm in itertools.permutations(claims):
        for nperm in itertools.permutations(nodes):
            assert dominant(make_csp(list(cperm), list(nperm))) is CONFLICT


def test_permutations_of_direct_and_speculative_claims():
    base = claims_of(DIRECT, SPECULATIVE, DIRECT, SPECULATIVE)
    for perm in itertools.permutations(base):
        assert dominant(make_csp(list(perm))) is DIRECT


# --- other properties of the function ------------------------------------------------------

def test_dominant_ignores_the_drafted_summary_value():
    for summary in ALL_DERIVATIONS:
        csp = make_csp(claims_of(DIRECT), summary_derivation=summary)
        assert dominant(csp) is DIRECT


def test_dominant_does_not_modify_the_csp():
    csp = make_csp(claims_of(MULTI, DIRECT), nodes_of(SPECULATIVE))
    before = csp.model_dump()
    dominant(csp)
    assert csp.model_dump() == before


def test_dominant_returns_an_epistemic_derivation_member():
    from capme.csp.models import EpistemicDerivation

    assert isinstance(dominant(make_csp(claims_of(DIRECT))), EpistemicDerivation)


def test_adding_a_speculative_claim_does_not_change_a_direct_result():
    base = claims_of(DIRECT, DIRECT)
    extra = base + [make_claim("Extra fact", SPECULATIVE, ["x"])]
    assert dominant(make_csp(base)) is dominant(make_csp(extra)) is DIRECT


def test_adding_a_multi_hop_node_downgrades_direct_to_multi_hop():
    claims = claims_of(DIRECT)
    assert dominant(make_csp(claims)) is DIRECT
    assert dominant(make_csp(claims, nodes_of(MULTI, spans=("q",)))) is MULTI


def test_adding_a_conflict_claim_to_any_result_gives_conflict():
    scenarios = [
        make_csp(),
        make_csp(claims_of(DIRECT)),
        make_csp(claims_of(SPECULATIVE)),
        make_csp(nodes=nodes_of(MULTI)),
    ]
    for csp in scenarios:
        claims = list(csp.audit_claims) + [make_claim("Conflict fact", CONFLICT, ["cc"])]
        nodes = list(csp.visual_topology.nodes) if csp.visual_topology else []
        assert dominant(make_csp(claims, nodes)) is CONFLICT
