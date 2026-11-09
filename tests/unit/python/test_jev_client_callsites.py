"""Unit tests for capme.jev (task 10.2): response mapping, call-site registry,
calibrated map application. No network, no Ollama, no sleeps."""

from __future__ import annotations

import asyncio
import math
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

import pytest
from hypothesis import given, strategies as st
from pydantic import ValidationError

from capme.jev import calibrated, callsites
from capme.jev import client as jev_client
from capme.jev.client import (
    SAFE_DEFAULT_MODEL_VERSION,
    JevBoolResult,
    JevChoiceResult,
    JevMalformedResponse,
    JevQuestion,
    JevScoreResult,
    NotReady,
    is_safe_default,
    map_answer,
    question_key,
    result_is_valid,
)
from capme.jev.ollama import OllamaJevClient

MV = "tev1@sha256:unit"


@pytest.fixture(autouse=True)
def _reset_runtime() -> Iterator[None]:
    callsites.configure(None, "test", environ={})
    yield
    callsites.configure(None, "test", environ={})


# --- response mapping -----------------------------------------------------------


@st.composite
def _distribution(draw: st.DrawFn, size: int) -> list[float]:
    weights = draw(st.lists(st.integers(0, 1000), min_size=size, max_size=size))
    if sum(weights) == 0:
        weights[0] = 1
    total = float(sum(weights))
    return [w / total for w in weights]


@st.composite
def _choice_answers(draw: st.DrawFn) -> dict[str, Any]:
    size = draw(st.integers(1, 12))
    options = [f"o{i}" for i in range(size)]
    probabilities = draw(_distribution(size))
    return {
        "type": "choice",
        "choice": options[draw(st.integers(0, size - 1))],
        "probabilities": dict(zip(options, probabilities, strict=True)),
        "confidence": draw(st.floats(0.0, 1.0)),
    }


@st.composite
def _score_answers(draw: st.DrawFn) -> dict[str, Any]:
    levels = draw(st.integers(2, 12))
    return {
        "type": "score",
        "score": draw(st.integers(0, levels - 1)),
        "probabilities": draw(_distribution(levels)),
        "legend": [f"l{i}" for i in range(levels)],
        "confidence": draw(st.floats(0.0, 1.0)),
    }


@given(_choice_answers())
def test_choice_mapping_property(answer: dict[str, Any]) -> None:
    result = map_answer(answer, MV)
    assert isinstance(result, JevChoiceResult)
    assert result.top_choice == answer["choice"]
    assert math.isclose(sum(result.probabilities.values()), 1.0, abs_tol=1e-6)
    assert all(0.0 <= p <= 1.0 for p in result.probabilities.values())
    assert result.model_version == MV


@given(_score_answers())
def test_score_mapping_property(answer: dict[str, Any]) -> None:
    result = map_answer(answer, MV)
    assert isinstance(result, JevScoreResult)
    assert result.value == answer["score"] / (len(answer["legend"]) - 1)
    assert result.level_probabilities == answer["probabilities"]
    assert result.confidence == answer["confidence"]


@given(st.floats(0.0, 1.0))
def test_noul_mapping_property(p: float) -> None:
    result = map_answer({"type": "noul", "noul": p}, MV)
    assert isinstance(result, JevBoolResult)
    assert result.probability_true == p
    assert result.confidence == 2.0 * abs(p - 0.5)


def test_choice_unnormalised_probabilities_are_renormalised() -> None:
    result = map_answer(
        {"type": "choice", "choice": "a", "probabilities": {"a": 3.0, "b": 1.0}, "confidence": 0.5},
        MV,
    )
    assert isinstance(result, JevChoiceResult)
    assert result.probabilities == {"a": 0.75, "b": 0.25}


def test_score_boundaries_and_unnormalised_levels() -> None:
    low = map_answer(
        {"type": "score", "score": 0, "probabilities": [1.0, 0.0], "legend": ["n", "y"], "confidence": 0.0},
        MV,
    )
    high = map_answer(
        {"type": "score", "score": 3, "probabilities": [0, 0, 0, 1], "legend": list("abcd"), "confidence": 1.0},
        MV,
    )
    mid = map_answer(
        {"type": "score", "score": 1.0, "probabilities": [0.2, 0.2, 0.4], "legend": list("abc"), "confidence": 0.2},
        MV,
    )
    assert isinstance(low, JevScoreResult) and low.value == 0.0
    assert isinstance(high, JevScoreResult) and high.value == 1.0
    assert isinstance(mid, JevScoreResult)
    assert mid.value == 0.5
    assert mid.level_probabilities == [0.25, 0.25, 0.5]


def test_noul_extremes() -> None:
    for p, confidence in ((0.0, 1.0), (0.5, 0.0), (1.0, 1.0)):
        result = map_answer({"type": "noul", "noul": p}, MV)
        assert isinstance(result, JevBoolResult)
        assert (result.probability_true, result.confidence) == (p, confidence)


@pytest.mark.parametrize(
    "answer",
    [
        {},
        {"type": "other"},
        {"type": "choice", "choice": "z", "probabilities": {"a": 1.0}, "confidence": 0.5},
        {"type": "choice", "choice": "a", "probabilities": {}, "confidence": 0.5},
        {"type": "choice", "choice": "a", "probabilities": {"a": 0.0, "b": 0.0}, "confidence": 0.5},
        {"type": "choice", "choice": "a", "probabilities": {"a": -0.1, "b": 1.1}, "confidence": 0.5},
        {"type": "choice", "choice": "a", "probabilities": {"a": float("nan")}, "confidence": 0.5},
        {"type": "choice", "choice": "a", "probabilities": {"a": 1.0}, "confidence": 1.5},
        {"type": "choice", "choice": "a", "probabilities": {"a": 1.0}},
        {"type": "choice", "choice": 1, "probabilities": {"a": 1.0}, "confidence": 0.5},
        {"type": "score", "score": 2, "probabilities": [0.5, 0.5], "legend": ["a", "b"], "confidence": 0.5},
        {"type": "score", "score": -1, "probabilities": [0.5, 0.5], "legend": ["a", "b"], "confidence": 0.5},
        {"type": "score", "score": 0.5, "probabilities": [0.5, 0.5], "legend": ["a", "b"], "confidence": 0.5},
        {"type": "score", "score": True, "probabilities": [0.5, 0.5], "legend": ["a", "b"], "confidence": 0.5},
        {"type": "score", "score": 0, "probabilities": [1.0], "legend": ["a"], "confidence": 0.5},
        {"type": "score", "score": 0, "probabilities": [1.0, 0.0, 0.0], "legend": ["a", "b"], "confidence": 0.5},
        {"type": "score", "score": 0, "probabilities": [0.0, 0.0], "legend": ["a", "b"], "confidence": 0.5},
        {"type": "score", "score": 0, "probabilities": "ab", "legend": ["a", "b"], "confidence": 0.5},
        {"type": "score", "score": 0, "probabilities": [0.5, 0.5], "legend": "ab", "confidence": 0.5},
        {"type": "noul"},
        {"type": "noul", "noul": 1.0000001},
        {"type": "noul", "noul": -0.1},
        {"type": "noul", "noul": float("nan")},
        {"type": "noul", "noul": float("inf")},
        {"type": "noul", "noul": "0.5"},
        {"type": "noul", "noul": True},
    ],
)
def test_malformed_answers_are_rejected(answer: dict[str, Any]) -> None:
    with pytest.raises(JevMalformedResponse):
        map_answer(answer, MV)


# --- result models ----------------------------------------------------------------


@pytest.mark.parametrize("value", [-0.1, 1.1, float("nan"), float("inf")])
def test_bool_result_rejects_bad_values(value: float) -> None:
    with pytest.raises(ValidationError):
        JevBoolResult(probability_true=value, confidence=0.5, model_version=MV)
    with pytest.raises(ValidationError):
        JevBoolResult(probability_true=0.5, confidence=value, model_version=MV)


def test_choice_and_score_models_enforce_distribution_rules() -> None:
    with pytest.raises(ValidationError):
        JevChoiceResult(top_choice="a", probabilities={"a": 0.5, "b": 0.4}, confidence=0.5, model_version=MV)
    with pytest.raises(ValidationError):
        JevChoiceResult(top_choice="c", probabilities={"a": 1.0}, confidence=0.5, model_version=MV)
    with pytest.raises(ValidationError):
        JevScoreResult(value=0.5, level_probabilities=[1.0], confidence=0.5, model_version=MV)
    with pytest.raises(ValidationError):
        JevScoreResult(value=0.5, level_probabilities=[0.5, 0.4], confidence=0.5, model_version=MV)


def test_models_are_frozen_and_forbid_extras() -> None:
    result = JevBoolResult(probability_true=0.5, confidence=0.0, model_version=MV)
    with pytest.raises(ValidationError):
        result.probability_true = 0.1  # type: ignore[misc]
    with pytest.raises(ValidationError):
        JevBoolResult(probability_true=0.5, confidence=0.0, model_version=MV, extra=1)  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        JevQuestion(type="noul", instructions="q", bogus=1)  # type: ignore[call-arg]


def test_result_is_valid_catches_unvalidated_objects() -> None:
    good = JevBoolResult(probability_true=0.5, confidence=0.0, model_version=MV)
    bad = JevBoolResult.model_construct(probability_true=2.0, confidence=0.0, model_version=MV)
    nan = JevBoolResult.model_construct(probability_true=float("nan"), confidence=0.0, model_version=MV)
    bad_choice = JevChoiceResult.model_construct(
        top_choice="a", probabilities={"a": 0.2}, confidence=0.0, model_version=MV
    )
    assert result_is_valid(good)
    assert not any(result_is_valid(x) for x in (bad, nan, bad_choice, object(), None, {"a": 1}))


def test_question_key_canonicalises_templates() -> None:
    assert question_key("e_3_12") == "span_entailment"
    assert question_key("pin_superseded_by_turn_abc") == "pin_superseded_by_turn"
    assert question_key("e_x_1") == "e_x_1"
    assert question_key("risk_tier") == "risk_tier"


# --- OllamaJevClient (mapping only until task 10.4) -------------------------------


def test_ollama_client_is_importable_from_client_module_and_never_ready() -> None:
    assert jev_client.OllamaJevClient is OllamaJevClient  # type: ignore[attr-defined]
    ollama = OllamaJevClient("http://127.0.0.1:1")
    assert (ollama.host, ollama.model, ollama.keep_alive) == ("http://127.0.0.1:1", "tev1", "30m")
    assert ollama.ready is False
    result = ollama.map_response({"type": "noul", "noul": 1.0}, MV)
    assert result == JevBoolResult(probability_true=1.0, confidence=1.0, model_version=MV)
    with pytest.raises(NotReady):
        asyncio.run(ollama.evaluate({}, {}, timeout_s=1.0))
    with pytest.raises(AttributeError):
        jev_client.does_not_exist  # noqa: B018


def test_call_with_unready_ollama_client_gives_defaults() -> None:
    callsites.configure(OllamaJevClient("http://127.0.0.1:1"), "test", environ={})
    questions = _questions("mutation_risk")
    result = asyncio.run(callsites.call("mutation_risk", {}, questions))
    assert result == {name: callsites.site_definition("mutation_risk").default_for(name) for name in questions}


# --- registry ---------------------------------------------------------------------

SITE_TIMEOUTS = {
    "mutation_risk": (1000, 150),
    "voice_intent": (600, 100),
    "claim_derivation": (1000, 300),
    "span_entailment": (1000, 300),
    "pin_memo": (1000, 300),
    "pin_superseded_by_turn": (1000, 300),
    "behavior_contradicts_preference": (1000, 300),
    "feedback_classification": (1000, 300),
    "text_affect": (1000, 300),
}

SITE_QUESTIONS = {
    "mutation_risk": ("risk_tier", "reversible"),
    "voice_intent": ("kinetic_voice_intent", "is_new_request", "contains_pin_memo", "requested_mode"),
    "claim_derivation": ("claim_derivation",),
    "span_entailment": ("e_0_0", "e_4_17"),
    "pin_memo": ("contains_pin_memo",),
    "pin_superseded_by_turn": ("pin_superseded_by_turn", "pin_superseded_by_turn_p9"),
    "behavior_contradicts_preference": ("behavior_contradicts_preference",),
    "feedback_classification": ("fb_target", "fb_kind", "fb_scope", "fb_strength", "fb_knob", "fb_element"),
    "text_affect": ("is_semantic_reask", "message_stance"),
}


def _questions(site: str) -> dict[str, JevQuestion]:
    return {name: JevQuestion(type="noul", instructions=name) for name in SITE_QUESTIONS[site]}


def test_registry_has_exactly_the_nine_design_sites_with_design_timeouts() -> None:
    assert set(callsites.CALL_SITES) == set(SITE_TIMEOUTS)
    for name, (dev, prod) in SITE_TIMEOUTS.items():
        site = callsites.site_definition(name)
        assert (site.timeout_ms_dev, site.timeout_ms_prod) == (dev, prod)


def _expected_default(site: str, question: str) -> tuple[type, str, Any]:
    """(result type, top_choice or '', value) from Req 21.17 and design.md."""
    table: dict[tuple[str, str], tuple[type, str, Any]] = {
        ("mutation_risk", "risk_tier"): (JevChoiceResult, "HIGH_CRITICAL", None),
        ("mutation_risk", "reversible"): (JevScoreResult, "", 0.0),
        ("voice_intent", "is_new_request"): (JevBoolResult, "", 1.0),
        ("voice_intent", "contains_pin_memo"): (JevScoreResult, "", 0.0),
        ("voice_intent", "requested_mode"): (JevChoiceResult, "NONE", None),
        ("voice_intent", "kinetic_voice_intent"): (JevChoiceResult, callsites.SAFE_DEFAULT_CHOICE, None),
        ("claim_derivation", "claim_derivation"): (JevChoiceResult, "SPECULATIVE_EXTRAPOLATION", None),
        ("pin_memo", "contains_pin_memo"): (JevScoreResult, "", 0.0),
        ("text_affect", "is_semantic_reask"): (JevBoolResult, "", 0.0),
        ("text_affect", "message_stance"): (JevChoiceResult, callsites.SAFE_DEFAULT_CHOICE, None),
    }
    if (site, question) in table:
        return table[(site, question)]
    if site in {"span_entailment", "pin_superseded_by_turn", "behavior_contradicts_preference"}:
        return (JevScoreResult, "", 0.0)
    assert site == "feedback_classification"
    return (JevChoiceResult, callsites.SAFE_DEFAULT_CHOICE, None)


@pytest.mark.parametrize("site", tuple(SITE_QUESTIONS))
def test_every_site_has_the_specified_safe_default_for_every_question(site: str) -> None:
    definition = callsites.site_definition(site)
    for question in SITE_QUESTIONS[site]:
        default = definition.default_for(question)
        kind, choice, value = _expected_default(site, question)
        assert isinstance(default, kind)
        assert is_safe_default(default)
        assert default.model_version == SAFE_DEFAULT_MODEL_VERSION
        assert default.confidence == 0.0
        assert result_is_valid(default)
        if isinstance(default, JevChoiceResult):
            assert default.top_choice == choice
            assert default.probabilities == {choice: 1.0}
        elif isinstance(default, JevScoreResult):
            assert default.value == value
            assert default.level_probabilities[0] == 1.0
        else:
            assert default.probability_true == value


def test_voice_intent_memo_default_has_the_four_design_levels() -> None:
    default = callsites.site_definition("voice_intent").default_for("contains_pin_memo")
    assert isinstance(default, JevScoreResult)
    assert default.level_probabilities == [1.0, 0.0, 0.0, 0.0]


def test_unknown_site_and_question_raise() -> None:
    with pytest.raises(callsites.UnknownCallSite):
        callsites.site_definition("nope")
    with pytest.raises(callsites.UnknownQuestion):
        callsites.site_definition("mutation_risk").default_for("e_0_0")
    with pytest.raises(callsites.UnknownQuestion):
        callsites.site_definition("span_entailment").default_for("e_x_y")


def test_safe_defaults_mapping_is_read_only() -> None:
    defaults = callsites.site_definition("mutation_risk").safe_defaults
    with pytest.raises(TypeError):
        defaults["risk_tier"] = defaults["reversible"]  # type: ignore[index]
    with pytest.raises(TypeError):
        callsites.CALL_SITES["x"] = callsites.site_definition("mutation_risk")  # type: ignore[index]


def test_timeout_selection_by_environment() -> None:
    callsites.configure(None, "dev", environ={})
    assert callsites.timeout_ms("mutation_risk") == 1000
    callsites.configure(None, "test", environ={})
    assert callsites.timeout_ms("voice_intent") == 600
    callsites.configure(None, "prod", environ={})
    assert {s: callsites.timeout_ms(s) for s in SITE_TIMEOUTS} == {s: p for s, (_, p) in SITE_TIMEOUTS.items()}


def test_timeout_overrides_from_environment_variables() -> None:
    callsites.configure(None, "prod", environ={"CAPME_JEV_TIMEOUT_VOICE_INTENT_MS": "250"})
    assert callsites.timeout_ms("voice_intent") == 250
    assert callsites.timeout_ms("mutation_risk") == 150


@pytest.mark.parametrize("bad", ["", "abc", "0", "-5", "1.5"])
def test_invalid_timeout_override_is_rejected(bad: str) -> None:
    with pytest.raises(ValueError, match="CAPME_JEV_TIMEOUT_TEXT_AFFECT_MS"):
        callsites.configure(None, "test", environ={"CAPME_JEV_TIMEOUT_TEXT_AFFECT_MS": bad})


def test_invalid_environment_is_rejected_and_keeps_previous_runtime() -> None:
    callsites.configure(None, "prod", environ={})
    with pytest.raises(ValueError):
        callsites.configure(None, "staging", environ={})
    assert callsites.timeout_ms("mutation_risk") == 150


def test_timeout_ms_unknown_site() -> None:
    with pytest.raises(callsites.UnknownCallSite):
        callsites.timeout_ms("nope")


# --- call ---------------------------------------------------------------------------


@dataclass
class FakeClient:
    behaviour: Any = None  # callable(questions) -> object, or an exception to raise
    is_ready: bool = True
    seen: list[tuple[Any, list[str], float]] = field(default_factory=list)

    @property
    def ready(self) -> bool:
        return self.is_ready

    async def evaluate(
        self, state: dict[str, Any] | str, questions: dict[str, JevQuestion], *, timeout_s: float
    ) -> dict[str, Any]:
        self.seen.append((state, list(questions), timeout_s))
        if isinstance(self.behaviour, BaseException):
            raise self.behaviour
        if self.behaviour is None:
            return {name: _bool(0.25) for name in questions}
        out: dict[str, Any] = self.behaviour(questions)
        return out


def _bool(p: float, confidence: float = 0.5) -> JevBoolResult:
    return JevBoolResult(probability_true=p, confidence=confidence, model_version=MV)


def _run(site: str, client: FakeClient | None, env: str = "test", **kw: Any) -> dict[str, Any]:
    callsites.configure(client, env, environ=kw.pop("environ", {}))
    return asyncio.run(callsites.call(site, kw.pop("state", {"s": 1}), _questions(site)))


def _defaults(site: str) -> dict[str, Any]:
    d = callsites.site_definition(site)
    return {q: d.default_for(q) for q in SITE_QUESTIONS[site]}


def test_success_returns_classifier_results_in_request_order_with_site_timeout() -> None:
    client = FakeClient(lambda qs: {name: _bool(0.1 * i) for i, name in enumerate(reversed(list(qs)))})
    result = _run("voice_intent", client, state="plain text state")
    assert list(result) == list(SITE_QUESTIONS["voice_intent"])
    assert result["requested_mode"] == _bool(0.0)
    assert client.seen == [("plain text state", list(SITE_QUESTIONS["voice_intent"]), 0.6)]


def test_prod_environment_uses_prod_timeout() -> None:
    client = FakeClient()
    _run("mutation_risk", client, env="prod")
    assert client.seen[0][2] == 0.15


@pytest.mark.parametrize("exc", [ConnectionError("x"), TimeoutError(), NotReady(), RuntimeError("boom"), ValueError()])
def test_any_client_exception_gives_whole_batch_defaults(exc: Exception) -> None:
    assert _run("mutation_risk", FakeClient(exc)) == _defaults("mutation_risk")


def test_hanging_client_is_cut_off_by_the_call_site_timeout() -> None:
    async def hang() -> None:
        await asyncio.Event().wait()

    class Hanging(FakeClient):
        async def evaluate(
            self, state: dict[str, Any] | str, questions: dict[str, JevQuestion], *, timeout_s: float
        ) -> dict[str, Any]:
            await hang()
            return {}

    result = _run("mutation_risk", Hanging(), environ={"CAPME_JEV_TIMEOUT_MUTATION_RISK_MS": "1"})
    assert result == _defaults("mutation_risk")


def test_cancellation_is_not_swallowed() -> None:
    class Cancelling(FakeClient):
        async def evaluate(
            self, state: dict[str, Any] | str, questions: dict[str, JevQuestion], *, timeout_s: float
        ) -> dict[str, Any]:
            raise asyncio.CancelledError

    callsites.configure(Cancelling(), "test", environ={})
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(callsites.call("mutation_risk", {}, _questions("mutation_risk")))


def test_not_ready_client_is_not_called() -> None:
    client = FakeClient(is_ready=False)
    assert _run("mutation_risk", client) == _defaults("mutation_risk")
    assert client.seen == []


def test_no_client_configured_gives_defaults() -> None:
    assert _run("text_affect", None) == _defaults("text_affect")


def test_one_invalid_answer_defaults_the_whole_batch() -> None:
    bad = JevBoolResult.model_construct(probability_true=float("nan"), confidence=0.5, model_version=MV)
    client = FakeClient(lambda qs: {"risk_tier": _bool(0.5), "reversible": bad})
    assert _run("mutation_risk", client) == _defaults("mutation_risk")


def test_one_missing_answer_defaults_the_whole_batch() -> None:
    client = FakeClient(lambda qs: {"risk_tier": _bool(0.5)})
    assert _run("mutation_risk", client) == _defaults("mutation_risk")


@pytest.mark.parametrize("garbage", [None, [], "x", 3, [_bool(0.5)]])
def test_non_mapping_output_gives_defaults(garbage: Any) -> None:
    assert _run("mutation_risk", FakeClient(lambda qs: garbage)) == _defaults("mutation_risk")


def test_extra_keys_in_classifier_output_are_ignored() -> None:
    client = FakeClient(lambda qs: {**{n: _bool(0.4) for n in qs}, "extra": _bool(0.9)})
    result = _run("pin_memo", client)
    assert list(result) == ["contains_pin_memo"]
    assert result["contains_pin_memo"] == _bool(0.4)


def test_unknown_question_raises_before_the_client_is_called() -> None:
    client = FakeClient()
    callsites.configure(client, "test", environ={})
    with pytest.raises(callsites.UnknownQuestion):
        asyncio.run(callsites.call("pin_memo", {}, {"not_mine": JevQuestion(type="noul", instructions="x")}))
    with pytest.raises(callsites.UnknownCallSite):
        asyncio.run(callsites.call("nope", {}, {}))
    assert client.seen == []


def test_empty_batch_makes_no_call() -> None:
    client = FakeClient()
    callsites.configure(client, "test", environ={})
    assert asyncio.run(callsites.call("pin_memo", {}, {})) == {}
    assert client.seen == []


def test_degraded_question_in_a_mixed_batch_is_not_asked_and_gets_its_default() -> None:
    client = FakeClient()
    callsites.configure(client, "test", environ={})
    callsites.mark_degraded("reversible")
    result = asyncio.run(callsites.call("mutation_risk", {}, _questions("mutation_risk")))
    assert client.seen[0][1] == ["risk_tier"]
    assert list(result) == ["risk_tier", "reversible"]
    assert result["risk_tier"] == _bool(0.25)
    assert result["reversible"] == callsites.site_definition("mutation_risk").default_for("reversible")
    assert callsites.degraded_questions() == frozenset({"reversible"})


def test_degraded_status_is_per_template_and_clearable() -> None:
    client = FakeClient()
    callsites.configure(client, "test", environ={})
    callsites.mark_degraded("e_1_2")
    assert callsites.degraded_questions() == frozenset({"span_entailment"})
    result = asyncio.run(callsites.call("span_entailment", {}, _questions("span_entailment")))
    assert result == _defaults("span_entailment")
    assert client.seen == []
    callsites.clear_degraded("e_9_9")
    assert callsites.degraded_questions() == frozenset()
    callsites.clear_degraded("never_degraded")


def test_configure_resets_degraded_and_calibration_state() -> None:
    callsites.mark_degraded("reversible")
    calibrated.install("risk_tier", [(0.0, 0.0), (1.0, 0.5)])
    callsites.configure(None, "test", environ={})
    assert callsites.degraded_questions() == frozenset()
    assert calibrated.active_map("risk_tier") is None


def test_active_calibration_is_applied_to_call_results() -> None:
    callsites.configure(FakeClient(lambda qs: {n: _bool(0.8) for n in qs}), "test", environ={})
    calibrated.install("e_0_0", [(0.0, 0.0), (1.0, 0.5)])
    result = asyncio.run(callsites.call("span_entailment", {}, {"e_5_6": JevQuestion(type="noul", instructions="x")}))
    assert result["e_5_6"] == _bool(0.4)


def test_calibration_failure_gives_defaults_not_an_exception(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(question: str, result: Any) -> Any:
        raise ValueError("bad map")

    monkeypatch.setattr(calibrated, "apply", boom)
    assert _run("mutation_risk", FakeClient()) == _defaults("mutation_risk")


# --- calibrated -----------------------------------------------------------------------


def test_identity_when_no_map_is_active() -> None:
    result = _bool(0.3)
    assert calibrated.apply("x", result) is result
    assert calibrated.calibrate_probability("x", 0.3) == 0.3
    assert calibrated.active_map("x") is None


def test_interpolation_clamping_and_unsorted_points() -> None:
    calibrated.install("q", [(1.0, 1.0), (0.2, 0.1), (0.6, 0.5)])
    assert calibrated.active_map("q") == ((0.2, 0.1), (0.6, 0.5), (1.0, 1.0))
    assert calibrated.calibrate_probability("q", 0.0) == 0.1  # below first point
    assert calibrated.calibrate_probability("q", 0.2) == 0.1
    assert calibrated.calibrate_probability("q", 0.4) == pytest.approx(0.3)
    assert calibrated.calibrate_probability("q", 0.6) == 0.5
    assert calibrated.calibrate_probability("q", 0.8) == pytest.approx(0.75)
    assert calibrated.calibrate_probability("q", 1.0) == 1.0


def test_single_point_map_is_constant() -> None:
    calibrated.install("q", [(0.5, 0.25)])
    assert [calibrated.calibrate_probability("q", p) for p in (0.0, 0.5, 1.0)] == [0.25, 0.25, 0.25]


def test_plateau_is_allowed() -> None:
    calibrated.install("q", [(0.0, 0.2), (0.5, 0.2), (1.0, 0.9)])
    assert calibrated.calibrate_probability("q", 0.25) == 0.2


@given(st.floats(0.0, 1.0), st.floats(0.0, 1.0))
def test_calibration_is_monotone_and_bounded(a: float, b: float) -> None:
    calibrated.install("q", [(0.0, 0.05), (0.3, 0.3), (0.31, 0.9), (1.0, 1.0)])
    lo, hi = sorted((a, b))
    fa = calibrated.calibrate_probability("q", lo)
    fb = calibrated.calibrate_probability("q", hi)
    assert 0.0 <= fa <= fb <= 1.0


@pytest.mark.parametrize(
    "points",
    [
        [],
        [(0.0, 0.0), (0.0, 0.5)],  # duplicate raw
        [(0.0, 0.8), (1.0, 0.2)],  # decreasing
        [(0.0, float("nan"))],
        [(float("inf"), 0.5)],
        [(-0.1, 0.5)],
        [(0.5, 1.1)],
    ],
)
def test_install_rejects_invalid_maps(points: list[tuple[float, float]]) -> None:
    calibrated.install("q", [(0.0, 0.0), (1.0, 1.0)])
    with pytest.raises(ValueError):
        calibrated.install("q", points)
    assert calibrated.active_map("q") == ((0.0, 0.0), (1.0, 1.0))  # unchanged


def test_calibrate_probability_rejects_non_finite() -> None:
    with pytest.raises(ValueError):
        calibrated.calibrate_probability("q", float("nan"))


def test_apply_to_bool_keeps_confidence_and_version() -> None:
    calibrated.install("q", [(0.0, 0.0), (1.0, 0.5)])
    out = calibrated.apply("q", _bool(0.5, confidence=0.7))
    assert out == JevBoolResult(probability_true=0.25, confidence=0.7, model_version=MV)


def test_apply_to_score_keeps_level_probabilities() -> None:
    calibrated.install("q", [(0.0, 0.0), (1.0, 0.5)])
    score = JevScoreResult(value=1.0, level_probabilities=[0.25, 0.75], confidence=0.3, model_version=MV)
    out = calibrated.apply("q", score)
    assert isinstance(out, JevScoreResult)
    assert out.value == 0.5
    assert out.level_probabilities == [0.25, 0.75]
    assert (out.confidence, out.model_version) == (0.3, MV)


def test_apply_to_choice_renormalises_and_keeps_top_choice() -> None:
    calibrated.install("q", [(0.0, 0.0), (0.4, 0.1), (0.6, 0.1), (1.0, 1.0)])
    choice = JevChoiceResult(
        top_choice="a", probabilities={"a": 0.6, "b": 0.4}, confidence=0.9, model_version=MV
    )
    out = calibrated.apply("q", choice)
    assert isinstance(out, JevChoiceResult)
    assert out.top_choice == "a"  # tie after the map; never reordered
    assert out.probabilities == pytest.approx({"a": 0.5, "b": 0.5})
    assert math.isclose(sum(out.probabilities.values()), 1.0, abs_tol=1e-6)


def test_apply_to_choice_with_erased_mass_returns_the_original() -> None:
    calibrated.install("q", [(0.0, 0.0), (1.0, 0.0)])
    choice = JevChoiceResult(top_choice="a", probabilities={"a": 1.0}, confidence=0.9, model_version=MV)
    assert calibrated.apply("q", choice) is choice


def test_clear_one_and_all() -> None:
    calibrated.install("q", [(0.0, 0.0)])
    calibrated.install("e_1_1", [(0.0, 0.0)])
    calibrated.clear("e_2_2")
    assert calibrated.active_map("span_entailment") is None
    assert calibrated.active_map("q") is not None
    calibrated.clear()
    assert calibrated.active_map("q") is None
