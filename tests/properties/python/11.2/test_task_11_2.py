"""Locked property harness for task 11.2.

Property IR
===========

* Property 9 / Req 11.1-11.7: proposition splitting and derivation are based on
  deterministic set containment over Jev entailment probabilities.  A value of
  0.50 is accepting, rejected citations are removed, partial coverage is
  speculative, classifier failure is the safe speculative default, and Allen
  conflict has precedence.
* Property 10 / Req 11.13-11.14: the Belnap knowledge-order join and meet obey
  the documented four-valued tables and join aggregation is permutation
  invariant, associative, commutative, idempotent, and conflict absorbing.
* Property 11 / Req 11.8-11.11: claims and topology nodes map to the documented
  Belnap values; MULTI_HOP claims use the knowledge-order meet of their path;
  CONFLICT_DETECTED is produced only by B.
* Property 12 / Req 11.12: an empty CSP has the safe speculative dominant
  derivation.
* Property 14 / Req 11.14-11.15: arbitrary claim/node order does not change the
  dominant derivation, and non-conflicting inputs cannot create conflict.

Assumed signatures
==================

The design gives the exact signatures for the Belnap functions and the
proposition splitter.  It gives the derivation algorithm but not a complete
Python call signature, so this harness fixes the natural async interface below:

* ``capme.epistemic.propositions.split_propositions(statement: str) -> list[str]``
* ``capme.epistemic.derivation.derive(claim: AuditClaim,
  spans: Mapping[str, ProvenanceSpan], jev_client: JevClient, *,
  allen_conflict: bool = False) -> AuditClaim | Awaitable[AuditClaim]``
* the injected ``JevClient`` exposes
  ``async span_entails_claim(state: Mapping[str, object]) -> Mapping[str, float]``;
  result keys are ``e_<proposition-index>_<span-index>`` as specified by the
  design's question names.
* ``capme.epistemic.belnap.node_value(TopologyNode) -> Belnap``,
  ``claim_value(AuditClaim, CSP) -> Belnap``, and
  ``dominant(CSP) -> EpistemicDerivation``.

The test client below injects classifier results through that interface.  It
never contacts Ollama, uses no fixtures, and makes no network or LLM calls.
"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Mapping, Sequence
from enum import Enum
from itertools import permutations
from typing import Any
from uuid import uuid4

import pytest
from hypothesis import given, strategies as st

from capme.csp.models import (
    AuditClaim,
    CSP,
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
from capme.epistemic.belnap import (
    JOIN,
    MEET,
    Belnap,
    claim_value,
    dominant,
    node_value,
)
from capme.epistemic.derivation import derive
from capme.epistemic.propositions import split_propositions


_ATOMS = (
    "alpha fact",
    "bravo fact",
    "charlie fact",
    "delta fact",
    "echo fact",
    "foxtrot fact",
)


class InjectedJevClient:
    """A JevClient implementation that injects already-generated results."""

    def __init__(self, answers: Mapping[str, float] | None = None, *, failing: bool = False) -> None:
        self.answers = dict(answers or {})
        self.failing = failing
        self.calls = 0

    async def span_entails_claim(self, state: Mapping[str, object]) -> Mapping[str, float]:
        del state
        self.calls += 1
        if self.failing:
            raise RuntimeError("injected classifier failure")
        return self.answers


def _run_derive(
    claim: AuditClaim,
    spans: Mapping[str, ProvenanceSpan],
    client: InjectedJevClient,
    *,
    allen_conflict: bool = False,
) -> AuditClaim:
    result = derive(claim, spans, client, allen_conflict=allen_conflict)
    if inspect.isawaitable(result):
        return asyncio.run(_await_result(result))
    return result


async def _await_result(result: Awaitable[AuditClaim]) -> AuditClaim:
    return await result


def _atom_list(min_size: int = 1, max_size: int = 4) -> st.SearchStrategy[list[str]]:
    return st.lists(st.sampled_from(_ATOMS), min_size=min_size, max_size=max_size, unique=True)


@st.composite
def _claim_case(draw: Any, *, min_atoms: int = 1, max_atoms: int = 4) -> tuple[list[str], str]:
    atoms = draw(_atom_list(min_atoms, max_atoms))
    return atoms, ", and ".join(atoms)


def _span(span_id: str, text: str = "supporting source text") -> ProvenanceSpan:
    return ProvenanceSpan(
        span_id=span_id,
        source_title="source",
        byte_start=0,
        byte_end=max(1, len(text.encode("utf-8"))),
        text=text,
    )


def _claim(statement: str, cited: Sequence[str], derivation: EpistemicDerivation) -> AuditClaim:
    return AuditClaim(statement=statement, derivation=derivation, cited_span_ids=list(cited))


def _answers(atom_count: int, span_covers: Sequence[set[int]], *, covered: float = 0.50) -> dict[str, float]:
    return {
        f"e_{i}_{j}": covered if i in covered_atoms else 0.0
        for j, covered_atoms in enumerate(span_covers)
        for i in range(atom_count)
    }


def _csp(claims: Sequence[AuditClaim], nodes: Sequence[TopologyNode] = (), spans: Sequence[ProvenanceSpan] = ()) -> CSP:
    return CSP(
        epistemic_summary=EpistemicSummary(
            earcon_cue=Earcon.CHIME_VERIFIED,
            dominant_derivation=EpistemicDerivation.DIRECT_EXTRACTION,
            has_unresolved_conflict=False,
        ),
        spoken_projection=SpokenProjection(
            bluf_headline="one two three four five six seven eight nine ten eleven twelve",
            voice_options_prompt="",
            grammar_triggers=[],
        ),
        csp_version="1.0.0",
        message_id=uuid4(),
        provenance_ledger=list(spans),
        audit_claims=list(claims),
        visual_topology=(
            VisualTopology(topology_kind=TopologyKind.CAUSAL_CHAIN, nodes=list(nodes), edges=[])
            if nodes
            else None
        ),
    )


def _node(node_id: str, kind: EpistemicDerivation, cited: Sequence[str] = ()) -> TopologyNode:
    return TopologyNode(
        id=node_id,
        status=NodeStatus.NOMINAL,
        criticality_weight=0.5,
        epistemic_type=kind,
        provenance_span_ids=list(cited),
    )


@given(_claim_case())
def test_property_9_split_propositions_is_deterministic_and_clause_based(case: tuple[list[str], str]) -> None:
    """Feature: capme-engine, Property 9: proposition splitting is deterministic for atomic clauses."""
    atoms, statement = case
    assert split_propositions(statement) == atoms
    assert split_propositions(statement) == split_propositions(statement)


def test_property_9_split_propositions_golden_punctuation_and_short_fallback() -> None:
    """Feature: capme-engine, Property 9: proposition splitting follows the documented punctuation heuristic."""
    assert split_propositions("Alpha fact. Bravo fact! Charlie fact?") == [
        "Alpha fact",
        "Bravo fact",
        "Charlie fact",
    ]
    assert split_propositions("A short") == ["A short"]


@given(_claim_case())
def test_property_9_direct_extraction_accepts_the_boundary(case: tuple[list[str], str]) -> None:
    """Feature: capme-engine, Property 9: a single span entailing every proposition yields DIRECT_EXTRACTION (Req 11.3)."""
    atoms, statement = case
    spans = {"s0": _span("s0")}
    answers = _answers(len(atoms), [set(range(len(atoms)))])
    result = _run_derive(
        _claim(statement, ["s0"], EpistemicDerivation.SPECULATIVE_EXTRAPOLATION),
        spans,
        InjectedJevClient(answers),
    )
    assert result.cited_span_ids == ["s0"]
    assert result.derivation is EpistemicDerivation.DIRECT_EXTRACTION


@given(_claim_case(min_atoms=2, max_atoms=4))
def test_property_9_two_span_union_yields_multi_hop_without_single_span(case: tuple[list[str], str]) -> None:
    """Feature: capme-engine, Property 9: only a union of cited spans yields MULTI_HOP_INFERENCE (Req 11.4)."""
    atoms, statement = case
    split = max(1, len(atoms) // 2)
    covers = [set(range(split)), set(range(split, len(atoms)))]
    spans = {"s0": _span("s0"), "s1": _span("s1")}
    result = _run_derive(
        _claim(statement, ["s0", "s1"], EpistemicDerivation.SPECULATIVE_EXTRAPOLATION),
        spans,
        InjectedJevClient(_answers(len(atoms), covers)),
    )
    assert result.cited_span_ids == ["s0", "s1"]
    assert result.derivation is EpistemicDerivation.MULTI_HOP_INFERENCE


@given(_claim_case(min_atoms=2, max_atoms=2))
def test_property_9_partial_union_is_speculative(case: tuple[list[str], str]) -> None:
    """Feature: capme-engine, Property 9: partial proposition coverage yields SPECULATIVE_EXTRAPOLATION (Req 11.6)."""
    atoms, statement = case
    spans = {"s0": _span("s0")}
    result = _run_derive(
        _claim(statement, ["s0"], EpistemicDerivation.DIRECT_EXTRACTION),
        spans,
        InjectedJevClient(_answers(len(atoms), [{0}])),
    )
    assert result.cited_span_ids == ["s0"]
    assert result.derivation is EpistemicDerivation.SPECULATIVE_EXTRAPOLATION


@given(_claim_case(min_atoms=1, max_atoms=3))
def test_property_9_low_entailment_removes_citation_and_is_speculative(case: tuple[list[str], str]) -> None:
    """Feature: capme-engine, Property 9: probabilities below 0.50 remove a citation (Req 11.2 and 11.7)."""
    atoms, statement = case
    spans = {"s0": _span("s0")}
    answers = {f"e_{i}_0": 0.499999 for i in range(len(atoms))}
    result = _run_derive(
        _claim(statement, ["s0"], EpistemicDerivation.DIRECT_EXTRACTION),
        spans,
        InjectedJevClient(answers),
    )
    assert result.cited_span_ids == []
    assert result.derivation is EpistemicDerivation.SPECULATIVE_EXTRAPOLATION


@given(_claim_case(min_atoms=2, max_atoms=3))
def test_property_9_removed_span_is_dropped_and_claim_judged_on_remaining_spans(
    case: tuple[list[str], str],
) -> None:
    """Feature: capme-engine, Property 9: Req 11.2 removes a low-entailment span, then evaluates criteria 3, 4, and 6 on the remaining spans; Amendment A makes the claim SPECULATIVE only when none remain."""
    atoms, statement = case
    spans = {"s0": _span("s0"), "s1": _span("s1")}
    covers = [set(range(len(atoms))), set()]
    result = _run_derive(
        _claim(statement, ["s0", "s1"], EpistemicDerivation.DIRECT_EXTRACTION),
        spans,
        InjectedJevClient(_answers(len(atoms), covers)),
    )
    assert result.cited_span_ids == ["s0"]
    assert result.derivation is EpistemicDerivation.DIRECT_EXTRACTION


@given(_claim_case(min_atoms=1, max_atoms=3))
def test_property_9_classifier_failure_uses_safe_default_and_continues(case: tuple[list[str], str]) -> None:
    """Feature: capme-engine, Property 9: unavailable Jev classification removes citations and uses SPECULATIVE_EXTRAPOLATION (Req 11.5 and 21.17)."""
    atoms, statement = case
    client = InjectedJevClient(failing=True)
    result = _run_derive(
        _claim(statement, ["s0"], EpistemicDerivation.DIRECT_EXTRACTION),
        {"s0": _span("s0")},
        client,
    )
    assert result.cited_span_ids == []
    assert result.derivation is EpistemicDerivation.SPECULATIVE_EXTRAPOLATION
    assert client.calls == 1


@given(_claim_case(min_atoms=1, max_atoms=3))
def test_property_9_allen_conflict_has_precedence_over_classifier_outcome(case: tuple[list[str], str]) -> None:
    """Feature: capme-engine, Property 9: Allen conflict overrides derivation and remains conflict (Req 11.1)."""
    atoms, statement = case
    result = _run_derive(
        _claim(statement, ["s0"], EpistemicDerivation.DIRECT_EXTRACTION),
        {"s0": _span("s0")},
        InjectedJevClient(failing=True),
        allen_conflict=True,
    )
    assert result.derivation is EpistemicDerivation.CONFLICT_DETECTED


@given(st.sampled_from(tuple(Belnap)), st.sampled_from(tuple(Belnap)))
def test_property_10_belnap_join_is_commutative_and_conflict_absorbing(a: Belnap, b: Belnap) -> None:
    """Feature: capme-engine, Property 10: knowledge-order join is commutative and B absorbs every value (Req 11.13-11.14)."""
    assert JOIN[a, b] == JOIN[b, a]
    assert JOIN[a, Belnap.B] is Belnap.B
    assert JOIN[Belnap.B, a] is Belnap.B


@given(st.sampled_from(tuple(Belnap)))
def test_property_10_belnap_join_and_meet_have_lattice_identities(value: Belnap) -> None:
    """Feature: capme-engine, Property 10: N and B are the documented join and meet identities."""
    assert JOIN[value, Belnap.N] is value
    assert JOIN[Belnap.N, value] is value
    assert MEET[value, Belnap.B] is value
    assert MEET[Belnap.B, value] is value


@given(
    st.sampled_from(tuple(Belnap)),
    st.sampled_from(tuple(Belnap)),
    st.sampled_from(tuple(Belnap)),
)
def test_property_10_belnap_tables_are_associative_and_idempotent(a: Belnap, b: Belnap, c: Belnap) -> None:
    """Feature: capme-engine, Property 10: Belnap join and meet are associative and idempotent."""
    assert JOIN[JOIN[a, b], c] is JOIN[a, JOIN[b, c]]
    assert MEET[MEET[a, b], c] is MEET[a, MEET[b, c]]
    assert JOIN[a, a] is a
    assert MEET[a, a] is a


@given(st.sampled_from(tuple(EpistemicDerivation)))
def test_property_11_nodes_map_to_the_documented_belnap_values(kind: EpistemicDerivation) -> None:
    """Feature: capme-engine, Property 11: node epistemic types map to T, N, or B exactly (Req 11.8)."""
    expected = {
        EpistemicDerivation.DIRECT_EXTRACTION: Belnap.T,
        EpistemicDerivation.MULTI_HOP_INFERENCE: Belnap.T,
        EpistemicDerivation.SPECULATIVE_EXTRAPOLATION: Belnap.N,
        EpistemicDerivation.CONFLICT_DETECTED: Belnap.B,
    }[kind]
    assert node_value(_node("n0", kind)) is expected


@given(st.sampled_from(tuple(EpistemicDerivation)))
def test_property_11_claims_map_to_the_documented_belnap_values(kind: EpistemicDerivation) -> None:
    """Feature: capme-engine, Property 11: direct, speculative, and conflict claims map exactly as specified (Req 11.8)."""
    claim = _claim("alpha fact", [], kind)
    expected = {
        EpistemicDerivation.DIRECT_EXTRACTION: Belnap.T,
        EpistemicDerivation.MULTI_HOP_INFERENCE: Belnap.N,
        EpistemicDerivation.SPECULATIVE_EXTRAPOLATION: Belnap.N,
        EpistemicDerivation.CONFLICT_DETECTED: Belnap.B,
    }[kind]
    assert claim_value(claim, _csp([claim])) is expected


@pytest.mark.parametrize(
    ("path_kinds", "expected"),
    [
        pytest.param([EpistemicDerivation.DIRECT_EXTRACTION], Belnap.T, id="T"),
        pytest.param([EpistemicDerivation.SPECULATIVE_EXTRAPOLATION], Belnap.N, id="N"),
        pytest.param(
            [EpistemicDerivation.DIRECT_EXTRACTION, EpistemicDerivation.SPECULATIVE_EXTRAPOLATION],
            Belnap.N,
            id="T-meet-N-is-N",
        ),
        pytest.param(
            [EpistemicDerivation.DIRECT_EXTRACTION, EpistemicDerivation.CONFLICT_DETECTED],
            Belnap.T,
            id="T-meet-B-is-T",
        ),
    ],
)
def test_property_11_multi_hop_claim_uses_knowledge_meet_of_its_path(
    path_kinds: list[EpistemicDerivation], expected: Belnap
) -> None:
    """Feature: capme-engine, Property 11: MULTI_HOP claims use the meet of non-multi path contributors (Req 11.9)."""
    path_claims = [
        _claim(f"path {i} fact", ["s0"], kind)
        for i, kind in enumerate(path_kinds)
    ]
    multi = _claim("multi hop fact", ["s0"], EpistemicDerivation.MULTI_HOP_INFERENCE)
    csp = _csp([*path_claims, multi], spans=[_span("s0")])
    assert claim_value(multi, csp) is expected


def test_property_11_multi_hop_empty_path_is_neither() -> None:
    """Feature: capme-engine, Property 11: a MULTI_HOP claim with no inference path maps to N (Req 11.9)."""
    claim = _claim("multi hop fact", ["s0"], EpistemicDerivation.MULTI_HOP_INFERENCE)
    assert claim_value(claim, _csp([claim], spans=[_span("s0")])) is Belnap.N


def test_property_12_empty_csp_is_speculative() -> None:
    """Feature: capme-engine, Property 12: no claims and no topology nodes yield SPECULATIVE_EXTRAPOLATION (Req 11.12)."""
    assert dominant(_csp([])) is EpistemicDerivation.SPECULATIVE_EXTRAPOLATION


@given(st.lists(st.sampled_from(tuple(EpistemicDerivation)), min_size=0, max_size=3))
def test_property_14_dominant_is_invariant_under_claim_and_node_permutation(
    kinds: list[EpistemicDerivation],
) -> None:
    """Feature: capme-engine, Property 14: dominant derivation is invariant under claim and node order (Req 11.14)."""
    claims = [_claim(f"claim {i} fact", [], kind) for i, kind in enumerate(kinds)]
    nodes = [_node(f"node{i}", kind) for i, kind in enumerate(kinds)]
    expected = dominant(_csp(claims, nodes))
    for ordered_claims in permutations(claims):
        for ordered_nodes in permutations(nodes):
            assert dominant(_csp(list(ordered_claims), list(ordered_nodes))) is expected


@given(
    st.lists(
        st.sampled_from(
            (
                EpistemicDerivation.DIRECT_EXTRACTION,
                EpistemicDerivation.MULTI_HOP_INFERENCE,
                EpistemicDerivation.SPECULATIVE_EXTRAPOLATION,
            )
        ),
        min_size=0,
        max_size=5,
    )
)
def test_property_14_nonconflicting_inputs_cannot_create_conflict(kinds: list[EpistemicDerivation]) -> None:
    """Feature: capme-engine, Property 14: non-conflicting claims and nodes never aggregate to CONFLICT_DETECTED (Req 11.15)."""
    claims = [_claim(f"claim {i} fact", [], kind) for i, kind in enumerate(kinds)]
    nodes = [_node(f"node{i}", kind) for i, kind in enumerate(kinds)]
    assert dominant(_csp(claims, nodes)) is not EpistemicDerivation.CONFLICT_DETECTED


def test_property_14_conflict_is_generated_only_by_belnap_top() -> None:
    """Feature: capme-engine, Property 14: CONFLICT_DETECTED is returned only for the B aggregate (Req 11.10-11.11)."""
    conflict = _claim("conflict fact", [], EpistemicDerivation.CONFLICT_DETECTED)
    assert dominant(_csp([conflict])) is EpistemicDerivation.CONFLICT_DETECTED
    assert dominant(
        _csp([_claim("direct fact", [], EpistemicDerivation.DIRECT_EXTRACTION)])
    ) is not EpistemicDerivation.CONFLICT_DETECTED


def test_property_10_dominant_converts_a_true_direct_only_aggregate_to_direct() -> None:
    """Feature: capme-engine, Property 10: an aggregate whose T contributors are all direct is DIRECT_EXTRACTION (Req 11.10)."""
    direct = _claim("direct fact", [], EpistemicDerivation.DIRECT_EXTRACTION)
    assert dominant(_csp([direct])) is EpistemicDerivation.DIRECT_EXTRACTION


def test_property_10_dominant_keeps_a_multi_hop_true_contributor_as_multi_hop() -> None:
    """Feature: capme-engine, Property 10: a MULTI_HOP T contributor converts the aggregate to MULTI_HOP_INFERENCE (Req 11.10)."""
    direct = _claim("support fact", ["s0"], EpistemicDerivation.DIRECT_EXTRACTION)
    multi = _claim("derived fact", ["s0"], EpistemicDerivation.MULTI_HOP_INFERENCE)
    csp = _csp([direct, multi], spans=[_span("s0")])
    assert claim_value(multi, csp) is Belnap.T
    assert dominant(csp) is EpistemicDerivation.MULTI_HOP_INFERENCE


# Keep imported model names and Enum available to type checkers without adding
# runtime flexibility that could hide a broken implementation.
assert issubclass(EpistemicDerivation, Enum)
