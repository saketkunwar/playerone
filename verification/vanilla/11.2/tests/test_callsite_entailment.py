"""CallsiteEntailment, the production SpanEntailmentClient (Req 21.5, 21.6, 21.13, 21.17).

The classifier transport is a small in-process fake behind ``capme.jev.callsites``; no
network, no Ollama and no tev1 are used.
"""
from __future__ import annotations

import asyncio

import pytest

from capme.epistemic.derivation import CallsiteEntailment, derive
from capme.jev import callsites
from capme.jev.client import (
    SAFE_DEFAULT_MODEL_VERSION,
    JevBoolResult,
    JevScoreResult,
    is_safe_default,
)

from helpers import (
    CONFLICT,
    DIRECT,
    MULTI,
    SPECULATIVE,
    FakeJevClient,
    bool_result,
    make_claim,
    spans_of,
)


def state(propositions, span_ids):
    return {
        "propositions": list(propositions),
        "spans": [{"span_id": s, "text": f"text of {s}"} for s in span_ids],
    }


def entail(client_state, fake, environ=None):
    callsites.configure(fake, "test", environ=environ or {})
    return asyncio.run(CallsiteEntailment().span_entails_claim(client_state))


def test_answers_are_passed_through():
    fake = FakeJevClient({"e_0_0": 0.9, "e_0_1": 0.2})
    out = entail(state(["Alpha fact"], ["s1", "s2"]), fake)
    assert out == {"e_0_0": 0.9, "e_0_1": 0.2}


def test_one_question_per_proposition_span_pair():
    fake = FakeJevClient(default=0.7)
    out = entail(state(["A a", "B b", "C c"], ["s1", "s2"]), fake)
    assert set(out) == {f"e_{i}_{j}" for i in range(3) for j in range(2)}
    assert len(fake.calls) == 1  # one batch, one call (Req 21.5)


def test_questions_are_noul_with_instructions():
    fake = FakeJevClient(default=0.7)
    entail(state(["A a"], ["s1", "s2"]), fake)
    _, questions = fake.calls[0]
    assert list(questions) == ["e_0_0", "e_0_1"]
    assert all(q.type == "noul" for q in questions.values())
    assert "span 1" in questions["e_0_1"].instructions
    assert "proposition 0" in questions["e_0_1"].instructions


def test_state_is_forwarded_to_the_classifier():
    fake = FakeJevClient(default=0.7)
    s = state(["A a"], ["s1"])
    entail(s, fake)
    assert fake.calls[0][0] == s


def test_returned_probabilities_are_floats():
    out = entail(state(["A a"], ["s1"]), FakeJevClient({"e_0_0": 1.0}))
    assert isinstance(out["e_0_0"], float)


def test_no_propositions_or_no_spans_makes_no_call():
    fake = FakeJevClient(default=0.9)
    assert entail(state([], ["s1"]), fake) == {}
    assert entail(state(["A a"], []), fake) == {}
    assert fake.calls == []


# --- safe defaults (Req 21.6, 21.13, 21.17) ------------------------------------------

def test_client_not_ready_gives_zero_without_sending():
    fake = FakeJevClient(default=0.9, ready=False)
    out = entail(state(["A a"], ["s1", "s2"]), fake)
    assert out == {"e_0_0": 0.0, "e_0_1": 0.0}
    assert fake.calls == []


def test_no_client_configured_gives_zero():
    callsites.configure(None, "test", environ={})
    out = asyncio.run(CallsiteEntailment().span_entails_claim(state(["A a"], ["s1"])))
    assert out == {"e_0_0": 0.0}


@pytest.mark.parametrize("error", [RuntimeError("x"), ConnectionError("c"), ValueError("v")])
def test_client_error_gives_zero_for_every_question(error):
    fake = FakeJevClient(raises=error)
    out = entail(state(["A a", "B b"], ["s1", "s2"]), fake)
    assert out == {f"e_{i}_{j}": 0.0 for i in range(2) for j in range(2)}


def test_timeout_gives_zero_for_every_question():
    fake = FakeJevClient(default=0.9, delay_s=1.0)
    out = entail(
        state(["A a"], ["s1"]), fake, environ={"CAPME_JEV_TIMEOUT_SPAN_ENTAILMENT_MS": "20"}
    )
    assert out == {"e_0_0": 0.0}


def test_missing_answer_for_one_question_gives_zero_for_the_whole_batch():
    fake = FakeJevClient({"e_0_0": 0.9})  # no e_0_1
    out = entail(state(["A a"], ["s1", "s2"]), fake)
    assert out == {"e_0_0": 0.0, "e_0_1": 0.0}


def test_invalid_answer_gives_zero_for_the_whole_batch():
    bad = JevBoolResult.model_construct(probability_true=1.5, confidence=0.9, model_version="m")
    fake = FakeJevClient(override={"e_0_0": bool_result(0.9), "e_0_1": bad})
    out = entail(state(["A a"], ["s1", "s2"]), fake)
    assert out == {"e_0_0": 0.0, "e_0_1": 0.0}


def test_degraded_span_entailment_uses_the_safe_default():
    fake = FakeJevClient(default=0.9)
    callsites.configure(fake, "test", environ={})
    callsites.mark_degraded("e_0_0")
    out = asyncio.run(CallsiteEntailment().span_entails_claim(state(["A a"], ["s1"])))
    assert out == {"e_0_0": 0.0}
    assert fake.calls == []


def test_a_safe_default_marked_answer_from_the_client_counts_as_zero():
    forged = JevBoolResult(probability_true=0.95, confidence=0.9, model_version=SAFE_DEFAULT_MODEL_VERSION)
    fake = FakeJevClient(override={"e_0_0": forged})
    assert entail(state(["A a"], ["s1"]), fake) == {"e_0_0": 0.0}


def test_a_non_bool_answer_counts_as_zero():
    score = JevScoreResult(value=0.9, level_probabilities=[0.1, 0.9], confidence=0.9, model_version="m")
    fake = FakeJevClient(override={"e_0_0": score})
    assert entail(state(["A a"], ["s1"]), fake) == {"e_0_0": 0.0}


def test_span_entailment_site_default_is_probability_zero():
    default = callsites.site_definition("span_entailment").default_for("e_3_4")
    assert is_safe_default(default)
    assert getattr(default, "value", getattr(default, "probability_true", None)) == 0.0


def test_span_entailment_timeouts_by_environment():
    callsites.configure(None, "test", environ={})
    assert callsites.timeout_ms("span_entailment") == 1000
    callsites.configure(None, "dev", environ={})
    assert callsites.timeout_ms("span_entailment") == 1000
    callsites.configure(None, "prod", environ={})
    assert callsites.timeout_ms("span_entailment") == 300


# --- state validation ------------------------------------------------------------------

@pytest.mark.parametrize(
    "bad_state",
    [
        {"propositions": "Alpha fact", "spans": []},
        {"propositions": [], "spans": "s1"},
        {"propositions": None, "spans": []},
        {"propositions": ("A a",), "spans": []},
        {"propositions": [], "spans": {"s1": "t"}},
    ],
)
def test_state_needs_lists(bad_state):
    with pytest.raises(TypeError):
        asyncio.run(CallsiteEntailment().span_entails_claim(bad_state))


@pytest.mark.parametrize("bad_state", [{}, {"propositions": []}, {"spans": []}])
def test_state_needs_both_keys(bad_state):
    with pytest.raises(KeyError):
        asyncio.run(CallsiteEntailment().span_entails_claim(bad_state))


# --- derive through the real call-site path ---------------------------------------------

def run_derive(claim, spans, fake, **kwargs):
    callsites.configure(fake, "test", environ=kwargs.pop("environ", {}))
    return asyncio.run(derive(claim, spans, CallsiteEntailment(), **kwargs))


def test_derive_direct_through_callsite():
    claim = make_claim("Alpha fact", SPECULATIVE, ["s1"])
    out = run_derive(claim, spans_of(s1="t"), FakeJevClient({"e_0_0": 0.9}))
    assert out.derivation is DIRECT
    assert out.cited_span_ids == ["s1"]
    assert out.confidence == pytest.approx(0.9)


def test_derive_multi_hop_through_callsite():
    claim = make_claim("Alpha fact. Beta fact.", DIRECT, ["a", "b"])
    fake = FakeJevClient({"e_0_0": 0.9, "e_0_1": 0.1, "e_1_0": 0.1, "e_1_1": 0.9})
    out = run_derive(claim, spans_of(a="1", b="2"), fake)
    assert out.derivation is MULTI


def test_derive_threshold_boundary_through_callsite():
    claim = make_claim("Alpha fact", DIRECT, ["s1"])
    assert run_derive(claim, spans_of(s1="t"), FakeJevClient({"e_0_0": 0.5})).cited_span_ids == ["s1"]
    assert run_derive(claim, spans_of(s1="t"), FakeJevClient({"e_0_0": 0.4999})).cited_span_ids == []


def test_derive_when_classifier_not_ready_removes_citations():
    claim = make_claim("Alpha fact", DIRECT, ["s1"])
    out = run_derive(claim, spans_of(s1="t"), FakeJevClient(default=0.9, ready=False))
    assert out.derivation is SPECULATIVE
    assert out.cited_span_ids == []
    assert out.confidence == 0.0


def test_derive_when_classifier_raises_removes_citations():
    claim = make_claim("Alpha fact", DIRECT, ["s1", "s2"])
    out = run_derive(claim, spans_of(s1="a", s2="b"), FakeJevClient(raises=RuntimeError("down")))
    assert out.derivation is SPECULATIVE
    assert out.cited_span_ids == []


def test_derive_when_classifier_times_out_removes_citations():
    claim = make_claim("Alpha fact", DIRECT, ["s1"])
    fake = FakeJevClient(default=0.9, delay_s=1.0)
    out = run_derive(
        claim, spans_of(s1="t"), fake, environ={"CAPME_JEV_TIMEOUT_SPAN_ENTAILMENT_MS": "20"}
    )
    assert out.derivation is SPECULATIVE
    assert out.cited_span_ids == []


def test_derive_with_allen_conflict_when_classifier_not_ready():
    claim = make_claim("Alpha fact", DIRECT, ["s1"])
    out = run_derive(
        claim, spans_of(s1="t"), FakeJevClient(default=0.9, ready=False), allen_conflict=True
    )
    assert out.derivation is CONFLICT
    assert out.cited_span_ids == []


def test_derive_sends_a_single_batch_to_the_classifier():
    claim = make_claim("One fact. Two fact.", DIRECT, ["a", "b", "c"])
    fake = FakeJevClient(default=0.9)
    run_derive(claim, spans_of(a="1", b="2", c="3"), fake)
    assert len(fake.calls) == 1
    assert len(fake.calls[0][1]) == 6
