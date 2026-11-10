"""Backend combination of the phone AffectEstimate with text evidence (Req 16.7-16.13).

``classify_text_affect`` makes the one batched ``text_affect`` Jev call (state = the new text
plus the previous 3 user inputs received by the CAPME_Bridge, Req 16.7, 16.8).
``effective_affect`` applies the Req 16.9 and 16.10 adjustments; ``latest_affect`` applies the
30 s staleness rule (Req 16.13). The AffectEstimate is never an input to ``risk_tier`` or
``allowed_surfaces`` (Req 16.15); nothing here touches either.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from capme.csp.models import AffectEstimate
from capme.jev import callsites
from capme.jev.client import JevBoolResult, JevChoiceResult, JevQuestion, JevResult, is_safe_default

TEXT_AFFECT_SITE = "text_affect"
STANCES = ("VENTING", "ASKING", "DECIDING", "EXPLICIT_STANCE_CMD")
HISTORY_INPUTS = 3
REASK_THRESHOLD = 0.75
REASK_FRUSTRATION = 0.25
VENTING_FRUSTRATION = 0.30
DECIDING_URGENCY = 0.20
ZERO_VECTOR_CONFIDENCE = 0.5
STALE_AFTER_MS = 30_000

JevCall = Callable[[str, dict[str, Any] | str, dict[str, JevQuestion]], Awaitable[dict[str, JevResult]]]


@dataclass(frozen=True)
class TextAffect:
    """Result of the ``text_affect`` call: ``is_semantic_reask`` probability and stance."""

    reask_p: float
    stance: str


class _HasEffectiveAffect(Protocol):
    @property
    def effective_affect(self) -> AffectEstimate | None: ...


def text_affect_questions() -> dict[str, JevQuestion]:
    return {
        "is_semantic_reask": JevQuestion(
            type="noul",
            instructions="Does the new message repeat a request the user already made?",
        ),
        "message_stance": JevQuestion(
            type="choice",
            instructions="What is the user's stance in the new message?",
            criteria={name: None for name in STANCES},
        ),
    }


def text_affect_state(new_text: str, previous_inputs: Sequence[str]) -> dict[str, Any]:
    """State of the call: only bridge-received user inputs (Req 16.8), last 3 before the new one."""

    history = list(previous_inputs)[-HISTORY_INPUTS:]
    return {"text": new_text, "previous_user_inputs": history}


async def classify_text_affect(
    new_text: str,
    previous_inputs: Sequence[str],
    *,
    call: JevCall = callsites.call,
) -> TextAffect | None:
    """One batched Jev call. ``None`` on error, timeout or any safe default (Req 16.11)."""

    results = await call(
        TEXT_AFFECT_SITE, text_affect_state(new_text, previous_inputs), text_affect_questions()
    )
    reask = results.get("is_semantic_reask")
    stance = results.get("message_stance")
    if not isinstance(reask, JevBoolResult) or not isinstance(stance, JevChoiceResult):
        return None
    if is_safe_default(reask) or is_safe_default(stance):
        return None
    if stance.top_choice not in STANCES:
        return None
    return TextAffect(reask_p=reask.probability_true, stance=stance.top_choice)


def effective_affect(
    phone: AffectEstimate | None, text: TextAffect | None, now_ms: int
) -> AffectEstimate | None:
    if text is None:
        return phone  # Req 16.11
    base = phone or AffectEstimate(
        arousal_phys=0.0,
        frustration_ui=0.0,
        urgency_task=0.0,
        fatigue_cog=0.0,
        confidence=ZERO_VECTOR_CONFIDENCE,
        updated_at=now_ms,
    )  # Req 16.10
    frustration = base.frustration_ui
    if text.reask_p >= REASK_THRESHOLD:
        frustration += REASK_FRUSTRATION
    if text.stance == "VENTING":
        frustration += VENTING_FRUSTRATION
    urgency = base.urgency_task + (DECIDING_URGENCY if text.stance == "DECIDING" else 0.0)
    return base.model_copy(
        update={"frustration_ui": min(1.0, frustration), "urgency_task": min(1.0, urgency)}
    )  # Req 16.9


def latest_affect(session: _HasEffectiveAffect, now_ms: int) -> AffectEstimate | None:
    """Req 16.12, 16.13: the effective estimate, or None when more than 30 s old."""

    estimate = session.effective_affect
    if estimate is None or now_ms - estimate.updated_at > STALE_AFTER_MS:
        return None
    return estimate
