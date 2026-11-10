"""Vanilla tests for task 24.4: affect combination (Req 16.4, 16.9-16.13) with a fake text classifier."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

import pytest

from capme.affect.combine import (
    TextAffect,
    classify_text_affect,
    effective_affect,
    latest_affect,
    text_affect_state,
)
from capme.csp.models import AffectEstimate
from capme.jev.client import (
    SAFE_DEFAULT_MODEL_VERSION,
    JevBoolResult,
    JevChoiceResult,
    JevQuestion,
    JevResult,
)

NOW = 1_000_000
STANCES = ["VENTING", "ASKING", "DECIDING", "EXPLICIT_STANCE_CMD"]


def phone(**kw: Any) -> AffectEstimate:
    base: dict[str, Any] = dict(
        arousal_phys=0.4,
        frustration_ui=0.1,
        urgency_task=0.2,
        fatigue_cog=0.3,
        confidence=0.8,
        updated_at=NOW - 1000,
    )
    base.update(kw)
    return AffectEstimate(**base)


def bool_result(p: float, version: str = "tev1") -> JevBoolResult:
    return JevBoolResult(probability_true=p, confidence=0.9, model_version=version)


def choice_result(top: str, version: str = "tev1") -> JevChoiceResult:
    probs = {s: 0.0 for s in STANCES}
    probs[top] = 1.0
    return JevChoiceResult(top_choice=top, probabilities=probs, confidence=0.9, model_version=version)


class FakeCall:
    def __init__(self, results: dict[str, JevResult]) -> None:
        self.results = results
        self.calls: list[tuple[str, Any, dict[str, JevQuestion]]] = []

    async def __call__(
        self, site: str, state: Any, questions: dict[str, JevQuestion]
    ) -> dict[str, JevResult]:
        self.calls.append((site, state, questions))
        return self.results


def run(coro: Any) -> Any:
    return asyncio.run(coro)


# --- Req 16.9 -------------------------------------------------------------------------------


def test_reask_at_threshold_adds_025_frustration() -> None:
    out = effective_affect(phone(), TextAffect(0.75, "ASKING"), NOW)
    assert out is not None
    assert out.frustration_ui == pytest.approx(0.35)
    assert out.urgency_task == pytest.approx(0.2)


def test_reask_below_threshold_adds_nothing() -> None:
    out = effective_affect(phone(), TextAffect(0.74, "ASKING"), NOW)
    assert out is not None
    assert out.frustration_ui == pytest.approx(0.1)


def test_venting_adds_030_frustration() -> None:
    out = effective_affect(phone(), TextAffect(0.0, "VENTING"), NOW)
    assert out is not None
    assert out.frustration_ui == pytest.approx(0.4)


def test_deciding_adds_020_urgency_only() -> None:
    out = effective_affect(phone(), TextAffect(0.0, "DECIDING"), NOW)
    assert out is not None
    assert out.urgency_task == pytest.approx(0.4)
    assert out.frustration_ui == pytest.approx(0.1)


def test_reask_and_venting_stack() -> None:
    out = effective_affect(phone(), TextAffect(0.9, "VENTING"), NOW)
    assert out is not None
    assert out.frustration_ui == pytest.approx(0.65)


def test_explicit_stance_cmd_changes_nothing() -> None:
    p = phone()
    assert effective_affect(p, TextAffect(0.0, "EXPLICIT_STANCE_CMD"), NOW) == p


def test_values_are_capped_at_one() -> None:
    out = effective_affect(
        phone(frustration_ui=0.9, urgency_task=0.95), TextAffect(0.9, "VENTING"), NOW
    )
    assert out is not None
    assert out.frustration_ui == 1.0
    out2 = effective_affect(phone(urgency_task=0.95), TextAffect(0.0, "DECIDING"), NOW)
    assert out2 is not None
    assert out2.urgency_task == 1.0


def test_other_fields_and_updated_at_keep_phone_values() -> None:
    p = phone()
    out = effective_affect(p, TextAffect(0.9, "VENTING"), NOW)
    assert out is not None
    assert out.arousal_phys == p.arousal_phys
    assert out.fatigue_cog == p.fatigue_cog
    assert out.confidence == p.confidence
    assert out.updated_at == p.updated_at


# --- Req 16.10 / 16.11 -----------------------------------------------------------------------


def test_no_phone_estimate_uses_zero_vector_with_confidence_half() -> None:
    out = effective_affect(None, TextAffect(0.9, "VENTING"), NOW)
    assert out is not None
    assert out.arousal_phys == 0.0
    assert out.fatigue_cog == 0.0
    assert out.urgency_task == 0.0
    assert out.confidence == 0.5
    assert out.updated_at == NOW
    assert out.frustration_ui == pytest.approx(0.55)


def test_no_phone_deciding_gives_urgency() -> None:
    out = effective_affect(None, TextAffect(0.0, "DECIDING"), NOW)
    assert out is not None
    assert out.urgency_task == pytest.approx(0.2)


def test_text_unavailable_returns_phone_unchanged() -> None:
    p = phone()
    assert effective_affect(p, None, NOW) == p


def test_both_missing_is_none() -> None:
    assert effective_affect(None, None, NOW) is None


# --- Req 16.13 staleness ---------------------------------------------------------------------


@dataclass
class Sess:
    effective_affect: AffectEstimate | None


def test_latest_affect_fresh_is_returned() -> None:
    e = phone(updated_at=NOW - 5_000)
    assert latest_affect(Sess(e), NOW) == e


def test_latest_affect_exactly_30s_is_kept() -> None:
    e = phone(updated_at=NOW - 30_000)
    assert latest_affect(Sess(e), NOW) == e


def test_latest_affect_older_than_30s_is_none() -> None:
    assert latest_affect(Sess(phone(updated_at=NOW - 30_001)), NOW) is None


def test_latest_affect_none_stays_none() -> None:
    assert latest_affect(Sess(None), NOW) is None


def test_staleness_uses_phone_updated_at_after_combination() -> None:
    p = phone(updated_at=NOW - 40_000)
    eff = effective_affect(p, TextAffect(0.9, "VENTING"), NOW)
    assert latest_affect(Sess(eff), NOW) is None


def test_zero_vector_base_is_fresh_at_creation() -> None:
    eff = effective_affect(None, TextAffect(0.0, "VENTING"), NOW)
    assert latest_affect(Sess(eff), NOW + 29_000) == eff
    assert latest_affect(Sess(eff), NOW + 31_000) is None


# --- classify_text_affect (Req 16.7, 16.8, 16.11) ---------------------------------------------


def test_classify_returns_reask_and_stance() -> None:
    fake = FakeCall({"is_semantic_reask": bool_result(0.8), "message_stance": choice_result("VENTING")})
    out = run(classify_text_affect("ugh again", ["a", "b"], call=fake))
    assert out == TextAffect(reask_p=0.8, stance="VENTING")


def test_classify_makes_one_batched_call_with_both_questions() -> None:
    fake = FakeCall({"is_semantic_reask": bool_result(0.1), "message_stance": choice_result("ASKING")})
    run(classify_text_affect("hi", [], call=fake))
    assert len(fake.calls) == 1
    site, _, questions = fake.calls[0]
    assert site == "text_affect"
    assert set(questions) == {"is_semantic_reask", "message_stance"}


def test_state_has_new_text_and_only_last_three_previous_inputs() -> None:
    state = text_affect_state("new", ["u1", "u2", "u3", "u4", "u5"])
    assert state["text"] == "new"
    assert state["previous_user_inputs"] == ["u3", "u4", "u5"]


def test_state_with_fewer_than_three_previous_inputs() -> None:
    assert text_affect_state("new", ["u1"])["previous_user_inputs"] == ["u1"]


def test_classify_safe_default_is_none() -> None:
    fake = FakeCall(
        {
            "is_semantic_reask": bool_result(0.9, SAFE_DEFAULT_MODEL_VERSION),
            "message_stance": choice_result("VENTING"),
        }
    )
    assert run(classify_text_affect("x", [], call=fake)) is None


def test_classify_missing_question_is_none() -> None:
    fake = FakeCall({"is_semantic_reask": bool_result(0.9)})
    assert run(classify_text_affect("x", [], call=fake)) is None


def test_classify_unknown_stance_is_none() -> None:
    probs = {"OTHER": 1.0}
    bad = JevChoiceResult(top_choice="OTHER", probabilities=probs, confidence=0.9, model_version="tev1")
    fake = FakeCall({"is_semantic_reask": bool_result(0.9), "message_stance": bad})
    assert run(classify_text_affect("x", [], call=fake)) is None


# --- Req 16.4: the backend only accepts the six summary fields ---------------------------------


def test_affect_estimate_rejects_extra_raw_fields() -> None:
    with pytest.raises(Exception):
        AffectEstimate(
            arousal_phys=0.1,
            frustration_ui=0.1,
            urgency_task=0.1,
            fatigue_cog=0.1,
            confidence=0.9,
            updated_at=1,
            accel_samples=[1.0, 2.0],  # type: ignore[call-arg]
        )


def test_affect_estimate_field_set_is_exactly_the_six_keys() -> None:
    assert set(AffectEstimate.model_fields) == {
        "arousal_phys",
        "frustration_ui",
        "urgency_task",
        "fatigue_cog",
        "confidence",
        "updated_at",
    }
