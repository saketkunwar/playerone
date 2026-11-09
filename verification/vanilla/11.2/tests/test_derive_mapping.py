"""derive: derivation mapping, thresholds, citation removal (Req 11.1 to 11.4, 11.6, 11.7)."""
from __future__ import annotations

import asyncio

import pytest

from capme.csp.models import AuditClaim
from capme.epistemic import derivation
from capme.epistemic.derivation import ENTAILMENT_THRESHOLD, derive, question_name

from helpers import (
    CONFLICT,
    DIRECT,
    MULTI,
    SPECULATIVE,
    FakeEntailment,
    make_claim,
    spans_of,
)


def run(claim, spans, client, **kwargs) -> AuditClaim:
    return asyncio.run(derive(claim, spans, client, **kwargs))


# --- module constants ----------------------------------------------------------------

def test_threshold_is_one_half():
    assert ENTAILMENT_THRESHOLD == 0.50


def test_question_names():
    assert question_name(0, 0) == "e_0_0"
    assert question_name(2, 5) == "e_2_5"
    assert question_name(10, 11) == "e_10_11"


def test_exports():
    assert set(derivation.__all__) == {
        "ENTAILMENT_THRESHOLD",
        "CallsiteEntailment",
        "SpanEntailmentClient",
        "derive",
        "question_name",
    }


# --- DIRECT_EXTRACTION (Req 11.3) -----------------------------------------------------

def test_one_proposition_one_span_entailed_is_direct():
    claim = make_claim("Alpha fact", MULTI, ["s1"])
    out = run(claim, spans_of(s1="Alpha fact is stated"), FakeEntailment({(0, 0): 0.9}))
    assert out.derivation is DIRECT
    assert out.cited_span_ids == ["s1"]


def test_two_propositions_one_span_entails_both_is_direct():
    claim = make_claim("Alpha fact. Beta fact.", SPECULATIVE, ["s1"])
    out = run(claim, spans_of(s1="text"), FakeEntailment({(0, 0): 0.8, (1, 0): 0.7}))
    assert out.derivation is DIRECT
    assert out.cited_span_ids == ["s1"]


def test_two_spans_one_covers_all_is_direct():
    claim = make_claim("Alpha fact. Beta fact.", SPECULATIVE, ["s1", "s2"])
    table = {(0, 0): 0.9, (1, 0): 0.9, (0, 1): 0.9, (1, 1): 0.1}
    out = run(claim, spans_of(s1="t1", s2="t2"), FakeEntailment(table))
    # s2 entails proposition 0 only, so it is kept; s1 covers everything.
    assert out.derivation is DIRECT
    assert out.cited_span_ids == ["s1", "s2"]


def test_two_spans_both_cover_all_is_direct():
    claim = make_claim("Alpha fact. Beta fact.", SPECULATIVE, ["s1", "s2"])
    table = {(0, 0): 0.9, (1, 0): 0.9, (0, 1): 0.6, (1, 1): 0.6}
    out = run(claim, spans_of(s1="t1", s2="t2"), FakeEntailment(table))
    assert out.derivation is DIRECT
    assert out.cited_span_ids == ["s1", "s2"]


def test_direct_with_three_propositions():
    claim = make_claim("One fact. Two fact. Three fact.", SPECULATIVE, ["s1"])
    table = {(0, 0): 0.6, (1, 0): 0.7, (2, 0): 0.8}
    out = run(claim, spans_of(s1="t"), FakeEntailment(table))
    assert out.derivation is DIRECT


def test_direct_when_the_covering_span_is_the_second():
    claim = make_claim("Alpha fact. Beta fact.", SPECULATIVE, ["s1", "s2"])
    table = {(0, 0): 0.9, (1, 0): 0.1, (0, 1): 0.9, (1, 1): 0.9}
    out = run(claim, spans_of(s1="t1", s2="t2"), FakeEntailment(table))
    assert out.derivation is DIRECT


# --- MULTI_HOP_INFERENCE (Req 11.4) ---------------------------------------------------

def test_two_spans_union_covers_all_is_multi_hop():
    claim = make_claim("Alpha fact. Beta fact.", DIRECT, ["s1", "s2"])
    table = {(0, 0): 0.9, (1, 0): 0.1, (0, 1): 0.1, (1, 1): 0.9}
    out = run(claim, spans_of(s1="t1", s2="t2"), FakeEntailment(table))
    assert out.derivation is MULTI
    assert out.cited_span_ids == ["s1", "s2"]


def test_three_spans_union_covers_all_is_multi_hop():
    claim = make_claim("One fact. Two fact. Three fact.", DIRECT, ["s1", "s2", "s3"])
    table = {(0, 0): 0.9, (1, 1): 0.9, (2, 2): 0.9}
    out = run(claim, spans_of(s1="a", s2="b", s3="c"), FakeEntailment(table))
    assert out.derivation is MULTI
    assert out.cited_span_ids == ["s1", "s2", "s3"]


def test_overlapping_partial_spans_covering_union_is_multi_hop():
    claim = make_claim("One fact. Two fact. Three fact.", DIRECT, ["s1", "s2"])
    table = {(0, 0): 0.9, (1, 0): 0.9, (1, 1): 0.9, (2, 1): 0.9}
    out = run(claim, spans_of(s1="a", s2="b"), FakeEntailment(table))
    assert out.derivation is MULTI


def test_multi_hop_with_clause_coordinated_propositions():
    claim = make_claim("Sales grew, and profit fell", DIRECT, ["s1", "s2"])
    table = {(0, 0): 0.9, (1, 1): 0.9}
    out = run(claim, spans_of(s1="Sales grew a lot", s2="Profit fell"), FakeEntailment(table))
    assert out.derivation is MULTI


# --- SPECULATIVE_EXTRAPOLATION (Req 11.6) -------------------------------------------

def test_partial_overlap_is_speculative_and_keeps_the_citation():
    claim = make_claim("Alpha fact. Beta fact.", DIRECT, ["s1"])
    out = run(claim, spans_of(s1="t"), FakeEntailment({(0, 0): 0.9, (1, 0): 0.1}))
    assert out.derivation is SPECULATIVE
    assert out.cited_span_ids == ["s1"]


def test_two_spans_union_misses_one_proposition_is_speculative():
    claim = make_claim("One fact. Two fact. Three fact.", DIRECT, ["s1", "s2"])
    table = {(0, 0): 0.9, (1, 1): 0.9}
    out = run(claim, spans_of(s1="a", s2="b"), FakeEntailment(table))
    assert out.derivation is SPECULATIVE
    assert out.cited_span_ids == ["s1", "s2"]


def test_second_proposition_entailed_only_is_speculative():
    claim = make_claim("Alpha fact. Beta fact.", DIRECT, ["s1"])
    out = run(claim, spans_of(s1="t"), FakeEntailment({(0, 0): 0.0, (1, 0): 0.9}))
    assert out.derivation is SPECULATIVE
    assert out.cited_span_ids == ["s1"]


# --- entailment threshold boundary (Req 11.2) ------------------------------------------

@pytest.mark.parametrize("probability", [0.5, 0.50000001, 0.51, 0.75, 0.99, 1.0])
def test_probability_at_or_above_threshold_entails(probability):
    claim = make_claim("Alpha fact", SPECULATIVE, ["s1"])
    out = run(claim, spans_of(s1="t"), FakeEntailment({(0, 0): probability}))
    assert out.cited_span_ids == ["s1"]
    assert out.derivation is DIRECT


@pytest.mark.parametrize("probability", [0.0, 0.1, 0.49, 0.4999, 0.49999999, 0.4999999999999999])
def test_probability_below_threshold_removes_the_citation(probability):
    claim = make_claim("Alpha fact", DIRECT, ["s1"])
    out = run(claim, spans_of(s1="t"), FakeEntailment({(0, 0): probability}))
    assert out.cited_span_ids == []
    assert out.derivation is SPECULATIVE


def test_threshold_applies_per_proposition():
    claim = make_claim("Alpha fact. Beta fact.", DIRECT, ["s1"])
    out = run(claim, spans_of(s1="t"), FakeEntailment({(0, 0): 0.5, (1, 0): 0.49}))
    assert out.derivation is SPECULATIVE
    assert out.cited_span_ids == ["s1"]
    out = run(claim, spans_of(s1="t"), FakeEntailment({(0, 0): 0.5, (1, 0): 0.5}))
    assert out.derivation is DIRECT


def test_integer_probabilities_are_accepted():
    claim = make_claim("Alpha fact", SPECULATIVE, ["s1"])
    assert run(claim, spans_of(s1="t"), FakeEntailment({(0, 0): 1})).derivation is DIRECT
    assert run(claim, spans_of(s1="t"), FakeEntailment({(0, 0): 0})).cited_span_ids == []


# --- citation removal (Req 11.2, 11.7) ---------------------------------------------------

def test_irrelevant_span_is_removed_and_the_relevant_one_judges_the_claim():
    """Req 11.2 / Amendment A: drop the citation, judge on the remaining spans."""
    claim = make_claim("Alpha fact", SPECULATIVE, ["good", "bad"])
    table = {(0, 0): 0.9, (0, 1): 0.1}
    out = run(claim, spans_of(good="t1", bad="t2"), FakeEntailment(table))
    assert out.cited_span_ids == ["good"]
    assert out.derivation is DIRECT


def test_irrelevant_span_is_removed_from_the_front():
    claim = make_claim("Alpha fact", SPECULATIVE, ["bad", "good"])
    table = {(0, 0): 0.1, (0, 1): 0.9}
    out = run(claim, spans_of(good="t1", bad="t2"), FakeEntailment(table))
    assert out.cited_span_ids == ["good"]
    assert out.derivation is DIRECT


def test_irrelevant_span_removed_leaves_multi_hop_from_remaining_spans():
    claim = make_claim("Alpha fact. Beta fact.", SPECULATIVE, ["a", "b", "bad"])
    table = {(0, 0): 0.9, (1, 1): 0.9, (0, 2): 0.2, (1, 2): 0.2}
    out = run(claim, spans_of(a="1", b="2", bad="3"), FakeEntailment(table))
    assert out.cited_span_ids == ["a", "b"]
    assert out.derivation is MULTI


def test_removed_span_does_not_count_towards_coverage():
    claim = make_claim("Alpha fact. Beta fact.", DIRECT, ["a", "bad"])
    table = {(0, 0): 0.9, (1, 0): 0.1, (0, 1): 0.1, (1, 1): 0.4}
    out = run(claim, spans_of(a="1", bad="2"), FakeEntailment(table))
    assert out.cited_span_ids == ["a"]
    assert out.derivation is SPECULATIVE


def test_all_spans_removed_gives_speculative_and_empty_citations():
    claim = make_claim("Alpha fact", DIRECT, ["s1", "s2"])
    table = {(0, 0): 0.1, (0, 1): 0.2}
    out = run(claim, spans_of(s1="a", s2="b"), FakeEntailment(table))
    assert out.cited_span_ids == []
    assert out.derivation is SPECULATIVE


def test_span_disjoint_from_the_claim_is_removed():
    # Req 11.7: every proposition below threshold means the span is disjoint.
    claim = make_claim("Alpha fact. Beta fact.", DIRECT, ["s1"])
    table = {(0, 0): 0.0, (1, 0): 0.49}
    out = run(claim, spans_of(s1="t"), FakeEntailment(table))
    assert out.cited_span_ids == []
    assert out.derivation is SPECULATIVE


def test_cited_order_is_preserved_after_removal():
    claim = make_claim("One fact. Two fact. Three fact.", SPECULATIVE, ["c", "x", "a", "y", "b"])
    spans = spans_of(a="1", b="2", c="3", x="4", y="5")
    table = {(0, 0): 0.9, (1, 2): 0.9, (2, 4): 0.9, (0, 1): 0.0, (0, 3): 0.0}
    out = run(claim, spans, FakeEntailment(table))
    assert out.cited_span_ids == ["c", "a", "b"]


def test_no_citations_gives_speculative():
    claim = make_claim("Alpha fact", DIRECT, [])
    client = FakeEntailment({(0, 0): 1.0})
    out = run(claim, {}, client)
    assert out.derivation is SPECULATIVE
    assert out.cited_span_ids == []
    assert client.calls == []  # nothing to ask


# --- cited spans that cannot be verified ---------------------------------------------------

def test_unknown_span_id_is_removed_and_classifier_not_called_when_nothing_is_left():
    claim = make_claim("Alpha fact", DIRECT, ["ghost"])
    client = FakeEntailment({(0, 0): 1.0})
    out = run(claim, {}, client)
    assert out.cited_span_ids == []
    assert out.derivation is SPECULATIVE
    assert client.calls == []


@pytest.mark.parametrize("text", [None, ""])
def test_span_without_text_is_removed_and_classifier_not_called(text):
    claim = make_claim("Alpha fact", DIRECT, ["s1"])
    client = FakeEntailment({(0, 0): 1.0})
    out = run(claim, spans_of(s1=text), client)
    assert out.cited_span_ids == []
    assert out.derivation is SPECULATIVE
    assert client.calls == []


def test_span_without_text_among_good_spans_is_removed():
    claim = make_claim("Alpha fact", DIRECT, ["a", "empty", "b"])
    out = run(
        claim,
        spans_of(a="x", empty=None, b="y"),
        FakeEntailment({(0, 0): 0.9, (0, 1): 0.9}),
    )
    assert out.cited_span_ids == ["a", "b"]


def test_unknown_span_among_good_spans_is_removed():
    claim = make_claim("Alpha fact", DIRECT, ["ghost", "a"])
    out = run(claim, spans_of(a="x"), FakeEntailment({(0, 0): 0.9}))
    assert out.cited_span_ids == ["a"]


def test_classifier_indices_refer_to_spans_that_have_text():
    claim = make_claim("Alpha fact", SPECULATIVE, ["a", "empty", "b"])
    client = FakeEntailment({(0, 0): 0.9, (0, 1): 0.0})
    out = run(claim, spans_of(a="x", empty=None, b="y"), client)
    # index 1 is "b" (the span without text was never sent), and it is below threshold.
    assert out.cited_span_ids == ["a"]
    assert [s["span_id"] for s in client.calls[0]["spans"]] == ["a", "b"]


# --- what is sent to the classifier ----------------------------------------------------------

def test_state_has_propositions_and_span_texts():
    claim = make_claim("Alpha fact. Beta fact.", DIRECT, ["s1", "s2"])
    client = FakeEntailment({(0, 0): 0.9})
    run(claim, spans_of(s1="first text", s2="second text"), client)
    assert len(client.calls) == 1
    state = client.calls[0]
    assert state["propositions"] == ["Alpha fact", "Beta fact"]
    assert state["spans"] == [
        {"span_id": "s1", "text": "first text"},
        {"span_id": "s2", "text": "second text"},
    ]


def test_classifier_called_once_for_many_spans_and_propositions():
    claim = make_claim("One fact. Two fact. Three fact.", DIRECT, ["a", "b", "c", "d"])
    client = FakeEntailment(default=0.9)
    run(claim, spans_of(a="1", b="2", c="3", d="4"), client)
    assert len(client.calls) == 1


def test_single_word_statement_is_one_proposition():
    claim = make_claim("Yes", DIRECT, ["s1"])
    client = FakeEntailment({(0, 0): 0.9})
    out = run(claim, spans_of(s1="t"), client)
    assert client.calls[0]["propositions"] == ["Yes"]
    assert out.derivation is DIRECT


def test_missing_answer_key_counts_as_zero():
    claim = make_claim("Alpha fact. Beta fact.", DIRECT, ["s1"])
    out = run(claim, spans_of(s1="t"), FakeEntailment({(0, 0): 0.9}))  # no e_1_0
    assert out.derivation is SPECULATIVE
    assert out.cited_span_ids == ["s1"]


def test_empty_answer_removes_every_citation():
    claim = make_claim("Alpha fact", DIRECT, ["s1"])
    out = run(claim, spans_of(s1="t"), FakeEntailment())
    assert out.cited_span_ids == []
    assert out.derivation is SPECULATIVE


def test_extra_answer_keys_are_ignored():
    claim = make_claim("Alpha fact", DIRECT, ["s1"])
    out = run(claim, spans_of(s1="t"), FakeEntailment({(0, 0): 0.9, "e_5_5": 1.0, "other": 1.0}))
    assert out.derivation is DIRECT


# --- the returned claim ------------------------------------------------------------------

def test_statement_is_preserved():
    claim = make_claim("Alpha fact. Beta fact.", DIRECT, ["s1"])
    out = run(claim, spans_of(s1="t"), FakeEntailment(default=0.9))
    assert out.statement == "Alpha fact. Beta fact."


def test_input_claim_is_not_mutated():
    claim = make_claim("Alpha fact", DIRECT, ["s1", "s2"], confidence=0.123)
    before = claim.model_copy(deep=True)
    run(claim, spans_of(s1="a", s2="b"), FakeEntailment({(0, 0): 0.9, (0, 1): 0.0}))
    assert claim == before


def test_returns_an_audit_claim():
    out = run(make_claim("Alpha fact", DIRECT, ["s1"]), spans_of(s1="t"), FakeEntailment(default=1.0))
    assert isinstance(out, AuditClaim)


@pytest.mark.parametrize("incoming", [DIRECT, MULTI, SPECULATIVE])
def test_drafted_derivation_is_replaced_by_the_computed_one(incoming):
    claim = make_claim("Alpha fact", incoming, ["s1"])
    out = run(claim, spans_of(s1="t"), FakeEntailment({(0, 0): 0.9}))
    assert out.derivation is DIRECT


@pytest.mark.parametrize("incoming", [DIRECT, MULTI, SPECULATIVE])
def test_drafted_derivation_is_replaced_when_nothing_entails(incoming):
    claim = make_claim("Alpha fact", incoming, ["s1"])
    out = run(claim, spans_of(s1="t"), FakeEntailment({(0, 0): 0.0}))
    assert out.derivation is SPECULATIVE


def test_drafted_confidence_is_discarded():
    claim = make_claim("Alpha fact", DIRECT, ["s1"], confidence=0.99)
    out = run(claim, spans_of(s1="t"), FakeEntailment({(0, 0): 0.6}))
    assert out.confidence == pytest.approx(0.6)


def test_drafted_confidence_is_replaced_by_zero_when_no_span_remains():
    claim = make_claim("Alpha fact", DIRECT, ["s1"], confidence=0.99)
    out = run(claim, spans_of(s1="t"), FakeEntailment({(0, 0): 0.2}))
    assert out.confidence == 0.0


def test_extra_spans_in_the_mapping_are_ignored():
    claim = make_claim("Alpha fact", DIRECT, ["s1"])
    client = FakeEntailment({(0, 0): 0.9})
    run(claim, spans_of(s1="t", s2="unused", s3="unused too"), client)
    assert [s["span_id"] for s in client.calls[0]["spans"]] == ["s1"]


def test_derive_is_a_coroutine_function():
    assert asyncio.iscoroutinefunction(derive)
