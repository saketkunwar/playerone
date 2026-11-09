"""Unit tests for capme.epistemic propositions, derivation and Belnap_Verifier (task 11.2).

No network, no Ollama, no sleeps. Classifier results are injected through the entailment
client protocol or through a fake ``JevClient`` installed with ``callsites.configure``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator, Mapping, Sequence
from itertools import permutations, product
from typing import Any
from uuid import uuid4

import pytest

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
from capme.epistemic.belnap import JOIN, MEET, Belnap, claim_value, dominant, node_value
from capme.epistemic.derivation import CallsiteEntailment, derive
from capme.epistemic.propositions import split_propositions
from capme.jev import callsites
from capme.jev.client import (
    SAFE_DEFAULT_MODEL_VERSION,
    JevBoolResult,
    JevQuestion,
    JevResult,
    JevScoreResult,
    NotReady,
)

D = EpistemicDerivation.DIRECT_EXTRACTION
M = EpistemicDerivation.MULTI_HOP_INFERENCE
S = EpistemicDerivation.SPECULATIVE_EXTRAPOLATION
C = EpistemicDerivation.CONFLICT_DETECTED


# --- helpers -----------------------------------------------------------------------


class FakeEntailment:
    def __init__(self, answers: Any = None, *, error: Exception | None = None) -> None:
        self.answers = answers if answers is not None else {}
        self.error = error
        self.states: list[Mapping[str, object]] = []

    async def span_entails_claim(self, state: Mapping[str, object]) -> Mapping[str, float]:
        self.states.append(state)
        if self.error is not None:
            raise self.error
        return self.answers  # type: ignore[no-any-return]


def run(client: Any, claim: AuditClaim, spans: Mapping[str, ProvenanceSpan], **kw: bool) -> AuditClaim:
    return asyncio.run(derive(claim, spans, client, **kw))


def span(span_id: str, text: str | None = "source text") -> ProvenanceSpan:
    return ProvenanceSpan(span_id=span_id, source_title="t", byte_start=0, byte_end=1, text=text)


def claim(statement: str, cited: Sequence[str], kind: EpistemicDerivation = D) -> AuditClaim:
    return AuditClaim(statement=statement, derivation=kind, cited_span_ids=list(cited))


def node(node_id: str, kind: EpistemicDerivation, cited: Sequence[str] = ()) -> TopologyNode:
    return TopologyNode(
        id=node_id,
        status=NodeStatus.NOMINAL,
        criticality_weight=0.5,
        epistemic_type=kind,
        provenance_span_ids=list(cited),
    )


def csp(claims: Sequence[AuditClaim] = (), nodes: Sequence[TopologyNode] = ()) -> CSP:
    return CSP(
        epistemic_summary=EpistemicSummary(
            earcon_cue=Earcon.CHIME_VERIFIED, dominant_derivation=D, has_unresolved_conflict=False
        ),
        spoken_projection=SpokenProjection(bluf_headline="x", voice_options_prompt="", grammar_triggers=[]),
        csp_version="1.0.0",
        message_id=uuid4(),
        provenance_ledger=[],
        audit_claims=list(claims),
        visual_topology=(
            VisualTopology(topology_kind=TopologyKind.CAUSAL_CHAIN, nodes=list(nodes), edges=[]) if nodes else None
        ),
    )


TWO = "alpha fact, and bravo fact"


def answers(**probabilities: float) -> dict[str, float]:
    return {key: value for key, value in probabilities.items()}


# --- split_propositions (design component 10) -----------------------------------------


def test_split_sentence_punctuation_and_trailing_mark() -> None:
    assert split_propositions("Alpha fact. Bravo fact! Charlie fact?") == ["Alpha fact", "Bravo fact", "Charlie fact"]
    assert split_propositions("Alpha fact.") == ["Alpha fact"]


@pytest.mark.parametrize(
    "statement",
    [
        "alpha fact, and bravo fact",
        "alpha fact, but bravo fact",
        "alpha fact; bravo fact",
        "alpha fact whereas bravo fact",
        "alpha fact. bravo fact",
    ],
)
def test_split_every_coordinator(statement: str) -> None:
    assert split_propositions(statement) == ["alpha fact", "bravo fact"]


def test_split_does_not_split_inside_words_or_without_whitespace() -> None:
    assert split_propositions("version 1.2 is out") == ["version 1.2 is out"]
    assert split_propositions("alpha fact and bravo fact") == ["alpha fact and bravo fact"]


def test_split_drops_short_parts_and_falls_back_to_statement() -> None:
    assert split_propositions("alpha fact, and no") == ["alpha fact"]
    assert split_propositions("Yes. No.") == ["Yes. No."]
    assert split_propositions("one") == ["one"]
    assert split_propositions("") == [""]
    assert split_propositions("  A short  ") == ["A short"]


def test_split_is_deterministic() -> None:
    text = "a b. c d; e f, but g h whereas i j"
    assert split_propositions(text) == split_propositions(text) == ["a b", "c d", "e f", "g h", "i j"]


# --- Belnap tables (Req 11.13, 11.14) ---------------------------------------------------

ALL = list(Belnap)


def test_tables_are_total_and_match_the_design() -> None:
    assert set(JOIN) == set(product(ALL, ALL)) == set(MEET)
    n, t, f, b = Belnap.N, Belnap.T, Belnap.F, Belnap.B
    assert JOIN[t, f] is b and JOIN[f, t] is b
    assert JOIN[n, t] is t and JOIN[n, f] is f
    assert MEET[t, f] is n and MEET[f, t] is n
    assert MEET[t, b] is t and MEET[f, b] is f and MEET[n, b] is n


def test_tables_are_immutable() -> None:
    with pytest.raises(TypeError):
        JOIN[Belnap.T, Belnap.T] = Belnap.N  # type: ignore[index]


def test_lattice_laws_exhaustive() -> None:
    for a, b, c in product(ALL, ALL, ALL):
        assert JOIN[a, b] is JOIN[b, a]
        assert MEET[a, b] is MEET[b, a]
        assert JOIN[JOIN[a, b], c] is JOIN[a, JOIN[b, c]]
        assert MEET[MEET[a, b], c] is MEET[a, MEET[b, c]]
    for a in ALL:
        assert JOIN[a, a] is a and MEET[a, a] is a
        assert JOIN[a, Belnap.B] is Belnap.B  # Req 11.13
        assert JOIN[a, Belnap.N] is a
        assert MEET[a, Belnap.B] is a
        assert MEET[a, Belnap.N] is Belnap.N
    for a, b in product(ALL, ALL):  # absorption
        assert JOIN[a, MEET[a, b]] is a
        assert MEET[a, JOIN[a, b]] is a


# --- node_value / claim_value (Req 11.8, 11.9) -------------------------------------------


@pytest.mark.parametrize(
    ("kind", "expected"), [(D, Belnap.T), (M, Belnap.T), (S, Belnap.N), (C, Belnap.B)]
)
def test_node_value(kind: EpistemicDerivation, expected: Belnap) -> None:
    assert node_value(node("n", kind)) is expected


@pytest.mark.parametrize(("kind", "expected"), [(D, Belnap.T), (S, Belnap.N), (C, Belnap.B)])
def test_claim_value_non_multi_hop(kind: EpistemicDerivation, expected: Belnap) -> None:
    c = claim("alpha fact", [], kind)
    assert claim_value(c, csp([c])) is expected


def test_multi_hop_claim_with_empty_path_is_neither() -> None:
    m = claim("derived fact", ["s0"], M)
    assert claim_value(m, csp([m])) is Belnap.N
    # claims that cite nothing in common are not on the path
    other = claim("other fact", ["s9"], D)
    assert claim_value(m, csp([m, other])) is Belnap.N
    # a MULTI_HOP claim with no citations has an empty path
    bare = claim("bare fact", [], M)
    assert claim_value(bare, csp([bare, claim("x y", [], D)])) is Belnap.N


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ([D], Belnap.T),
        ([S], Belnap.N),
        ([D, S], Belnap.N),
        ([D, C], Belnap.T),  # T meet B = T in the design table
        ([C], Belnap.B),
        ([C, C], Belnap.B),
        ([D, D], Belnap.T),
    ],
)
def test_multi_hop_claim_is_meet_of_claims_sharing_a_span(path: list[EpistemicDerivation], expected: Belnap) -> None:
    claims = [claim(f"path {i} fact", ["s0"], kind) for i, kind in enumerate(path)]
    m = claim("derived fact", ["s0", "s1"], M)
    assert claim_value(m, csp([*claims, m])) is expected


def test_path_excludes_multi_hop_claims_and_includes_nodes() -> None:
    m = claim("derived fact", ["s0"], M)
    other_multi = claim("other derived", ["s0"], M)
    assert claim_value(m, csp([m, other_multi])) is Belnap.N
    # nodes sharing a span are on the path; MULTI_HOP nodes are T (Req 11.8)
    assert claim_value(m, csp([m], [node("n1", M, ["s0"])])) is Belnap.T
    assert claim_value(m, csp([m], [node("n1", D, ["s0"]), node("n2", S, ["s0"])])) is Belnap.N
    assert claim_value(m, csp([m], [node("n1", D, ["s9"])])) is Belnap.N
    assert claim_value(m, csp([m, claim("d fact", ["s0"], D)], [node("n1", C, ["s0"])])) is Belnap.T


# --- dominant (Req 11.10 to 11.15) --------------------------------------------------------


def test_empty_csp_is_speculative() -> None:
    assert dominant(csp()) is S


@pytest.mark.parametrize(
    ("claims", "nodes", "expected"),
    [
        ([D], [], D),
        ([], [D], D),
        ([M], [], S),  # empty path -> N, not a T contributor
        ([], [M], M),  # a MULTI_HOP node is a T contributor
        ([D, S], [], D),
        ([S], [], S),
        ([S, S], [S], S),
        ([D], [M], M),
        ([C], [], C),
        ([D, S], [C], C),
        ([], [C], C),
    ],
)
def test_dominant_conversion(claims: list[Any], nodes: list[Any], expected: EpistemicDerivation) -> None:
    c = [claim(f"claim {i} fact", [], kind) for i, kind in enumerate(claims)]
    n = [node(f"n{i}", kind) for i, kind in enumerate(nodes)]
    assert dominant(csp(c, n)) is expected


def test_dominant_multi_hop_claim_with_true_path_is_multi_hop() -> None:
    support = claim("support fact", ["s0"], D)
    derived = claim("derived fact", ["s0"], M)
    both = csp([support, derived])
    assert claim_value(derived, both) is Belnap.T
    assert dominant(both) is M
    assert dominant(csp([support])) is D


def test_dominant_is_permutation_invariant() -> None:
    kinds = [D, M, S, C]
    claims = [claim(f"claim {i} fact", ["s0"] if k is M else [f"s{i}"], k) for i, k in enumerate(kinds)]
    nodes = [node(f"n{i}", k, ["s0"]) for i, k in enumerate(kinds[:3])]
    expected = dominant(csp(claims, nodes))
    assert expected is C
    for ordered in permutations(claims):
        for ordered_nodes in permutations(nodes):
            assert dominant(csp(ordered, ordered_nodes)) is expected
    no_conflict = [x for x in claims if x.derivation is not C]
    base = dominant(csp(no_conflict, nodes))
    for ordered in permutations(no_conflict):
        assert dominant(csp(ordered, nodes)) is base


def test_no_conflict_input_never_gives_conflict() -> None:
    for kinds in product([D, M, S], repeat=3):
        cl = [claim(f"claim {i} fact", ["s0"], k) for i, k in enumerate(kinds)]
        nd = [node(f"n{i}", k, ["s0"]) for i, k in enumerate(kinds)]
        assert dominant(csp(cl, nd)) is not C
        assert dominant(csp(cl)) is not C


# --- derive: Req 11.1 to 11.7 -----------------------------------------------------------


def test_direct_extraction_one_span_entails_all() -> None:
    client = FakeEntailment(answers(e_0_0=0.5, e_1_0=0.9))
    result = run(client, claim(TWO, ["s0"], S), {"s0": span("s0")})
    assert result.derivation is D and result.cited_span_ids == ["s0"]
    assert result.statement == TWO
    assert result.confidence == pytest.approx(0.7)
    assert len(client.states) == 1
    state = client.states[0]
    assert state["propositions"] == ["alpha fact", "bravo fact"]
    assert state["spans"] == [{"span_id": "s0", "text": "source text"}]


def test_boundary_is_inclusive_at_half_and_exclusive_below() -> None:
    assert run(FakeEntailment(answers(e_0_0=0.5)), claim("alpha fact", ["s0"]), {"s0": span("s0")}).derivation is D
    low = run(FakeEntailment(answers(e_0_0=0.4999999)), claim("alpha fact", ["s0"]), {"s0": span("s0")})
    assert low.cited_span_ids == [] and low.derivation is S and low.confidence == 0.0


def test_multi_hop_needs_the_union_of_two_spans() -> None:
    client = FakeEntailment(answers(e_0_0=0.9, e_1_1=0.8))
    result = run(client, claim(TWO, ["s0", "s1"]), {"s0": span("s0"), "s1": span("s1")})
    assert result.derivation is M and result.cited_span_ids == ["s0", "s1"]
    assert result.confidence == pytest.approx(0.85)


def test_single_span_beats_union() -> None:
    client = FakeEntailment(answers(e_0_0=0.9, e_1_0=0.9, e_0_1=0.9))
    result = run(client, claim(TWO, ["s0", "s1"]), {"s0": span("s0"), "s1": span("s1")})
    assert result.derivation is D


def test_partial_overlap_is_speculative() -> None:
    result = run(FakeEntailment(answers(e_0_0=0.9)), claim(TWO, ["s0"], D), {"s0": span("s0")})
    assert result.derivation is S and result.cited_span_ids == ["s0"]
    assert result.confidence == pytest.approx(0.45)


def test_disjoint_span_is_removed_and_the_remaining_span_judges_the_claim() -> None:
    # Req 11.2 / 11.7: the removed span does not downgrade a claim the remaining span supports.
    client = FakeEntailment(answers(e_0_0=0.9, e_1_0=0.9))
    result = run(client, claim(TWO, ["s0", "s1"], S), {"s0": span("s0"), "s1": span("s1")})
    assert result.cited_span_ids == ["s0"] and result.derivation is D


def test_one_good_and_one_irrelevant_span_is_direct_wherever_the_irrelevant_one_sits() -> None:
    one = "alpha fact"
    front = run(FakeEntailment(answers(e_0_1=0.9)), claim(one, ["bad", "good"], S), {"bad": span("bad"), "good": span("good")})
    assert front.cited_span_ids == ["good"] and front.derivation is D
    back = run(FakeEntailment(answers(e_0_0=0.9, e_0_1=0.2)), claim(one, ["good", "bad"], S), {"good": span("good"), "bad": span("bad")})
    assert back.cited_span_ids == ["good"] and back.derivation is D
    assert back.confidence == pytest.approx(0.9)


def test_two_spans_one_removed_is_judged_on_the_remaining_one() -> None:
    # The remaining span covers only part of the claim: partial overlap (Req 11.6).
    partial = run(FakeEntailment(answers(e_0_0=0.9)), claim(TWO, ["s0", "s1"], D), {"s0": span("s0"), "s1": span("s1")})
    assert partial.cited_span_ids == ["s0"] and partial.derivation is S
    # The remaining span is the second one and covers the whole claim (Req 11.3).
    whole = run(
        FakeEntailment(answers(e_0_1=0.6, e_1_1=0.6)), claim(TWO, ["s0", "s1"], S), {"s0": span("s0"), "s1": span("s1")}
    )
    assert whole.cited_span_ids == ["s1"] and whole.derivation is D


def test_multi_hop_is_judged_on_the_spans_left_after_removal() -> None:
    client = FakeEntailment(answers(e_0_0=0.9, e_1_1=0.9))
    spans = {"a": span("a"), "b": span("b"), "bad": span("bad")}
    result = run(client, claim(TWO, ["a", "b", "bad"], S), spans)
    assert result.cited_span_ids == ["a", "b"] and result.derivation is M
    # Removal can also turn a would-be multi-hop claim into a single-span one.
    single = run(FakeEntailment(answers(e_0_0=0.9, e_1_0=0.9, e_0_1=0.1)), claim(TWO, ["a", "b"], S), spans)
    assert single.cited_span_ids == ["a"] and single.derivation is D


def test_conflict_precedence_is_unchanged_after_removal() -> None:
    client = FakeEntailment(answers(e_0_0=0.9, e_1_0=0.9))
    result = run(client, claim(TWO, ["s0", "s1"], D), {"s0": span("s0"), "s1": span("s1")}, allen_conflict=True)
    assert result.cited_span_ids == ["s0"] and result.derivation is C
    nothing = run(FakeEntailment(answers()), claim(TWO, ["s0"], D), {"s0": span("s0")}, allen_conflict=True)
    assert nothing.cited_span_ids == [] and nothing.derivation is C


def test_all_spans_removed_is_speculative() -> None:
    result = run(FakeEntailment(answers()), claim(TWO, ["s0", "s1"]), {"s0": span("s0"), "s1": span("s1")})
    assert result.cited_span_ids == [] and result.derivation is S


def test_no_citations_is_speculative_and_asks_nothing() -> None:
    client = FakeEntailment(answers(e_0_0=0.9))
    result = run(client, claim("alpha fact", [], D), {})
    assert result.derivation is S and result.cited_span_ids == [] and client.states == []


@pytest.mark.parametrize("text", [None, ""])
def test_span_without_text_or_unknown_is_removed(text: str | None) -> None:
    # Req 11 does not cover a span with no text; it stays removed and the claim stays SPECULATIVE.
    client = FakeEntailment(answers(e_0_0=0.9))
    spans = {"s0": span("s0"), "blank": span("blank", text)}
    result = run(client, claim("alpha fact", ["s0", "blank", "ghost"]), spans)
    assert result.cited_span_ids == ["s0"] and result.derivation is S
    assert client.states[0]["spans"] == [{"span_id": "s0", "text": "source text"}]  # indices follow this list
    only_bad = FakeEntailment(answers(e_0_0=0.9))
    result = run(only_bad, claim("alpha fact", ["blank", "ghost"]), spans)
    assert result.cited_span_ids == [] and result.derivation is S and only_bad.states == []


def test_classifier_failure_removes_citations_and_is_speculative() -> None:
    client = FakeEntailment(error=RuntimeError("down"))
    result = run(client, claim(TWO, ["s0"], D), {"s0": span("s0")})
    assert result.cited_span_ids == [] and result.derivation is S and result.confidence == 0.0
    assert len(client.states) == 1


def test_not_a_mapping_answer_is_a_failure() -> None:
    result = run(FakeEntailment(["x"]), claim("alpha fact", ["s0"]), {"s0": span("s0")})
    assert result.cited_span_ids == [] and result.derivation is S


@pytest.mark.parametrize("bad", [True, "0.9", None, float("nan"), float("inf"), 1.5, -0.1])
def test_invalid_probabilities_count_as_zero(bad: object) -> None:
    result = run(FakeEntailment({"e_0_0": bad}), claim("alpha fact", ["s0"], D), {"s0": span("s0")})
    assert result.cited_span_ids == [] and result.derivation is S


def test_integer_probability_is_accepted() -> None:
    result = run(FakeEntailment({"e_0_0": 1}), claim("alpha fact", ["s0"], S), {"s0": span("s0")})
    assert result.derivation is D and result.confidence == 1.0


@pytest.mark.parametrize("answer", [answers(e_0_0=0.9), answers(), None])
def test_allen_conflict_has_precedence(answer: Any) -> None:
    client = FakeEntailment(answer, error=RuntimeError("x") if answer is None else None)
    result = run(client, claim("alpha fact", ["s0"], D), {"s0": span("s0")}, allen_conflict=True)
    assert result.derivation is C


def test_incoming_derivation_is_always_replaced() -> None:
    drafted = claim("alpha fact", ["s0"], C)  # an LLM-drafted conflict is not an Allen conflict
    result = run(FakeEntailment(answers(e_0_0=0.9)), drafted, {"s0": span("s0")})
    assert result.derivation is D


def test_input_claim_is_not_mutated() -> None:
    original = claim(TWO, ["s0", "s1"], D)
    run(FakeEntailment(answers()), original, {"s0": span("s0"), "s1": span("s1")})
    assert original.cited_span_ids == ["s0", "s1"] and original.derivation is D and original.confidence is None


def test_duplicate_proposition_text_is_indexed_separately() -> None:
    result = run(
        FakeEntailment(answers(e_0_0=0.9)), claim("alpha fact. alpha fact", ["s0"]), {"s0": span("s0")}
    )
    assert result.derivation is S  # proposition 1 is not entailed


# --- CallsiteEntailment through callsites.call and a fake JevClient (Req 21.20) ----------


def bool_result(p: float, version: str = "tev1@unit") -> JevBoolResult:
    return JevBoolResult(probability_true=p, confidence=1.0, model_version=version)


class FakeJev:
    def __init__(self, results: Mapping[str, JevResult] | None = None, *, ready: bool = True, fail: bool = False) -> None:
        self.results = dict(results or {})
        self._ready = ready
        self.fail = fail
        self.calls: list[tuple[Any, dict[str, JevQuestion]]] = []

    @property
    def ready(self) -> bool:
        return self._ready

    async def evaluate(
        self, state: dict[str, Any] | str, questions: dict[str, JevQuestion], *, timeout_s: float
    ) -> dict[str, JevResult]:
        self.calls.append((state, questions))
        if not self._ready:
            raise NotReady()
        if self.fail:
            raise RuntimeError("boom")
        return {name: self.results[name] for name in questions}


@pytest.fixture(autouse=True)
def _reset_runtime() -> Iterator[None]:
    callsites.configure(None, "test", environ={})
    yield
    callsites.configure(None, "test", environ={})


def test_callsite_entailment_uses_call_site_and_reads_probabilities() -> None:
    jev = FakeJev({"e_0_0": bool_result(0.9), "e_1_0": bool_result(0.5)})
    callsites.configure(jev, "test", environ={})
    result = run(CallsiteEntailment(), claim(TWO, ["s0"], S), {"s0": span("s0")})
    assert result.derivation is D
    (state, questions), = jev.calls
    assert state["propositions"] == ["alpha fact", "bravo fact"]
    assert sorted(questions) == ["e_0_0", "e_1_0"]
    assert all(q.type == "noul" for q in questions.values())


@pytest.mark.parametrize("mode", ["no_client", "not_ready", "error"])
def test_callsite_entailment_safe_default_is_speculative(mode: str) -> None:
    jev = FakeJev(ready=mode != "not_ready", fail=mode == "error")
    callsites.configure(None if mode == "no_client" else jev, "test", environ={})
    result = run(CallsiteEntailment(), claim("alpha fact", ["s0"], D), {"s0": span("s0")})
    assert result.cited_span_ids == [] and result.derivation is S


def test_callsite_entailment_checks_is_safe_default_before_thresholding() -> None:
    # A safe-default-versioned result must be ignored even if its number would pass 0.50.
    fake_default = bool_result(0.99, SAFE_DEFAULT_MODEL_VERSION)
    callsites.configure(FakeJev({"e_0_0": fake_default}), "test", environ={})
    result = run(CallsiteEntailment(), claim("alpha fact", ["s0"], D), {"s0": span("s0")})
    assert result.cited_span_ids == [] and result.derivation is S


def test_callsite_entailment_ignores_non_bool_results() -> None:
    score = JevScoreResult(value=1.0, level_probabilities=[0.0, 1.0], confidence=1.0, model_version="tev1@unit")
    # callsites.call returns whatever the client gave; a score is not a noul answer
    probabilities = asyncio.run(_ask_with(score))
    assert probabilities == {"e_0_0": 0.0}


async def _ask_with(result: JevResult) -> Mapping[str, float]:
    callsites.configure(FakeJev({"e_0_0": result}), "test", environ={})
    return await CallsiteEntailment().span_entails_claim({"propositions": ["a b"], "spans": [{"span_id": "s0", "text": "t"}]})


def test_callsite_entailment_rejects_malformed_state() -> None:
    with pytest.raises(TypeError):
        asyncio.run(CallsiteEntailment().span_entails_claim({"propositions": "x", "spans": []}))
    with pytest.raises(KeyError):
        asyncio.run(CallsiteEntailment().span_entails_claim({}))
