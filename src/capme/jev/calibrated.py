"""Application of the active L5 calibration map (Req 18.10 to 18.13, 21.23 context).

A map is a monotone non-decreasing list of ``(raw, calibrated)`` points, as
produced by the isotonic fit in ``evolution/calibration.py`` (task 29.2).
Between points the map interpolates linearly; outside the first and last raw
value it is clamped to the end values. ``apply`` runs before any threshold
comparison. Fitting and activation are not done here.

State is process-local. ``callsites.configure`` clears it.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Sequence

from capme.jev.client import (
    JevBoolResult,
    JevChoiceResult,
    JevResult,
    JevScoreResult,
    question_key,
)

Points = tuple[tuple[float, float], ...]

_ACTIVE: dict[str, Points] = {}


def install(question: str, points: Sequence[tuple[float, float]]) -> None:
    """Make ``points`` the active map for ``question`` (replacing any earlier one).

    Raises ValueError unless there is at least one point, every value is finite
    and in [0, 1], raw values are distinct, and calibrated values do not
    decrease as raw values increase.
    """

    ordered = sorted((float(raw), float(calibrated)) for raw, calibrated in points)
    if not ordered:
        raise ValueError("a calibration map needs at least one point")
    for raw, calibrated in ordered:
        if not (math.isfinite(raw) and math.isfinite(calibrated)):
            raise ValueError("calibration points must be finite")
        if not (0.0 <= raw <= 1.0 and 0.0 <= calibrated <= 1.0):
            raise ValueError("calibration points must lie in [0, 1]")
    for (raw_a, cal_a), (raw_b, cal_b) in zip(ordered, ordered[1:], strict=False):
        if raw_a == raw_b:
            raise ValueError("calibration raw values must be distinct")
        if cal_b < cal_a:
            raise ValueError("calibration map must be monotone non-decreasing")
    _ACTIVE[question_key(question)] = tuple(ordered)


def clear(question: str | None = None) -> None:
    """Remove the active map of one question, or of every question."""

    if question is None:
        _ACTIVE.clear()
    else:
        _ACTIVE.pop(question_key(question), None)


def active_map(question: str) -> Points | None:
    return _ACTIVE.get(question_key(question))


def _interpolate(points: Points, raw: float) -> float:
    if raw <= points[0][0]:
        return points[0][1]
    if raw >= points[-1][0]:
        return points[-1][1]
    upper = bisect_right([x for x, _ in points], raw)
    x0, y0 = points[upper - 1]
    x1, y1 = points[upper]
    value = y0 + (raw - x0) / (x1 - x0) * (y1 - y0)
    return min(1.0, max(0.0, value))


def calibrate_probability(question: str, probability: float) -> float:
    """Map one raw probability through the active map; identity when none is active."""

    if not math.isfinite(probability):
        raise ValueError("probability must be finite")
    points = _ACTIVE.get(question_key(question))
    return probability if points is None else _interpolate(points, probability)


def apply(question: str, result: JevResult) -> JevResult:
    """Return ``result`` with the active map for ``question`` applied.

    Bool: ``probability_true``. Score: ``value``. Choice: every option
    probability, then renormalised; ``top_choice`` is kept, because a monotone
    map can tie options but never reorder them. ``confidence``,
    ``model_version`` and a score's ``level_probabilities`` are unchanged.
    With no active map the same object is returned.
    """

    points = _ACTIVE.get(question_key(question))
    if points is None:
        return result
    if isinstance(result, JevBoolResult):
        return JevBoolResult(
            probability_true=_interpolate(points, result.probability_true),
            confidence=result.confidence,
            model_version=result.model_version,
        )
    if isinstance(result, JevScoreResult):
        return JevScoreResult(
            value=_interpolate(points, result.value),
            level_probabilities=result.level_probabilities,
            confidence=result.confidence,
            model_version=result.model_version,
        )
    mapped = {k: _interpolate(points, p) for k, p in result.probabilities.items()}
    total = math.fsum(mapped.values())
    if total <= 0.0:
        return result  # the map erased all mass; keep the classifier answer
    return JevChoiceResult(
        top_choice=result.top_choice,
        probabilities={k: p / total for k, p in mapped.items()},
        confidence=result.confidence,
        model_version=result.model_version,
    )
