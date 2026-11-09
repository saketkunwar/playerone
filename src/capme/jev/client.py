"""Jev_Classifier interface: question and result models, the JevClient protocol,
and the pure mapping from a System One answer to a typed result.

Implements Requirements 21.1 to 21.5, 21.10 and 21.20 (design component 18).
Nothing here performs I/O. The HTTP client is ``capme.jev.ollama`` (task 10.4).
Thresholds are never compared here; callers compare them (Req 21.20).
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Annotated, Any, Literal, Protocol, TypeGuard

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

if TYPE_CHECKING:
    from capme.jev.ollama import OllamaJevClient

__all__ = [
    "SAFE_DEFAULT_MODEL_VERSION",
    "JevBoolResult",
    "JevChoiceResult",
    "JevClient",
    "JevMalformedResponse",
    "JevQuestion",
    "JevResult",
    "JevScoreResult",
    "NotReady",
    "OllamaJevClient",
    "QuestionType",
    "is_safe_default",
    "map_answer",
    "question_key",
    "result_is_valid",
]

QuestionType = Literal["choice", "score", "noul"]

#: ``model_version`` carried by every call-site safe default, so a consumer can
#: tell a default from a classifier answer with :func:`is_safe_default`.
SAFE_DEFAULT_MODEL_VERSION = "safe_default"

_SUM_TOLERANCE = 1e-6

#: Per-question templates: ``e_<i>_<j>`` span-entailment questions and the
#: per-entry ``pin_superseded_by_turn_<id>`` scores share one calibration map,
#: one degraded flag and one safe default each.
SPAN_ENTAILMENT_PATTERN = re.compile(r"^e_\d+_\d+$")
PIN_SUPERSEDED_PATTERN = re.compile(r"^pin_superseded_by_turn_.+$")

Probability = Annotated[float, Field(ge=0.0, le=1.0, allow_inf_nan=False)]

_RESULT_CONFIG = ConfigDict(extra="forbid", frozen=True, strict=True)


class NotReady(Exception):
    """Raised by a client's ``evaluate`` while it is not ready (Req 21.13, 21.14)."""


class JevMalformedResponse(ValueError):
    """A System One answer that cannot be mapped to a valid result."""


class JevQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: QuestionType
    instructions: str
    # choice: option -> description; score: ordered levels; noul: None
    criteria: dict[str, str | None] | list[str] | None = None


class JevChoiceResult(BaseModel):
    model_config = _RESULT_CONFIG

    top_choice: str
    probabilities: dict[str, Probability]
    confidence: Probability
    model_version: str

    @model_validator(mode="after")
    def _check_distribution(self) -> JevChoiceResult:
        if self.top_choice not in self.probabilities:
            raise ValueError("top_choice is not one of the probabilities")
        if abs(math.fsum(self.probabilities.values()) - 1.0) > _SUM_TOLERANCE:
            raise ValueError("choice probabilities must sum to 1 within 1e-6")
        return self


class JevScoreResult(BaseModel):
    model_config = _RESULT_CONFIG

    value: Probability
    level_probabilities: Annotated[list[Probability], Field(min_length=2)]
    confidence: Probability
    model_version: str

    @model_validator(mode="after")
    def _check_distribution(self) -> JevScoreResult:
        if abs(math.fsum(self.level_probabilities) - 1.0) > _SUM_TOLERANCE:
            raise ValueError("level probabilities must sum to 1 within 1e-6")
        return self


class JevBoolResult(BaseModel):
    model_config = _RESULT_CONFIG

    probability_true: Probability
    confidence: Probability
    model_version: str


JevResult = JevChoiceResult | JevScoreResult | JevBoolResult


class JevClient(Protocol):
    """Classifier transport. ``evaluate`` returns the same keys in request order
    (Req 21.5) and raises :class:`NotReady`, without network I/O, while not ready."""

    async def evaluate(
        self,
        state: dict[str, Any] | str,
        questions: dict[str, JevQuestion],
        *,
        timeout_s: float,
    ) -> dict[str, JevResult]: ...

    @property
    def ready(self) -> bool: ...


def is_safe_default(result: JevResult) -> bool:
    """True when ``result`` is a call-site safe default, not a classifier answer."""

    return result.model_version == SAFE_DEFAULT_MODEL_VERSION


def question_key(question: str) -> str:
    """Canonical key for calibration and degraded status of a question name."""

    if SPAN_ENTAILMENT_PATTERN.match(question):
        return "span_entailment"
    if PIN_SUPERSEDED_PATTERN.match(question):
        return "pin_superseded_by_turn"
    return question


def result_is_valid(result: object) -> TypeGuard[JevResult]:
    """Defence in depth for results that bypassed model validation (for example
    ``model_construct`` or a foreign object): type, finite values, ranges, sums."""

    def unit(value: object) -> bool:
        return (
            isinstance(value, float)
            and math.isfinite(value)
            and 0.0 <= value <= 1.0
        )

    if not isinstance(result, JevChoiceResult | JevScoreResult | JevBoolResult):
        return False
    if not isinstance(result.model_version, str) or not unit(result.confidence):
        return False
    if isinstance(result, JevBoolResult):
        return unit(result.probability_true)
    if isinstance(result, JevScoreResult):
        levels = result.level_probabilities
        return (
            unit(result.value)
            and len(levels) >= 2
            and all(unit(p) for p in levels)
            and abs(math.fsum(levels) - 1.0) <= _SUM_TOLERANCE
        )
    probabilities = result.probabilities
    return (
        bool(probabilities)
        and result.top_choice in probabilities
        and all(unit(p) for p in probabilities.values())
        and abs(math.fsum(probabilities.values()) - 1.0) <= _SUM_TOLERANCE
    )


# --- response mapping (Req 21.1 to 21.4, 21.10) -------------------------------


def _number(value: object, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise JevMalformedResponse(f"{what} is not a number")
    number = float(value)
    if not math.isfinite(number):
        raise JevMalformedResponse(f"{what} is not finite")
    return number


def _unit(value: object, what: str) -> float:
    number = _number(value, what)
    if not 0.0 <= number <= 1.0:
        raise JevMalformedResponse(f"{what} is outside [0, 1]")
    return number


def _map_choice(answer: Mapping[str, Any], model_version: str) -> JevChoiceResult:
    choice = answer.get("choice")
    raw = answer.get("probabilities")
    if not isinstance(choice, str) or not isinstance(raw, Mapping) or not raw:
        raise JevMalformedResponse("choice answer needs choice and probabilities")
    parsed: dict[str, float] = {}
    for option, value in raw.items():
        if not isinstance(option, str):
            raise JevMalformedResponse("choice option is not a string")
        number = _number(value, "choice probability")
        if number < 0.0:
            raise JevMalformedResponse("choice probability is negative")
        parsed[option] = number
    total = math.fsum(parsed.values())
    if choice not in parsed or total <= 0.0:
        raise JevMalformedResponse("choice is not a positive-mass option")
    return JevChoiceResult(
        top_choice=choice,
        probabilities={option: value / total for option, value in parsed.items()},
        confidence=_unit(answer.get("confidence"), "confidence"),
        model_version=model_version,
    )


def _map_score(answer: Mapping[str, Any], model_version: str) -> JevScoreResult:
    legend = answer.get("legend")
    raw = answer.get("probabilities")
    if (
        isinstance(legend, str)
        or not isinstance(legend, Sequence)
        or isinstance(raw, str)
        or not isinstance(raw, Sequence)
    ):
        raise JevMalformedResponse("score answer needs legend and probabilities")
    levels = len(legend)
    if levels < 2 or len(raw) != levels:
        raise JevMalformedResponse("score needs n >= 2 levels and n probabilities")
    index_number = _number(answer.get("score"), "score")
    if not index_number.is_integer() or not 0 <= index_number <= levels - 1:
        raise JevMalformedResponse("score index is outside the legend")
    probabilities = [_unit(value, "level probability") for value in raw]
    total = math.fsum(probabilities)
    if abs(total - 1.0) > _SUM_TOLERANCE:
        if total <= 0.0:
            raise JevMalformedResponse("level probabilities have no mass")
        probabilities = [value / total for value in probabilities]
    return JevScoreResult(
        value=int(index_number) / (levels - 1),
        level_probabilities=probabilities,
        confidence=_unit(answer.get("confidence"), "confidence"),
        model_version=model_version,
    )


def _map_noul(answer: Mapping[str, Any], model_version: str) -> JevBoolResult:
    probability = _unit(answer.get("noul"), "noul")
    return JevBoolResult(
        probability_true=probability,
        confidence=2.0 * abs(probability - 0.5),  # the API returns none for noul
        model_version=model_version,
    )


def map_answer(answer: Mapping[str, Any], model_version: str) -> JevResult:
    """Map one System One answer to a result and attach ``model_version``.

    choice: probabilities renormalised to sum to 1. score: ``value = s / (n - 1)``
    with ``n = len(legend)``. noul: ``confidence = 2 * abs(p - 0.5)``.
    Raises :class:`JevMalformedResponse` for any answer that is not valid.
    """

    kind = answer.get("type")
    try:
        if kind == "choice":
            return _map_choice(answer, model_version)
        if kind == "score":
            return _map_score(answer, model_version)
        if kind == "noul":
            return _map_noul(answer, model_version)
    except ValidationError as error:
        raise JevMalformedResponse(str(error)) from error
    raise JevMalformedResponse(f"unknown answer type {kind!r}")


def __getattr__(name: str) -> object:
    # OllamaJevClient lives in capme.jev.ollama (design layout) and imports this
    # module, so it is re-exported lazily to avoid an import cycle.
    if name == "OllamaJevClient":
        from capme.jev.ollama import OllamaJevClient

        return OllamaJevClient
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
