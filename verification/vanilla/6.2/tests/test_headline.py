"""headline_ceiling (Req 10.2, 10.3)."""

from __future__ import annotations

import pytest

from capme.csp.headline import AROUSAL_KNEE, MAX_HEADLINE_WORDS, headline_ceiling
from capme.csp.models import AffectEstimate


def affect(arousal: float, **overrides: float) -> AffectEstimate:
    values = dict(arousal_phys=arousal, frustration_ui=0.2, urgency_task=0.3, fatigue_cog=0.4, confidence=0.9)
    values.update(overrides)
    return AffectEstimate(updated_at=1_700_000_000_000, **values)


def test_constants() -> None:
    assert MAX_HEADLINE_WORDS == 32
    assert AROUSAL_KNEE == 0.55


def test_no_affect_estimate_gives_the_full_ceiling() -> None:
    assert headline_ceiling(None) == 32


@pytest.mark.parametrize("arousal", [0.0, 0.1, 0.3, 0.5, 0.54, 0.55])
def test_arousal_at_or_below_the_knee_gives_32(arousal: float) -> None:
    assert headline_ceiling(affect(arousal)) == 32


def test_ceiling_at_full_arousal_is_12() -> None:
    assert headline_ceiling(affect(1.0)) == 12


@pytest.mark.parametrize(
    "arousal,expected",
    [
        (0.775, 22),  # exactly halfway: 32 - 10
        (0.6, 30),  # 29.78 rounds to 30
        (0.65, 28),  # 27.56 -> 28
        (0.7, 25),  # 25.33 -> 25
        (0.8, 21),  # 20.89 -> 21
        (0.9, 16),  # 16.44 -> 16
        (0.95, 14),  # 14.22 -> 14
        (0.99, 12),  # 12.44 -> 12
    ],
)
def test_ceiling_in_the_falling_region(arousal: float, expected: float) -> None:
    assert headline_ceiling(affect(arousal)) == expected


def test_just_above_the_knee_still_rounds_to_32() -> None:
    assert headline_ceiling(affect(0.5501)) == 32
    assert headline_ceiling(affect(0.56)) == 32


def test_ceiling_is_an_int() -> None:
    assert isinstance(headline_ceiling(affect(0.7)), int)
    assert isinstance(headline_ceiling(None), int)


def test_ceiling_never_increases_as_arousal_rises() -> None:
    previous = headline_ceiling(affect(0.0))
    for step in range(1, 101):
        current = headline_ceiling(affect(step / 100))
        assert current <= previous, step
        previous = current


def test_ceiling_stays_between_12_and_32_across_the_range() -> None:
    for step in range(0, 101):
        assert 12 <= headline_ceiling(affect(step / 100)) <= 32


def test_other_affect_fields_do_not_change_the_ceiling() -> None:
    base = headline_ceiling(affect(0.8))
    assert headline_ceiling(affect(0.8, frustration_ui=1.0, urgency_task=1.0, fatigue_cog=1.0, confidence=0.0)) == base
    assert headline_ceiling(affect(0.3, frustration_ui=1.0)) == 32


def test_exact_half_rounds_up() -> None:
    # arousal 0.56125 gives exactly 31.5, which rounds up to 32 (banker's rounding would also give 32);
    # 0.58375 gives 30.5, which rounds up to 31 (banker's rounding would give 30).
    assert headline_ceiling(affect(0.56125)) == 32
    assert headline_ceiling(affect(0.58375)) == 31


def test_fractions_below_half_round_down() -> None:
    assert headline_ceiling(affect(0.58)) == 31  # 30.67 -> 31
    assert headline_ceiling(affect(0.5625)) == 31  # 31.44 -> 31
    assert headline_ceiling(affect(0.5675)) == 31  # 31.22 -> 31
