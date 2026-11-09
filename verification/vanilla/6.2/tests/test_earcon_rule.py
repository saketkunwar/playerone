"""verified_cue: the earcon rule (Req 1.16, 1.17, 12.9)."""

from __future__ import annotations

from typing import Any

import pytest
from helpers import make_doc, make_full_doc

from capme.csp.earcon_rule import verified_cue
from capme.csp.models import CSP, Earcon, EpistemicDerivation, RiskTier, SystemErrorKind
from capme.csp.validator import make_system_error

DERIVATION_TO_CUE = {
    "DIRECT_EXTRACTION": Earcon.CHIME_VERIFIED,
    "MULTI_HOP_INFERENCE": Earcon.TONE_INFERRED,
    "SPECULATIVE_EXTRAPOLATION": Earcon.TONE_SPECULATIVE,
    "CONFLICT_DETECTED": Earcon.ALERT_CONFLICT,
}


def build(
    derivation: str = "DIRECT_EXTRACTION",
    *,
    conflict: bool = False,
    risk: str | None = None,
    proposal: bool = False,
    draft_cue: str = "CHIME_VERIFIED",
) -> CSP:
    doc: dict[str, Any] = make_full_doc() if proposal or risk else make_doc()
    doc["epistemic_summary"] = {
        "earcon_cue": draft_cue,
        "dominant_derivation": derivation,
        "has_unresolved_conflict": conflict,
    }
    if risk is not None:
        doc["hitl_proposal"]["risk_tier"] = risk
    return CSP.model_validate(doc)


@pytest.mark.parametrize("derivation,cue", DERIVATION_TO_CUE.items())
def test_cue_follows_derivation_without_proposal_or_conflict(derivation: str, cue: Earcon) -> None:
    assert verified_cue(build(derivation)) is cue


def test_every_derivation_is_covered() -> None:
    assert {EpistemicDerivation(d) for d in DERIVATION_TO_CUE} == set(EpistemicDerivation)


@pytest.mark.parametrize("derivation", DERIVATION_TO_CUE)
def test_unresolved_conflict_always_gives_alert_conflict(derivation: str) -> None:
    assert verified_cue(build(derivation, conflict=True)) is Earcon.ALERT_CONFLICT


@pytest.mark.parametrize("tier", ["LOW", "MEDIUM", "HIGH_CRITICAL"])
@pytest.mark.parametrize("derivation", ["DIRECT_EXTRACTION", "MULTI_HOP_INFERENCE", "SPECULATIVE_EXTRAPOLATION"])
def test_actionable_risk_gives_prompt_hitl(tier: str, derivation: str) -> None:
    assert verified_cue(build(derivation, risk=tier)) is Earcon.PROMPT_HITL


@pytest.mark.parametrize("tier", ["LOW", "MEDIUM", "HIGH_CRITICAL"])
def test_conflict_detected_derivation_beats_prompt_hitl(tier: str) -> None:
    assert verified_cue(build("CONFLICT_DETECTED", risk=tier)) is Earcon.ALERT_CONFLICT


@pytest.mark.parametrize("tier", ["LOW", "MEDIUM", "HIGH_CRITICAL"])
def test_unresolved_conflict_beats_prompt_hitl(tier: str) -> None:
    assert verified_cue(build("DIRECT_EXTRACTION", conflict=True, risk=tier)) is Earcon.ALERT_CONFLICT


def test_risk_tier_none_does_not_prompt() -> None:
    assert verified_cue(build("MULTI_HOP_INFERENCE", risk="NONE")) is Earcon.TONE_INFERRED


def test_proposal_without_assigned_risk_does_not_prompt() -> None:
    csp = build("DIRECT_EXTRACTION", proposal=True)
    assert csp.hitl_proposal is not None and csp.hitl_proposal.risk_tier is None
    assert verified_cue(csp) is Earcon.CHIME_VERIFIED


def test_risk_tier_is_read_from_the_proposal_object() -> None:
    csp = build("DIRECT_EXTRACTION", proposal=True)
    assert verified_cue(csp) is Earcon.CHIME_VERIFIED
    assert csp.hitl_proposal is not None
    csp.hitl_proposal.risk_tier = RiskTier.MEDIUM  # assigned later by Jev_Core
    assert verified_cue(csp) is Earcon.PROMPT_HITL


@pytest.mark.parametrize("draft", ["CHIME_VERIFIED", "TONE_INFERRED", "TONE_SPECULATIVE", "ALERT_CONFLICT", "PROMPT_HITL"])
def test_the_llm_supplied_cue_is_ignored(draft: str) -> None:
    assert verified_cue(build("MULTI_HOP_INFERENCE", draft_cue=draft)) is Earcon.TONE_INFERRED


@pytest.mark.parametrize("kind", list(SystemErrorKind))
def test_system_error_has_no_cue(kind: SystemErrorKind) -> None:
    assert verified_cue(make_system_error(kind, "x")) is None


def test_system_error_with_populated_summary_still_has_no_cue() -> None:
    doc = make_doc(system_error={"kind": "PARSE_FAILURE", "reason": "r"})
    assert verified_cue(CSP.model_validate(doc)) is None


def test_return_type_is_an_earcon_member() -> None:
    assert isinstance(verified_cue(build()), Earcon)
