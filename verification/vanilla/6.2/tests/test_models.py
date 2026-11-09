"""Model-level behaviour: enums, ranges, strictness, optional fields (Req 1.1, 1.4, 1.6-1.9, 1.15, 1.20)."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from helpers import make_doc, make_full_doc
from pydantic import ValidationError

from capme.csp.models import (
    CSP,
    AffectEstimate,
    Earcon,
    EdgeKind,
    EpistemicDerivation,
    EpistemicSummary,
    GrammarTrigger,
    HitlProposal,
    NodeStatus,
    RiskTier,
    SystemError,
    SystemErrorKind,
    TopologyKind,
    optional_fields,
)


# ------------------------------------------------------------------- enums


@pytest.mark.parametrize(
    "enum_cls,names",
    [
        (EpistemicDerivation, ["DIRECT_EXTRACTION", "MULTI_HOP_INFERENCE", "CONFLICT_DETECTED", "SPECULATIVE_EXTRAPOLATION"]),
        (Earcon, ["CHIME_VERIFIED", "TONE_INFERRED", "TONE_SPECULATIVE", "ALERT_CONFLICT", "PROMPT_HITL"]),
        (NodeStatus, ["NOMINAL", "WARNING", "CRITICAL", "CONFLICT"]),
        (
            TopologyKind,
            ["CAUSAL_CHAIN", "SYSTEM_ARCHITECTURE", "STATE_DIFF", "DEPENDENCY_GRAPH", "TEMPORAL_TIMELINE"],
        ),
        (EdgeKind, ["DEFAULT", "PRECEDES"]),
        (SystemErrorKind, ["PARSE_FAILURE", "SCHEMA_FAILURE", "VERSION_MISMATCH"]),
    ],
)
def test_string_enum_values_equal_their_names(enum_cls: Any, names: list[str]) -> None:
    assert [m.name for m in enum_cls] == names
    assert [m.value for m in enum_cls] == names


def test_risk_tier_is_ordered() -> None:
    assert RiskTier.NONE < RiskTier.LOW < RiskTier.MEDIUM < RiskTier.HIGH_CRITICAL
    assert [int(t) for t in RiskTier] == [0, 1, 2, 3]


# ------------------------------------------------------------ AffectEstimate


def _affect(**overrides: Any) -> AffectEstimate:
    values: dict[str, Any] = dict(
        arousal_phys=0.5, frustration_ui=0.1, urgency_task=0.2, fatigue_cog=0.3, confidence=0.9, updated_at=1_700_000_000_000
    )
    values.update(overrides)
    return AffectEstimate(**values)


def test_affect_estimate_accepts_boundary_values() -> None:
    assert _affect(arousal_phys=0, frustration_ui=1, urgency_task=0.0, fatigue_cog=1.0, confidence=0).arousal_phys == 0


@pytest.mark.parametrize("field", ["arousal_phys", "frustration_ui", "urgency_task", "fatigue_cog", "confidence"])
@pytest.mark.parametrize("value", [-0.001, 1.001, 5, -1])
def test_affect_estimate_rejects_values_outside_unit_interval(field: str, value: float) -> None:
    with pytest.raises(ValidationError):
        _affect(**{field: value})


def test_affect_estimate_updated_at_must_be_an_integer() -> None:
    with pytest.raises(ValidationError):
        _affect(updated_at=1.5)
    with pytest.raises(ValidationError):
        _affect(updated_at="1700000000000")


def test_affect_estimate_forbids_extra_fields() -> None:
    with pytest.raises(ValidationError):
        _affect(mood="happy")


def test_affect_estimate_requires_every_field() -> None:
    with pytest.raises(ValidationError):
        AffectEstimate(arousal_phys=0.5)  # type: ignore[call-arg]


# ------------------------------------------------------------ EpistemicSummary


def test_epistemic_summary_alone_allows_null_cue_and_derivation() -> None:
    summary = EpistemicSummary(earcon_cue=None, dominant_derivation=None, has_unresolved_conflict=False)
    assert summary.earcon_cue is None


def test_epistemic_summary_parses_names_to_enums() -> None:
    summary = EpistemicSummary.model_validate(
        {"earcon_cue": "ALERT_CONFLICT", "dominant_derivation": "CONFLICT_DETECTED", "has_unresolved_conflict": True}
    )
    assert summary.earcon_cue is Earcon.ALERT_CONFLICT
    assert summary.dominant_derivation is EpistemicDerivation.CONFLICT_DETECTED


# ----------------------------------------------------------------- CSP


def test_csp_parses_a_minimal_document() -> None:
    csp = CSP.model_validate(make_doc())
    assert csp.csp_version == "1.0.0"
    assert csp.provenance_ledger[0].text is None  # splicing is the validator's job


def test_csp_parses_a_full_document() -> None:
    csp = CSP.model_validate(make_full_doc())
    assert csp.visual_topology is not None
    assert csp.visual_topology.edges[1].kind is EdgeKind.PRECEDES
    assert csp.comparative_matrix is not None
    assert csp.comparative_matrix.entities[1].is_anomalous is True
    assert csp.comparative_matrix.entities[0].is_anomalous is False


def test_csp_optional_sections_default_to_none() -> None:
    csp = CSP.model_validate(make_doc())
    assert csp.visual_topology is None and csp.comparative_matrix is None
    assert csp.hitl_proposal is None and csp.glossary is None and csp.system_error is None


def test_csp_is_frozen() -> None:
    csp = CSP.model_validate(make_doc())
    with pytest.raises(ValidationError):
        csp.csp_version = "1.1.0"  # type: ignore[misc]


def test_csp_forbids_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        CSP.model_validate(make_doc(unexpected=True))


@pytest.mark.parametrize("field", ["csp_version", "message_id", "epistemic_summary", "spoken_projection", "provenance_ledger", "audit_claims"])
def test_csp_requires_each_mandatory_field(field: str) -> None:
    doc = make_doc()
    del doc[field]
    with pytest.raises(ValidationError):
        CSP.model_validate(doc)


def test_csp_message_id_must_be_uuid4() -> None:
    with pytest.raises(ValidationError):
        CSP.model_validate(make_doc(message_id="6ba7b810-9dad-11d1-80b4-00c04fd430c8"))
    csp = CSP.model_validate(make_doc(message_id=str(uuid4())))
    assert csp.message_id.version == 4


@pytest.mark.parametrize("field", ["earcon_cue", "dominant_derivation"])
def test_normal_csp_rejects_null_summary_member(field: str) -> None:
    doc = make_doc()
    doc["epistemic_summary"][field] = None
    with pytest.raises(ValidationError, match="earcon_cue and dominant_derivation"):
        CSP.model_validate(doc)


def test_csp_with_system_error_may_have_null_summary() -> None:
    doc = make_doc(system_error={"kind": "PARSE_FAILURE", "reason": "bad"})
    doc["epistemic_summary"]["earcon_cue"] = None
    doc["epistemic_summary"]["dominant_derivation"] = None
    csp = CSP.model_validate(doc)
    assert csp.system_error is not None and csp.system_error.kind is SystemErrorKind.PARSE_FAILURE


def test_csp_with_system_error_may_also_have_full_summary() -> None:
    csp = CSP.model_validate(make_doc(system_error={"kind": "SCHEMA_FAILURE", "reason": "bad"}))
    assert csp.epistemic_summary.earcon_cue is Earcon.CHIME_VERIFIED


def test_optional_fields_lists_the_five_optional_top_level_fields() -> None:
    assert set(optional_fields()) == {"visual_topology", "comparative_matrix", "hitl_proposal", "glossary", "system_error"}


def test_optional_fields_excludes_required_ones() -> None:
    assert not set(optional_fields()) & {"csp_version", "message_id", "epistemic_summary", "spoken_projection", "provenance_ledger", "audit_claims"}


def test_field_declaration_order_is_the_streaming_order() -> None:
    names = list(CSP.model_fields)
    assert names[:2] == ["epistemic_summary", "spoken_projection"]
    assert list(EpistemicSummary.model_fields)[0] == "earcon_cue"
    assert names == [
        "epistemic_summary",
        "spoken_projection",
        "csp_version",
        "message_id",
        "provenance_ledger",
        "audit_claims",
        "visual_topology",
        "comparative_matrix",
        "hitl_proposal",
        "glossary",
        "system_error",
    ]


# ------------------------------------------------------------ SystemError


@pytest.mark.parametrize("kind", list(SystemErrorKind))
def test_system_error_accepts_every_kind(kind: SystemErrorKind) -> None:
    assert SystemError(kind=kind, reason="r").kind is kind


def test_system_error_reason_is_limited_to_500_characters() -> None:
    assert len(SystemError(kind=SystemErrorKind.PARSE_FAILURE, reason="r" * 500).reason) == 500
    with pytest.raises(ValidationError):
        SystemError(kind=SystemErrorKind.PARSE_FAILURE, reason="r" * 501)


def test_system_error_rejects_unknown_kind() -> None:
    with pytest.raises(ValidationError):
        SystemError.model_validate({"kind": "OOPS", "reason": "x"})


def test_system_error_allows_empty_reason() -> None:
    assert SystemError(kind=SystemErrorKind.PARSE_FAILURE, reason="").reason == ""


# --------------------------------------------------------- GrammarTrigger / ids


def test_grammar_trigger_phrase_boundaries() -> None:
    assert GrammarTrigger(phrase="a", mapped_action_id="x").phrase == "a"
    assert len(GrammarTrigger(phrase="a" * 80, mapped_action_id="x").phrase) == 80
    for bad in ("", "a" * 81):
        with pytest.raises(ValidationError):
            GrammarTrigger(phrase=bad, mapped_action_id="x")


@pytest.mark.parametrize("good", ["a", "A_b-c.d:e", "0", "x" * 64])
def test_id_pattern_accepts(good: str) -> None:
    assert GrammarTrigger(phrase="p", mapped_action_id=good).mapped_action_id == good


@pytest.mark.parametrize("bad", ["", " ", "a b", "a/b", "x" * 65, "a\n", "\u00e9", "a@b", "a#b"])
def test_id_pattern_rejects(bad: str) -> None:
    with pytest.raises(ValidationError):
        GrammarTrigger(phrase="p", mapped_action_id=bad)


# ------------------------------------------------------------ HitlProposal


def _proposal(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = dict(
        target_resource="svc/x", target_scope="prod/x", state_before={}, state_after={"a": 1}, human_rationale="because"
    )
    base.update(overrides)
    return base


def test_proposal_optional_computed_fields_default_to_none() -> None:
    p = HitlProposal(**_proposal())
    assert p.proposal_id is None and p.risk_tier is None and p.reversible is None


@pytest.mark.parametrize("name,tier", [("NONE", RiskTier.NONE), ("LOW", RiskTier.LOW), ("MEDIUM", RiskTier.MEDIUM), ("HIGH_CRITICAL", RiskTier.HIGH_CRITICAL)])
def test_proposal_risk_tier_parses_by_name(name: str, tier: RiskTier) -> None:
    assert HitlProposal(**_proposal(risk_tier=name)).risk_tier is tier


def test_proposal_risk_tier_serialises_by_name() -> None:
    dumped = HitlProposal(**_proposal(risk_tier=RiskTier.MEDIUM)).model_dump(mode="json")
    assert dumped["risk_tier"] == "MEDIUM"


def test_proposal_risk_tier_rejects_unknown_name() -> None:
    with pytest.raises(ValidationError):
        HitlProposal(**_proposal(risk_tier="SEVERE"))


def test_proposal_reversible_is_a_unit_value() -> None:
    assert HitlProposal(**_proposal(reversible=0)).reversible == 0
    assert HitlProposal(**_proposal(reversible=1)).reversible == 1
    for bad in (-0.1, 1.1):
        with pytest.raises(ValidationError):
            HitlProposal(**_proposal(reversible=bad))


def test_proposal_id_must_be_uuid4() -> None:
    assert HitlProposal(**_proposal(proposal_id=str(uuid4()))).proposal_id is not None
    with pytest.raises(ValidationError):
        HitlProposal(**_proposal(proposal_id="6ba7b810-9dad-11d1-80b4-00c04fd430c8"))


@pytest.mark.parametrize("scope", ["a", "a/b", "a.b", "..a", "a..", "a/..b/c"])
def test_scope_accepts(scope: str) -> None:
    assert HitlProposal(**_proposal(target_scope=scope)).target_scope == scope


@pytest.mark.parametrize("scope", ["", "..", "../a", "a/..", "a/../b", "/a", "a//b", "a/", "/"])
def test_scope_rejects(scope: str) -> None:
    with pytest.raises(ValidationError):
        HitlProposal(**_proposal(target_scope=scope))


def test_proposal_forbids_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        HitlProposal(**_proposal(sudo=True))
