"""derive: classifier unavailable or invalid output, safe defaults (Req 11.5, 21.17)."""
from __future__ import annotations

import asyncio
import math

import pytest

from capme.epistemic.derivation import derive

from helpers import (
    CONFLICT,
    DIRECT,
    MULTI,
    SPECULATIVE,
    FakeEntailment,
    make_claim,
    spans_of,
)


def run(claim, spans, client, **kwargs):
    return asyncio.run(derive(claim, spans, client, **kwargs))


EXCEPTIONS = [
    RuntimeError("down"),
    ValueError("bad"),
    TypeError("bad"),
    KeyError("k"),
    ConnectionError("refused"),
    TimeoutError("slow"),
    asyncio.TimeoutError(),
    OSError("io"),
    Exception("generic"),
    ZeroDivisionError(),
]


@pytest.mark.parametrize("error", EXCEPTIONS, ids=lambda e: type(e).__name__)
def test_classifier_exception_gives_speculative_and_drops_citations(error):
    claim = make_claim("Alpha fact", DIRECT, ["s1", "s2"])
    out = run(claim, spans_of(s1="a", s2="b"), FakeEntailment(raises=error))
    assert out.derivation is SPECULATIVE
    assert out.cited_span_ids == []
    assert out.confidence == 0.0


@pytest.mark.parametrize("incoming", [DIRECT, MULTI, SPECULATIVE])
def test_classifier_exception_replaces_any_drafted_derivation(incoming):
    claim = make_claim("Alpha fact", incoming, ["s1"])
    out = run(claim, spans_of(s1="a"), FakeEntailment(raises=RuntimeError("down")))
    assert out.derivation is SPECULATIVE


def test_classifier_exception_does_not_propagate():
    claim = make_claim("Alpha fact", DIRECT, ["s1"])
    out = run(claim, spans_of(s1="a"), FakeEntailment(raises=RuntimeError("down")))
    assert out.statement == "Alpha fact"


def test_classifier_exception_keeps_the_statement():
    claim = make_claim("Alpha fact. Beta fact.", DIRECT, ["s1"])
    out = run(claim, spans_of(s1="a"), FakeEntailment(raises=RuntimeError("down")))
    assert out.statement == "Alpha fact. Beta fact."


@pytest.mark.parametrize("answer", [[("e_0_0", 0.9)], [0.9], "e_0_0", 0.9, 1, True, object()])
def test_non_mapping_answer_is_unavailable(answer):
    claim = make_claim("Alpha fact", DIRECT, ["s1"])
    out = run(claim, spans_of(s1="a"), FakeEntailment(answer=answer))
    assert out.derivation is SPECULATIVE
    assert out.cited_span_ids == []
    assert out.confidence == 0.0


def test_none_answer_is_unavailable():
    class NoneClient:
        async def span_entails_claim(self, state):
            return None

    claim = make_claim("Alpha fact", DIRECT, ["s1"])
    out = run(claim, spans_of(s1="a"), NoneClient())
    assert out.derivation is SPECULATIVE
    assert out.cited_span_ids == []


def test_failure_only_after_a_single_call():
    client = FakeEntailment(raises=RuntimeError("down"))
    run(make_claim("Alpha fact", DIRECT, ["s1", "s2"]), spans_of(s1="a", s2="b"), client)
    assert len(client.calls) == 1


# --- unusable probabilities are the safe default 0.0 ------------------------------------

BAD_VALUES = [
    float("nan"),
    float("inf"),
    float("-inf"),
    -0.1,
    -1,
    1.0000001,
    1.5,
    2,
    100,
    "0.9",
    "high",
    None,
    True,
    False,
    [0.9],
    {"p": 0.9},
    (0.9,),
]


@pytest.mark.parametrize("value", BAD_VALUES, ids=repr)
def test_unusable_probability_counts_as_zero(value):
    claim = make_claim("Alpha fact", DIRECT, ["s1"])
    out = run(claim, spans_of(s1="a"), FakeEntailment({"e_0_0": value}))
    assert out.cited_span_ids == []
    assert out.derivation is SPECULATIVE
    assert out.confidence == 0.0


@pytest.mark.parametrize("value", BAD_VALUES, ids=repr)
def test_unusable_probability_does_not_hide_a_good_one(value):
    claim = make_claim("Alpha fact", DIRECT, ["bad", "good"])
    table = {"e_0_0": value, "e_0_1": 0.8}
    out = run(claim, spans_of(bad="a", good="b"), FakeEntailment(table))
    assert out.cited_span_ids == ["good"]
    assert out.confidence == pytest.approx(0.8)


@pytest.mark.parametrize("value", [0.0, 1.0, 0.5, 1, 0])
def test_boundary_probabilities_are_usable(value):
    claim = make_claim("Alpha fact", DIRECT, ["s1"])
    out = run(claim, spans_of(s1="a"), FakeEntailment({"e_0_0": value}))
    assert out.cited_span_ids == (["s1"] if value >= 0.5 else [])


def test_a_confidence_never_nan_even_with_nan_probabilities():
    claim = make_claim("Alpha fact. Beta fact.", DIRECT, ["s1"])
    table = {"e_0_0": 0.9, "e_1_0": float("nan")}
    out = run(claim, spans_of(s1="a"), FakeEntailment(table))
    assert not math.isnan(out.confidence)
    assert out.confidence == pytest.approx(0.45)


# --- allen_conflict does not depend on classifier availability ---------------------------

def test_conflict_wins_over_classifier_exception():
    claim = make_claim("Alpha fact", DIRECT, ["s1"])
    out = run(claim, spans_of(s1="a"), FakeEntailment(raises=RuntimeError("x")), allen_conflict=True)
    assert out.derivation is CONFLICT
    assert out.cited_span_ids == []


def test_conflict_wins_over_non_mapping_answer():
    claim = make_claim("Alpha fact", DIRECT, ["s1"])
    out = run(claim, spans_of(s1="a"), FakeEntailment(answer=[1]), allen_conflict=True)
    assert out.derivation is CONFLICT
