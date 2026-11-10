"""CSP enrichment after validation (design component 2, "Enrichment order"; Req 11, 12, 13.1-13.4).

Steps, in order: optional L2 priors, Allen conflicts (with L4 reclassification when a store is
given), claim derivations with Allen precedence, Belnap aggregation, risk classification of
the HITL_Proposal, and the verified earcon. Only ``epistemic/conflicts.py`` marks
CONFLICT_DETECTED; this module passes the Allen result on as the ``allen_conflict`` flag.

Persisting to L3/L4 and PKM changes are other components; ``persist`` is the hook for them.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

from capme.csp.earcon_rule import verified_cue
from capme.csp.models import CSP, EpistemicDerivation, HitlProposal, RiskTier
from capme.epistemic.belnap import dominant
from capme.epistemic.conflicts import enrich_conflicts, enrich_with_open_conflicts
from capme.epistemic.derivation import SpanEntailmentClient, derive
from capme.hitl.risk import RiskClassification, classify_risk
from capme.hitl.scopes import CriticalScope
from capme.jev import callsites
from capme.jev.client import JevBoolResult, JevChoiceResult, JevQuestion, is_safe_default
from capme.memory.l4 import L4Store

_log = logging.getLogger("capme.csp.enrich")

MUTATION_RISK_SITE = "mutation_risk"
_TIER_DESCRIPTIONS: dict[str, str | None] = {
    "NONE": "no effect outside the conversation",
    "LOW": "small, easily undone change",
    "MEDIUM": "meaningful change that can be undone with effort",
    "HIGH_CRITICAL": "hard to undo or affecting critical resources",
}

Hook = Callable[[CSP], Awaitable[CSP]]


@dataclass(frozen=True)
class _Answers:
    """The two ``mutation_risk`` answers in the shape ``classify_risk`` reads."""

    risk_tier: JevChoiceResult
    reversible: JevBoolResult


async def risk_answers(p: HitlProposal) -> _Answers | None:
    """None when the classifier errored, timed out, is not ready or returned a safe default
    (Req 13.4, 21.13, 21.17). The state holds the proposal fields only (Req 13.5)."""
    state = {
        "target_resource": p.target_resource,
        "target_scope": p.target_scope,
        "state_before": p.state_before,
        "state_after": p.state_after,
        "human_rationale": p.human_rationale,
    }
    questions = {
        "risk_tier": JevQuestion(
            type="choice",
            instructions="How risky is this change?",
            criteria=dict(_TIER_DESCRIPTIONS),
        ),
        "reversible": JevQuestion(type="noul", instructions="Can this change be fully undone?"),
    }
    results = await callsites.call(MUTATION_RISK_SITE, state, questions)
    tier, reversible = results["risk_tier"], results["reversible"]
    if (
        is_safe_default(tier)
        or is_safe_default(reversible)
        or not isinstance(tier, JevChoiceResult)
        or not isinstance(reversible, JevBoolResult)
    ):
        return None
    return _Answers(risk_tier=tier, reversible=reversible)


class CspEnricher:
    def __init__(
        self,
        jev: SpanEntailmentClient,
        *,
        l4: L4Store | None = None,
        scopes: Sequence[CriticalScope] = (),
        priors: Hook | None = None,
        persist: Hook | None = None,
    ) -> None:
        self._jev = jev
        self._l4 = l4
        self._scopes = scopes
        self._priors = priors
        self._persist = persist

    async def _allen(self, csp: CSP) -> CSP:
        if self._l4 is not None:
            try:
                return await enrich_with_open_conflicts(self._l4, csp)
            except Exception:  # noqa: BLE001 - a store failure must not lose the turn
                _log.warning("L4 reclassification failed; using the CSP-local result")
        return enrich_conflicts(csp)

    async def _derive(self, csp: CSP) -> CSP:
        spans = {s.span_id: s for s in csp.provenance_ledger}
        claims = [
            await derive(
                claim,
                spans,
                self._jev,
                allen_conflict=claim.derivation is EpistemicDerivation.CONFLICT_DETECTED,
            )
            for claim in csp.audit_claims
        ]
        return csp.model_copy(update={"audit_claims": claims})

    async def classify(self, p: HitlProposal) -> RiskClassification:
        try:
            answers = await risk_answers(p)
        except Exception:  # noqa: BLE001 - any failure is the safe default (Req 13.4)
            answers = None
        return classify_risk(p, answers, self._scopes)

    async def enrich(self, csp: CSP) -> tuple[CSP, RiskClassification | None]:
        if self._priors is not None:
            csp = await self._priors(csp)
        csp = await self._allen(csp)
        csp = await self._derive(csp)
        summary = csp.epistemic_summary.model_copy(update={"dominant_derivation": dominant(csp)})
        csp = csp.model_copy(update={"epistemic_summary": summary})

        classification: RiskClassification | None = None
        if csp.hitl_proposal is not None:
            classification = await self.classify(csp.hitl_proposal)
            proposal = csp.hitl_proposal.model_copy(
                update={
                    "risk_tier": RiskTier(classification.risk_tier),
                    "reversible": classification.reversible,
                }
            )
            csp = csp.model_copy(update={"hitl_proposal": proposal})

        cue = verified_cue(csp)
        summary = csp.epistemic_summary.model_copy(update={"earcon_cue": cue})
        csp = csp.model_copy(update={"epistemic_summary": summary})
        if self._persist is not None:
            csp = await self._persist(csp)
        return csp, classification
