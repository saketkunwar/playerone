"""Deterministic risk classification (design component 12; Req 13.1-13.5, 16.15, 21.13, 21.17).

The inputs are the HitlProposal and the Jev_Core answers only. No affect, urgency or mood value
reaches this module.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Annotated, Any, Protocol

from pydantic import BaseModel, ConfigDict, Field

from capme.csp.models import HitlProposal, RiskTier
from capme.hitl.scopes import CriticalScope, intersects

REVERSIBLE_FLOOR = 0.95


class _TopChoice(Protocol):
    @property
    def top_choice(self) -> Any: ...


class _Probability(Protocol):
    @property
    def probability_true(self) -> float: ...


class JevAnswers(Protocol):
    """The two answers of the ``mutation_risk`` Jev_Core call site."""

    @property
    def risk_tier(self) -> _TopChoice: ...

    @property
    def reversible(self) -> _Probability: ...


class RiskClassification(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    risk_tier: RiskTier
    reversible: Annotated[float, Field(ge=0, le=1)]


def classify_risk(
    p: HitlProposal,
    ans: JevAnswers | None,
    scopes: Sequence[CriticalScope],
) -> RiskClassification:
    """``ans`` is None when the classifier errored, timed out or is not ready (Req 13.4)."""
    tier: RiskTier
    if ans is None:
        tier, rev = RiskTier.HIGH_CRITICAL, 0.0
    else:
        choice = ans.risk_tier.top_choice
        tier = RiskTier[choice] if isinstance(choice, str) else RiskTier(choice)
        rev = float(ans.reversible.probability_true)
        if rev < REVERSIBLE_FLOOR:
            tier = max(tier, RiskTier.MEDIUM)  # Req 13.2
    if any(intersects(s, p.target_scope) for s in scopes):
        tier = RiskTier.HIGH_CRITICAL  # Req 13.3
    return RiskClassification(risk_tier=tier, reversible=rev)
