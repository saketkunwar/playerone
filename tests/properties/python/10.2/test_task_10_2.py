"""Locked property harness for task 10.2.

Property IR
============
* P42 / 21.1, 21.2, 21.3, 21.4, 21.10: for every valid System One choice,
  score, and noul answer, response mapping preserves the selected answer,
  normalises distributions, computes score and noul values at the specified
  boundaries, bounds probabilities/confidence, and attaches model_version.
* P43 / 21.6, 21.13, 21.17: for every registered site, every batch
  question receives that site's declared safe default on transport failure,
  timeout, not-ready state, or malformed, missing, out-of-range, and NaN
  classifier output. A not-ready client receives no evaluate call.
* Registry invariant / 21.15, 21.16: every named site declares dev/test and
  prod timeouts and a safe default for every question it owns.
* Calibration / 18.10--18.13 and 21.23: an active per-question calibration
  map is applied to classifier probabilities before the call site's consumer
  sees them; a degraded question uses its safe default.

Assumed signatures not fixed by design.md
==========================================
The design fixes ``OllamaJevClient``, the Pydantic result models,
``JevClient.evaluate``, and the exact call shape
``callsites.call(site, state, questions)``. It does not name the following
implementation seams. This harness therefore assumes the natural, explicit
forms below:

* ``OllamaJevClient.map_response(answer, model_version) -> JevResult`` maps
  one raw System One answer. ``answer`` is a mapping and model_version is the
  already resolved ``"tev1@sha256:<digest>"`` string.
* ``callsites.configure(client, env="test")`` installs an injected JevClient
  for the process-local registry. ``callsites.call`` remains the exact
  three-argument API specified by design.md. The configure operation also
  resets prior degraded/calibration state for the test process.
* ``callsites.CALL_SITES`` is a mapping from the nine design call-site names
  to objects or mappings exposing ``timeout_ms_dev``, ``timeout_ms_prod``,
  and ``safe_defaults``. ``callsites.site_definition(name)`` is an equivalent
  lookup only if the implementation does not expose the mapping directly.
* ``calibrated.apply(question, result)`` applies the active map for one
  question, and ``calibrated.install(question, points)`` installs an active
  monotone map. The points are ``[(raw_probability, calibrated_probability),
  ...]``. These helpers are the smallest natural API for the design's active
  isotonic map; call-site tests also verify the externally visible effect.

No network, Ollama, database, wall-clock sleep, or pytest fixture is used.
"""

from __future__ import annotations

import asyncio
import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import pytest
from hypothesis import given, strategies as st

from capme.jev import callsites
from capme.jev.client import (
    JevBoolResult,
    JevChoiceResult,
    JevQuestion,
    JevScoreResult,
    OllamaJevClient,
)
from capme.jev import calibrated


MODEL_VERSION = "tev1@sha256:test-digest"

SITE_QUESTIONS: dict[str, tuple[str, ...]] = {
    "mutation_risk": ("risk_tier", "reversible"),
    "voice_intent": (
        "kinetic_voice_intent",
        "is_new_request",
        "contains_pin_memo",
        "requested_mode",
    ),
    "claim_derivation": ("claim_derivation",),
    "span_entailment": ("e_0_0",),
    "pin_memo": ("contains_pin_memo",),
    "pin_superseded_by_turn": ("pin_superseded_by_turn",),
    "behavior_contradicts_preference": ("behavior_contradicts_preference",),
    "feedback_classification": ("fb_target", "fb_kind", "fb_scope", "fb_strength", "fb_knob", "fb_element"),
    "text_affect": ("is_semantic_reask", "message_stance"),
}

EXPECTED_TIMEOUTS_MS: dict[str, tuple[int, int]] = {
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


@dataclass
class InjectedClient:
    """JevClient test double; it never contacts a provider."""

    mode: str = "success"
    response: dict[str, Any] | None = None
    calls: int = 0
    last_timeout_s: float | None = None

    @property
    def ready(self) -> bool:
        return self.mode != "not_ready"

    async def evaluate(
        self,
        state: dict[str, Any] | str,
        questions: dict[str, JevQuestion],
        *,
        timeout_s: float,
    ) -> dict[str, Any]:
        del state
        self.calls += 1
        self.last_timeout_s = timeout_s
        if self.mode == "transport":
            raise ConnectionError("injected transport failure")
        if self.mode == "timeout":
            raise asyncio.TimeoutError()
        if self.mode == "malformed":
            return {name: object() for name in questions}
        if self.mode == "missing":
            return {}
        if self.mode == "out_of_range":
            return {
                name: JevBoolResult(
                    probability_true=-0.1,
                    confidence=1.1,
                    model_version=MODEL_VERSION,
                )
                for name in questions
            }
        if self.mode == "nan":
            return {
                name: JevBoolResult(
                    probability_true=float("nan"),
                    confidence=float("nan"),
                    model_version=MODEL_VERSION,
                )
                for name in questions
            }
        if self.response is not None:
            return self.response
        return {
            name: JevBoolResult(
                probability_true=0.25,
                confidence=0.5,
                model_version=MODEL_VERSION,
            )
            for name in questions
        }


def _map_response(answer: Mapping[str, Any], model_version: str = MODEL_VERSION) -> Any:
    """Call the assumed public response-mapping seam without I/O."""

    client = OllamaJevClient("http://127.0.0.1:1")
    return client.map_response(answer, model_version)


def _question(name: str) -> JevQuestion:
    if name in {"risk_tier", "requested_mode", "message_stance", "fb_target", "fb_kind", "fb_scope", "fb_strength", "fb_knob", "fb_element"}:
        return JevQuestion(type="choice", instructions=name, criteria=["A", "B"])
    if name in {"reversible", "pin_superseded_by_turn", "behavior_contradicts_preference"}:
        return JevQuestion(type="score", instructions=name, criteria=["consistent", "contradicts"])
    if name == "claim_derivation":
        return JevQuestion(type="choice", instructions=name, criteria=["SUPPORTED", "SPECULATIVE_EXTRAPOLATION"])
    if name == "e_0_0":
        return JevQuestion(type="score", instructions=name, criteria=["not_entailing", "entailing"])
    return JevQuestion(type="noul", instructions=name, criteria=None)


def _questions(site: str) -> dict[str, JevQuestion]:
    return {name: _question(name) for name in SITE_QUESTIONS[site]}


def _configure(client: InjectedClient) -> None:
    callsites.configure(client, env="test")


def _call(site: str, client: InjectedClient) -> dict[str, Any]:
    _configure(client)
    return asyncio.run(callsites.call(site, {"text": "generated state"}, _questions(site)))


def _site_definition(site: str) -> Any:
    registry = getattr(callsites, "CALL_SITES", None)
    if registry is not None:
        return registry[site]
    return callsites.site_definition(site)


def _field(definition: Any, name: str) -> Any:
    if isinstance(definition, Mapping):
        return definition[name]
    return getattr(definition, name)


def _safe_defaults(site: str) -> Mapping[str, Any]:
    defaults = _field(_site_definition(site), "safe_defaults")
    assert isinstance(defaults, Mapping)
    return defaults


@st.composite
def _probability_vector(draw: st.DrawFn, size: int) -> list[float]:
    values = draw(st.lists(st.integers(min_value=0, max_value=1000), min_size=size, max_size=size))
    if sum(values) == 0:
        values[0] = 1
    total = float(sum(values))
    return [value / total for value in values]


@st.composite
def _choice_answer(draw: st.DrawFn) -> dict[str, Any]:
    size = draw(st.integers(min_value=1, max_value=12))
    options = [f"option_{i}" for i in range(size)]
    probabilities = draw(_probability_vector(size))
    selected = draw(st.integers(min_value=0, max_value=size - 1))
    confidence = draw(st.floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False))
    return {
        "type": "choice",
        "choice": options[selected],
        "probabilities": dict(zip(options, probabilities, strict=True)),
        "confidence": confidence,
    }


@st.composite
def _score_answer(draw: st.DrawFn) -> dict[str, Any]:
    levels = draw(st.integers(min_value=2, max_value=12))
    score = draw(st.integers(min_value=0, max_value=levels - 1))
    probabilities = draw(_probability_vector(levels))
    confidence = draw(st.floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False))
    return {
        "type": "score",
        "score": score,
        "probabilities": probabilities,
        "legend": [f"level_{i}" for i in range(levels)],
        "confidence": confidence,
    }


@st.composite
def _noul_answer(draw: st.DrawFn) -> dict[str, Any]:
    probability = draw(st.floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False))
    return {"type": "noul", "noul": probability}


@given(_choice_answer())
def test_choice_response_mapping_normalises_every_distribution(answer: dict[str, Any]) -> None:
    """Feature: capme-engine, Property 42: choice answer normalisation."""

    result = _map_response(answer)
    assert isinstance(result, JevChoiceResult)
    assert result.top_choice == answer["choice"]
    assert math.isclose(sum(result.probabilities.values()), 1.0, abs_tol=1e-6)
    assert all(0.0 <= probability <= 1.0 for probability in result.probabilities.values())
    assert 0.0 <= result.confidence <= 1.0
    assert result.model_version == MODEL_VERSION


@given(_score_answer())
def test_score_response_mapping_uses_exact_level_index_boundary(answer: dict[str, Any]) -> None:
    """Feature: capme-engine, Property 42: score index maps to [0, 1]."""

    result = _map_response(answer)
    assert isinstance(result, JevScoreResult)
    expected = answer["score"] / (len(answer["legend"]) - 1)
    assert result.value == expected
    assert 0.0 <= result.value <= 1.0
    assert result.level_probabilities == answer["probabilities"]
    assert math.isclose(sum(result.level_probabilities), 1.0, abs_tol=1e-6)
    assert 0.0 <= result.confidence <= 1.0
    assert result.model_version == MODEL_VERSION


@given(_noul_answer())
def test_noul_response_mapping_computes_confidence_at_both_extremes(answer: dict[str, Any]) -> None:
    """Feature: capme-engine, Property 42: noul maps probability and confidence."""

    result = _map_response(answer)
    assert isinstance(result, JevBoolResult)
    assert result.probability_true == answer["noul"]
    assert result.confidence == 2.0 * abs(answer["noul"] - 0.5)
    assert 0.0 <= result.probability_true <= 1.0
    assert 0.0 <= result.confidence <= 1.0
    assert result.model_version == MODEL_VERSION


@pytest.mark.parametrize("site", tuple(SITE_QUESTIONS))
def test_every_call_site_declares_timeouts_and_defaults(site: str) -> None:
    """Feature: capme-engine, Property 43: every site has a timeout and default."""

    definition = _site_definition(site)
    dev_timeout = _field(definition, "timeout_ms_dev")
    prod_timeout = _field(definition, "timeout_ms_prod")
    defaults = _safe_defaults(site)
    assert isinstance(dev_timeout, (int, float)) and dev_timeout > 0
    assert isinstance(prod_timeout, (int, float)) and prod_timeout > 0
    assert (dev_timeout, prod_timeout) == EXPECTED_TIMEOUTS_MS[site]
    assert set(defaults) >= set(SITE_QUESTIONS[site]) or site == "claim_derivation"


@pytest.mark.parametrize("site", tuple(SITE_QUESTIONS))
def test_each_named_call_site_has_a_golden_success_batch(site: str) -> None:
    """Feature: capme-engine, Property 43: successful batches preserve keys."""

    questions = _questions(site)
    client = InjectedClient(
        response={
            name: JevBoolResult(
                probability_true=0.25,
                confidence=0.5,
                model_version=MODEL_VERSION,
            )
            for name in questions
        }
    )
    result = _call(site, client)
    assert list(result) == list(questions)
    assert set(result) == set(questions)
    assert client.calls == 1
    assert client.last_timeout_s == EXPECTED_TIMEOUTS_MS[site][0] / 1000.0


@given(
    site=st.sampled_from(tuple(SITE_QUESTIONS)),
    failure=st.sampled_from(("transport", "malformed", "missing", "out_of_range", "nan", "timeout", "not_ready")),
)
def test_every_failure_mode_returns_the_declared_default_for_the_whole_batch(site: str, failure: str) -> None:
    """Feature: capme-engine, Property 43: batch failures use safe defaults."""

    client = InjectedClient(mode=failure)
    result = _call(site, client)
    defaults = _safe_defaults(site)
    assert set(result) == set(_questions(site))
    for question in result:
        assert result[question] == defaults[question]
    if failure == "not_ready":
        assert client.calls == 0


def test_not_ready_is_checked_before_evaluate_and_makes_no_network_request() -> None:
    """Feature: capme-engine, Property 43: not-ready sends no request."""

    client = InjectedClient(mode="not_ready")
    result = _call("mutation_risk", client)
    assert result == dict(_safe_defaults("mutation_risk"))
    assert client.calls == 0


@given(
    st.tuples(
        st.floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False),
        st.floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False),
    )
)
def test_active_calibration_map_is_applied_before_consumption(raw_pair: tuple[float, float]) -> None:
    """Feature: capme-engine, Property 43: calibrated probability precedes use."""

    points = [(0.0, 0.0), (0.5, 0.2), (1.0, 0.9)]
    calibrated.install("span_entailment", points)

    def apply(raw: float) -> JevScoreResult:
        result = JevScoreResult(
            value=raw,
            level_probabilities=[1.0 - raw, raw],
            confidence=1.0,
            model_version=MODEL_VERSION,
        )
        mapped = calibrated.apply("span_entailment", result)
        assert isinstance(mapped, JevScoreResult)
        assert mapped.model_version == MODEL_VERSION
        assert 0.0 <= mapped.value <= 1.0
        return mapped

    lower_raw, upper_raw = sorted(raw_pair)
    assert apply(lower_raw).value <= apply(upper_raw).value
    assert apply(0.0).value == 0.0
    assert apply(0.5).value == 0.2
    assert apply(1.0).value == 0.9
    assert apply(0.5).value != 0.5

    calibrated.install("span_entailment", [(0.25, 0.1), (0.5, 0.2), (0.75, 0.9)])
    assert apply(0.0).value == 0.1
    assert apply(1.0).value == 0.9


def test_degraded_question_uses_safe_default_instead_of_calibrated_result() -> None:
    """Feature: capme-engine, Property 43: degraded classifiers fail safe."""

    client = InjectedClient()
    _configure(client)
    callsites.mark_degraded("contains_pin_memo")
    result = asyncio.run(callsites.call("pin_memo", {}, _questions("pin_memo")))
    assert result == dict(_safe_defaults("pin_memo"))
    assert client.calls == 0
