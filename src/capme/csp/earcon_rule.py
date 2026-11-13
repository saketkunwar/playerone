"""Verified earcon rule (design component 2, "Earcon rule"; Req 1.16, 1.17, 12.9)."""

from __future__ import annotations

from capme.csp.models import CSP, Earcon, EpistemicDerivation, RiskTier

_CUE_FOR_DERIVATION: dict[EpistemicDerivation, Earcon] = {
    EpistemicDerivation.DIRECT_EXTRACTION: Earcon.CHIME_VERIFIED,
    EpistemicDerivation.MULTI_HOP_INFERENCE: Earcon.TONE_INFERRED,
    EpistemicDerivation.SPECULATIVE_EXTRAPOLATION: Earcon.TONE_SPECULATIVE,
    EpistemicDerivation.CONFLICT_DETECTED: Earcon.ALERT_CONFLICT,
}
_ACTIONABLE_TIERS = frozenset({RiskTier.LOW, RiskTier.MEDIUM, RiskTier.HIGH_CRITICAL})


def agent_turn_dedupe_key(agent_session_id: str, turn_index: int) -> str:
    """Deduplication key for agent cues, used in place of ``message_id`` (Req 15.6, design A15)."""
    return f"{agent_session_id}:{turn_index}"


def verified_cue(csp: CSP) -> Earcon | None:
    """The cue the Earcon_Engine plays once derivations and risk are known; none for SYSTEM_ERROR."""
    summary = csp.epistemic_summary
    derivation = summary.dominant_derivation
    if csp.system_error is not None or derivation is None:
        return None
    if summary.has_unresolved_conflict:
        return Earcon.ALERT_CONFLICT
    proposal = csp.hitl_proposal
    if (
        proposal is not None
        and proposal.risk_tier in _ACTIONABLE_TIERS
        and derivation is not EpistemicDerivation.CONFLICT_DETECTED
    ):
        return Earcon.PROMPT_HITL
    return _CUE_FOR_DERIVATION[derivation]
