"""derive: claim.confidence = mean_i max_j prob(i, j) over the remaining spans (design component 10)."""
from __future__ import annotations

import asyncio

import pytest

from capme.epistemic.derivation import derive

from helpers import DIRECT, FakeEntailment, make_claim, spans_of


def run(claim, spans, client, **kwargs):
    return asyncio.run(derive(claim, spans, client, **kwargs))


def test_single_proposition_single_span():
    out = run(make_claim("Alpha fact", DIRECT, ["s1"]), spans_of(s1="t"), FakeEntailment({(0, 0): 0.8}))
    assert out.confidence == pytest.approx(0.8)


@pytest.mark.parametrize("p", [0.5, 0.55, 0.6, 0.7, 0.85, 0.99, 1.0])
def test_confidence_equals_probability_for_single_pair(p):
    out = run(make_claim("Alpha fact", DIRECT, ["s1"]), spans_of(s1="t"), FakeEntailment({(0, 0): p}))
    assert out.confidence == pytest.approx(p)


def test_max_over_spans_for_one_proposition():
    claim = make_claim("Alpha fact", DIRECT, ["a", "b"])
    out = run(claim, spans_of(a="1", b="2"), FakeEntailment({(0, 0): 0.6, (0, 1): 0.9}))
    assert out.confidence == pytest.approx(0.9)


def test_mean_over_propositions():
    claim = make_claim("Alpha fact. Beta fact.", DIRECT, ["s1"])
    out = run(claim, spans_of(s1="t"), FakeEntailment({(0, 0): 0.9, (1, 0): 0.7}))
    assert out.confidence == pytest.approx(0.8)


def test_mean_of_max_with_two_spans_and_two_propositions():
    claim = make_claim("Alpha fact. Beta fact.", DIRECT, ["a", "b"])
    table = {(0, 0): 0.9, (0, 1): 0.6, (1, 0): 0.2, (1, 1): 0.7}
    out = run(claim, spans_of(a="1", b="2"), FakeEntailment(table))
    assert out.confidence == pytest.approx((0.9 + 0.7) / 2)


def test_below_threshold_probability_of_unentailed_proposition_still_counts():
    claim = make_claim("Alpha fact. Beta fact.", DIRECT, ["s1"])
    out = run(claim, spans_of(s1="t"), FakeEntailment({(0, 0): 0.8, (1, 0): 0.3}))
    assert out.confidence == pytest.approx(0.55)


def test_unentailed_proposition_without_answer_counts_as_zero():
    claim = make_claim("Alpha fact. Beta fact.", DIRECT, ["s1"])
    out = run(claim, spans_of(s1="t"), FakeEntailment({(0, 0): 0.8}))
    assert out.confidence == pytest.approx(0.4)


def test_three_propositions_mean():
    claim = make_claim("One fact. Two fact. Three fact.", DIRECT, ["s1"])
    table = {(0, 0): 0.9, (1, 0): 0.6, (2, 0): 0.3}
    out = run(claim, spans_of(s1="t"), FakeEntailment(table))
    assert out.confidence == pytest.approx(0.6)


def test_confidence_uses_only_the_remaining_spans():
    claim = make_claim("Alpha fact. Beta fact.", DIRECT, ["keep", "drop"])
    table = {
        (0, 0): 0.9, (1, 0): 0.1,   # kept span
        (0, 1): 0.2, (1, 1): 0.45,  # removed span: every probability below 0.50
    }
    out = run(claim, spans_of(keep="1", drop="2"), FakeEntailment(table))
    assert out.cited_span_ids == ["keep"]
    assert out.confidence == pytest.approx((0.9 + 0.1) / 2)


def test_confidence_is_zero_when_no_span_remains():
    claim = make_claim("Alpha fact", DIRECT, ["s1", "s2"])
    out = run(claim, spans_of(s1="a", s2="b"), FakeEntailment({(0, 0): 0.4, (0, 1): 0.3}))
    assert out.confidence == 0.0


def test_confidence_is_zero_without_citations():
    out = run(make_claim("Alpha fact", DIRECT, []), {}, FakeEntailment())
    assert out.confidence == 0.0


def test_confidence_is_zero_when_cited_spans_have_no_text():
    out = run(make_claim("Alpha fact", DIRECT, ["s1"]), spans_of(s1=None), FakeEntailment())
    assert out.confidence == 0.0


def test_confidence_is_zero_on_classifier_failure():
    out = run(
        make_claim("Alpha fact", DIRECT, ["s1"]),
        spans_of(s1="t"),
        FakeEntailment(raises=RuntimeError("down")),
    )
    assert out.confidence == 0.0


def test_confidence_is_one_for_certain_entailment():
    claim = make_claim("Alpha fact. Beta fact.", DIRECT, ["s1"])
    out = run(claim, spans_of(s1="t"), FakeEntailment({(0, 0): 1.0, (1, 0): 1.0}))
    assert out.confidence == 1.0


def test_confidence_stays_within_unit_interval():
    claim = make_claim("One fact. Two fact. Three fact.", DIRECT, ["a", "b", "c"])
    out = run(claim, spans_of(a="1", b="2", c="3"), FakeEntailment(default=1.0))
    assert out.confidence is not None
    assert 0.0 <= out.confidence <= 1.0


def test_confidence_is_always_set():
    out = run(make_claim("Alpha fact", DIRECT, ["s1"]), spans_of(s1="t"), FakeEntailment({(0, 0): 0.7}))
    assert out.confidence is not None


def test_confidence_with_allen_conflict_is_still_computed():
    claim = make_claim("Alpha fact", DIRECT, ["s1"])
    out = run(claim, spans_of(s1="t"), FakeEntailment({(0, 0): 0.7}), allen_conflict=True)
    assert out.confidence == pytest.approx(0.7)


def test_confidence_does_not_depend_on_citation_order():
    table = {(0, 0): 0.6, (0, 1): 0.9, (1, 0): 0.8, (1, 1): 0.1}
    a = run(
        make_claim("Alpha fact. Beta fact.", DIRECT, ["a", "b"]),
        spans_of(a="1", b="2"),
        FakeEntailment(table),
    )
    swapped = {(0, 1): 0.6, (0, 0): 0.9, (1, 1): 0.8, (1, 0): 0.1}
    b = run(
        make_claim("Alpha fact. Beta fact.", DIRECT, ["b", "a"]),
        spans_of(a="1", b="2"),
        FakeEntailment(swapped),
    )
    assert a.confidence == pytest.approx(b.confidence)


def test_confidence_with_second_removed_span_among_three():
    claim = make_claim("Alpha fact", DIRECT, ["a", "bad", "c"])
    table = {(0, 0): 0.55, (0, 1): 0.45, (0, 2): 0.65}
    out = run(claim, spans_of(a="1", bad="2", c="3"), FakeEntailment(table))
    assert out.cited_span_ids == ["a", "c"]
    assert out.confidence == pytest.approx(0.65)
