"""Locked Hypothesis harness for task 24.4, Property 34.

Property IR
===========
* For every valid phone AffectEstimate, text-affect probability, and stance,
  ``effective_affect`` preserves the phone components, adds the Requirement
  16.9 adjustments, and caps Frustration_ui and Urgency_task at 1.0.
* For a missing phone estimate, text evidence starts from the specified zero
  vector, uses confidence 0.5, and changes only the text-adjusted components.
* A classifier failure has no text result and leaves the latest phone estimate
  unchanged.
* ``latest_affect`` returns the effective estimate through the 30-second
  boundary and returns null only when it is more than 30 seconds old.

The task specification does not provide a zero-logic Python stub.  This
harness therefore uses the public interface named by design component 15:
``capme.affect.combine.effective_affect`` and
``capme.affect.combine.latest_affect``.  ``TextAffect`` is represented by a
small attribute object because the specification fixes its fields but does not
fix a model class or module path.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

from hypothesis import given, settings, strategies as st

from capme.affect.combine import effective_affect, latest_affect
from capme.csp.models import AffectEstimate


@dataclass(frozen=True)
class _PhoneEstimate:
    arousal_phys: float
    frustration_ui: float
    urgency_task: float
    fatigue_cog: float
    confidence: float
    updated_at: int

    def as_model(self) -> AffectEstimate:
        return AffectEstimate(
            arousal_phys=self.arousal_phys,
            frustration_ui=self.frustration_ui,
            urgency_task=self.urgency_task,
            fatigue_cog=self.fatigue_cog,
            confidence=self.confidence,
            updated_at=self.updated_at,
        )


@st.composite
def _phone_estimates(draw: st.DrawFn) -> _PhoneEstimate:
    value = st.floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False)
    return _PhoneEstimate(
        arousal_phys=draw(value),
        frustration_ui=draw(value),
        urgency_task=draw(value),
        fatigue_cog=draw(value),
        confidence=draw(value),
        updated_at=draw(st.integers(min_value=0, max_value=10**12)),
    )


_STANCES = ("VENTING", "ASKING", "DECIDING", "EXPLICIT_STANCE_CMD")


@st.composite
def _text_affect(draw: st.DrawFn) -> Any:
    return SimpleNamespace(
        reask_p=draw(st.floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False)),
        stance=draw(st.sampled_from(_STANCES)),
    )


def _expected_adjustment(phone: _PhoneEstimate | None, text: Any, now_ms: int) -> dict[str, float | int]:
    base = phone or _PhoneEstimate(0.0, 0.0, 0.0, 0.0, 0.5, now_ms)
    return {
        "arousal_phys": base.arousal_phys,
        "frustration_ui": min(
            1.0,
            base.frustration_ui
            + (0.25 if text.reask_p >= 0.75 else 0.0)
            + (0.30 if text.stance == "VENTING" else 0.0),
        ),
        "urgency_task": min(
            1.0,
            base.urgency_task + (0.20 if text.stance == "DECIDING" else 0.0),
        ),
        "fatigue_cog": base.fatigue_cog,
        "confidence": base.confidence,
        "updated_at": base.updated_at,
    }


@settings(max_examples=200, deadline=None)
@given(phone=_phone_estimates(), text=_text_affect(), now_ms=st.integers(min_value=0, max_value=10**12))
def test_effective_affect_applies_text_adjustments_and_keeps_every_component_bounded(
    phone: _PhoneEstimate,
    text: Any,
    now_ms: int,
) -> None:
    """Property 34 / Requirements 16.9 and 16.10: text combination is bounded."""

    result = effective_affect(phone.as_model(), text, now_ms)
    expected = _expected_adjustment(phone, text, now_ms)

    assert result is not None
    for field, value in expected.items():
        assert getattr(result, field) == value
    for field in (
        "arousal_phys",
        "frustration_ui",
        "urgency_task",
        "fatigue_cog",
        "confidence",
    ):
        assert 0.0 <= getattr(result, field) <= 1.0


@settings(max_examples=150, deadline=None)
@given(text=_text_affect(), now_ms=st.integers(min_value=0, max_value=10**12))
def test_text_evidence_without_phone_estimate_uses_the_zero_vector(text: Any, now_ms: int) -> None:
    """Property 34 / Requirement 16.10: text evidence can stand alone."""

    result = effective_affect(None, text, now_ms)
    expected = _expected_adjustment(None, text, now_ms)

    assert result is not None
    assert result.arousal_phys == 0.0
    assert result.fatigue_cog == 0.0
    assert result.confidence == 0.5
    assert result.updated_at == now_ms
    assert result.frustration_ui == expected["frustration_ui"]
    assert result.urgency_task == expected["urgency_task"]


@settings(max_examples=150, deadline=None)
@given(phone=_phone_estimates(), now_ms=st.integers(min_value=0, max_value=10**12))
def test_classifier_failure_leaves_phone_estimate_unchanged(phone: _PhoneEstimate, now_ms: int) -> None:
    """Property 34 / Requirement 16.11: a failed text call is fail-safe."""

    source = phone.as_model()
    result = effective_affect(source, None, now_ms)

    assert result is source or result == source


@settings(max_examples=200, deadline=None)
@given(
    phone=_phone_estimates(),
    age_ms=st.integers(min_value=-100_000, max_value=30_001),
)
def test_latest_affect_uses_a_strict_thirty_second_staleness_boundary(
    phone: _PhoneEstimate,
    age_ms: int,
) -> None:
    """Property 34 / Requirement 16.13: only estimates older than 30 seconds expire."""

    now_ms = phone.updated_at + age_ms
    result = latest_affect(SimpleNamespace(effective_affect=phone.as_model()), now_ms)

    if age_ms > 30_000:
        assert result is None
    else:
        assert result is not None
        assert result == phone.as_model()


@given(now_ms=st.integers(min_value=0, max_value=10**12))
def test_latest_affect_without_an_estimate_is_null(now_ms: int) -> None:
    """Property 34 / Requirement 16.13: no effective estimate stays absent."""

    assert latest_affect(SimpleNamespace(effective_affect=None), now_ms) is None
