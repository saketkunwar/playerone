"""Event payload models: every wire event kind and its required fields (Req 3.2, 3.3, 17.1)."""
from __future__ import annotations

import copy
from typing import Any

import pytest
from pydantic import ValidationError

from capme.bridge import events
from capme.bridge.events import (
    EVENT_MODELS,
    INBOUND_TYPES,
    Ack,
    ActivityState,
    CognitiveMode,
    Control,
    CspReady,
    DeviceClass,
    EarconCue,
    ElementRef,
    FeedbackEvent,
    HitlAnswer,
    HitlRequest,
    LedgerUpdate,
    ModeState,
    Notice,
    PkmChangeEvent,
    PkmSnapshot,
    RenderCell,
    Surface,
    TextInput,
)
from capme.csp.models import RiskTier

from helpers import (
    ALL_TYPES,
    INBOUND_NON_ACK,
    OUTBOUND_TYPES,
    payload_for,
    uid,
    valid_affect,
    valid_feedback,
)

# --- catalogue ------------------------------------------------------------------------


def test_catalogue_has_thirteen_event_types() -> None:
    assert len(EVENT_MODELS) == 13


@pytest.mark.parametrize("event_type", ALL_TYPES)
def test_every_event_type_is_in_catalogue(event_type: str) -> None:
    assert event_type in EVENT_MODELS


def test_catalogue_maps_to_expected_models() -> None:
    assert EVENT_MODELS == {
        "csp.ready": CspReady,
        "earcon.cue": EarconCue,
        "hitl.request": HitlRequest,
        "ledger.update": LedgerUpdate,
        "pkm.change": PkmChangeEvent,
        "notice": Notice,
        "text.input": TextInput,
        "hitl.answer": HitlAnswer,
        "mode.state": ModeState,
        "feedback.event": FeedbackEvent,
        "pkm.snapshot": PkmSnapshot,
        "control": Control,
        "ack": Ack,
    }


def test_inbound_types_are_the_client_to_backend_events() -> None:
    assert INBOUND_TYPES == frozenset(INBOUND_NON_ACK + ["ack"])


@pytest.mark.parametrize("event_type", OUTBOUND_TYPES)
def test_backend_to_client_events_are_not_inbound(event_type: str) -> None:
    assert event_type not in INBOUND_TYPES


@pytest.mark.parametrize("event_type", INBOUND_NON_ACK + ["ack"])
def test_client_to_backend_events_are_inbound(event_type: str) -> None:
    assert event_type in INBOUND_TYPES


# --- every kind accepts a valid payload and rejects unknown fields ------------------------


@pytest.mark.parametrize("event_type", ALL_TYPES)
def test_valid_payload_validates(event_type: str) -> None:
    model = EVENT_MODELS[event_type]
    assert isinstance(model.model_validate(payload_for(event_type)), model)


@pytest.mark.parametrize("event_type", ALL_TYPES)
def test_extra_field_is_rejected(event_type: str) -> None:
    data = payload_for(event_type)
    data["surprise"] = 1
    with pytest.raises(ValidationError):
        EVENT_MODELS[event_type].model_validate(data)


@pytest.mark.parametrize("event_type", ALL_TYPES)
def test_empty_payload_is_rejected(event_type: str) -> None:
    with pytest.raises(ValidationError):
        EVENT_MODELS[event_type].model_validate({})


# Required fields per kind (Req 3.2, 3.3). ``affect`` of mode.state and ``element_ref`` /
# ``knob`` of feedback.event are required-but-nullable, so they are in the list too.
REQUIRED_FIELDS: dict[str, list[str]] = {
    "csp.ready": ["message_id", "csp", "render_cell"],
    "earcon.cue": ["message_id", "cue"],
    "hitl.request": [
        "proposal_id",
        "message_id",
        "risk_tier",
        "reversible",
        "summary",
        "allowed_surfaces",
    ],
    "ledger.update": ["entry"],
    "pkm.change": ["change"],
    "notice": ["code", "text"],
    "text.input": ["text"],
    "hitl.answer": ["proposal_id", "decision", "surface", "confirmation_step"],
    "mode.state": ["cognitive_mode", "device_class", "manual_override", "affect"],
    "feedback.event": [
        "message_id",
        "element_ref",
        "target",
        "kind",
        "scope",
        "strength",
        "knob",
    ],
    "pkm.snapshot": ["pkm", "always_rules"],
    "control": ["action"],
    "ack": ["id"],
}

_MISSING_CASES = [(t, f) for t, fields in REQUIRED_FIELDS.items() for f in fields]


@pytest.mark.parametrize(("event_type", "field"), _MISSING_CASES)
def test_missing_required_field_is_rejected(event_type: str, field: str) -> None:
    data = payload_for(event_type)
    del data[field]
    with pytest.raises(ValidationError):
        EVENT_MODELS[event_type].model_validate(data)


def test_required_field_table_covers_every_event_type() -> None:
    assert set(REQUIRED_FIELDS) == set(ALL_TYPES)


@pytest.mark.parametrize("event_type", ALL_TYPES)
def test_dump_json_round_trips_through_model(event_type: str) -> None:
    model = EVENT_MODELS[event_type]
    first = model.model_validate(payload_for(event_type))
    again = model.model_validate(first.model_dump(mode="json"))
    assert again == first


# --- uuid fields must be version 4 ------------------------------------------------------

UUID_FIELDS = [
    ("csp.ready", "message_id"),
    ("earcon.cue", "message_id"),
    ("hitl.request", "proposal_id"),
    ("hitl.request", "message_id"),
    ("hitl.answer", "proposal_id"),
    ("feedback.event", "message_id"),
    ("ack", "id"),
]
NOT_V4 = [
    "not-a-uuid",
    "",
    "12345",
    "6ba7b810-9dad-11d1-80b4-00c04fd430c8",  # version 1
    "6fa459ea-ee8a-3ca4-894e-db77e160355e",  # version 3
    "886313e1-3b8a-5372-9b90-0c9aee199e5d",  # version 5
]


@pytest.mark.parametrize("bad", NOT_V4)
@pytest.mark.parametrize(("event_type", "field"), UUID_FIELDS)
def test_uuid_field_rejects_non_v4(event_type: str, field: str, bad: str) -> None:
    data = payload_for(event_type)
    data[field] = bad
    with pytest.raises(ValidationError):
        EVENT_MODELS[event_type].model_validate(data)


@pytest.mark.parametrize(("event_type", "field"), UUID_FIELDS)
def test_uuid_field_rejects_non_string(event_type: str, field: str) -> None:
    data = payload_for(event_type)
    data[field] = 42
    with pytest.raises(ValidationError):
        EVENT_MODELS[event_type].model_validate(data)


# --- csp.ready ---------------------------------------------------------------------------


@pytest.mark.parametrize("cell", [c.value for c in RenderCell])
def test_csp_ready_accepts_every_render_cell(cell: str) -> None:
    data = payload_for("csp.ready")
    data["render_cell"] = cell
    assert CspReady.model_validate(data).render_cell == RenderCell(cell)


def test_render_cell_has_six_values() -> None:
    assert {c.value for c in RenderCell} == {
        "KINETIC_MOBILE",
        "KINETIC_DESKTOP",
        "GLANCEABLE_MOBILE",
        "GLANCEABLE_DESKTOP",
        "DEEP_AUDIT_MOBILE",
        "DEEP_AUDIT_DESKTOP",
    }


@pytest.mark.parametrize("cell", ["", "kinetic_mobile", "KINETIC", "AUDIT_MOBILE", None, 3])
def test_csp_ready_rejects_unknown_render_cell(cell: Any) -> None:
    data = payload_for("csp.ready")
    data["render_cell"] = cell
    with pytest.raises(ValidationError):
        CspReady.model_validate(data)


def test_csp_ready_rejects_invalid_csp() -> None:
    data = payload_for("csp.ready")
    del data["csp"]["spoken_projection"]
    with pytest.raises(ValidationError):
        CspReady.model_validate(data)


def test_csp_ready_rejects_csp_that_is_not_an_object() -> None:
    data = payload_for("csp.ready")
    data["csp"] = "hello"
    with pytest.raises(ValidationError):
        CspReady.model_validate(data)


def test_csp_ready_keeps_message_id_of_csp() -> None:
    data = payload_for("csp.ready")
    parsed = CspReady.model_validate(data)
    assert str(parsed.csp.message_id) == data["csp"]["message_id"]
    assert str(parsed.message_id) == data["message_id"]


# --- earcon.cue ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "cue",
    ["CHIME_VERIFIED", "TONE_INFERRED", "TONE_SPECULATIVE", "ALERT_CONFLICT", "PROMPT_HITL"],
)
def test_earcon_cue_accepts_each_cue(cue: str) -> None:
    data = payload_for("earcon.cue")
    data["cue"] = cue
    assert EarconCue.model_validate(data).cue.value == cue


@pytest.mark.parametrize("cue", ["", "chime_verified", "BEEP", None, 1])
def test_earcon_cue_rejects_unknown_cue(cue: Any) -> None:
    data = payload_for("earcon.cue")
    data["cue"] = cue
    with pytest.raises(ValidationError):
        EarconCue.model_validate(data)


# --- hitl.request ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "tier"),
    [("NONE", RiskTier.NONE), ("LOW", RiskTier.LOW), ("MEDIUM", RiskTier.MEDIUM),
     ("HIGH_CRITICAL", RiskTier.HIGH_CRITICAL)],
)
def test_hitl_request_accepts_risk_tier_names(name: str, tier: RiskTier) -> None:
    data = payload_for("hitl.request")
    data["risk_tier"] = name
    assert HitlRequest.model_validate(data).risk_tier is tier


@pytest.mark.parametrize("name", ["", "low", "CRITICAL", "HIGH", None])
def test_hitl_request_rejects_unknown_risk_tier(name: Any) -> None:
    data = payload_for("hitl.request")
    data["risk_tier"] = name
    with pytest.raises(ValidationError):
        HitlRequest.model_validate(data)


def test_hitl_request_serializes_risk_tier_by_name() -> None:
    parsed = HitlRequest.model_validate(payload_for("hitl.request"))
    assert parsed.model_dump(mode="json")["risk_tier"] == "HIGH_CRITICAL"


@pytest.mark.parametrize("value", [0, 0.0, 0.5, 1, 1.0])
def test_hitl_request_reversible_in_unit_range(value: float) -> None:
    data = payload_for("hitl.request")
    data["reversible"] = value
    assert HitlRequest.model_validate(data).reversible == value


@pytest.mark.parametrize("value", [-0.01, 1.01, 2, -1, "high", None, float("nan")])
def test_hitl_request_reversible_out_of_range(value: Any) -> None:
    data = payload_for("hitl.request")
    data["reversible"] = value
    with pytest.raises(ValidationError):
        HitlRequest.model_validate(data)


@pytest.mark.parametrize("surface", ["VOICE", "TAP", "DESKTOP_DIFF"])
def test_hitl_request_allowed_surfaces_accept_each_surface(surface: str) -> None:
    data = payload_for("hitl.request")
    data["allowed_surfaces"] = [surface]
    assert HitlRequest.model_validate(data).allowed_surfaces == [Surface(surface)]


def test_hitl_request_allowed_surfaces_may_be_empty() -> None:
    data = payload_for("hitl.request")
    data["allowed_surfaces"] = []
    assert HitlRequest.model_validate(data).allowed_surfaces == []


def test_hitl_request_allowed_surfaces_keep_order() -> None:
    data = payload_for("hitl.request")
    data["allowed_surfaces"] = ["DESKTOP_DIFF", "VOICE", "TAP"]
    parsed = HitlRequest.model_validate(data)
    assert [s.value for s in parsed.allowed_surfaces] == ["DESKTOP_DIFF", "VOICE", "TAP"]


@pytest.mark.parametrize("surfaces", [["SWIPE"], ["tap"], "TAP", [None], [1]])
def test_hitl_request_rejects_bad_surfaces(surfaces: Any) -> None:
    data = payload_for("hitl.request")
    data["allowed_surfaces"] = surfaces
    with pytest.raises(ValidationError):
        HitlRequest.model_validate(data)


def test_hitl_request_summary_must_be_string() -> None:
    data = payload_for("hitl.request")
    data["summary"] = 5
    with pytest.raises(ValidationError):
        HitlRequest.model_validate(data)


# --- ledger.update and pkm.change -----------------------------------------------------------------


@pytest.mark.parametrize("entry", [{}, {"a": 1}, {"nested": {"x": [1, 2, 3]}}])
def test_ledger_update_accepts_any_object(entry: dict[str, Any]) -> None:
    assert LedgerUpdate.model_validate({"entry": entry}).entry == entry


@pytest.mark.parametrize("entry", [None, "x", 3, [1], True])
def test_ledger_update_rejects_non_object(entry: Any) -> None:
    with pytest.raises(ValidationError):
        LedgerUpdate.model_validate({"entry": entry})


@pytest.mark.parametrize("change", [{}, {"a": 1}, {"nested": {"x": [1, 2, 3]}}])
def test_pkm_change_accepts_any_object(change: dict[str, Any]) -> None:
    assert PkmChangeEvent.model_validate({"change": change}).change == change


@pytest.mark.parametrize("change", [None, "x", 3, [1], False])
def test_pkm_change_rejects_non_object(change: Any) -> None:
    with pytest.raises(ValidationError):
        PkmChangeEvent.model_validate({"change": change})


# --- notice --------------------------------------------------------------------------------------

NOTICE_CODES = [
    "LLM_UNAVAILABLE",
    "PLAIN_RESPONSE",
    "PROTOCOL_VERSION_MISMATCH",
    "INVALID_PAYLOAD",
    "INVALID_ENVELOPE",
    "AUDIO_UNAVAILABLE",
    "LEDGER_WRITE_FAILED",
    "HITL_APPROVAL_REJECTED",
    "HITL_ALREADY_DECIDED",
    "FEEDBACK_CONFIRMED",
    "CALIBRATION_QUESTION",
    "CLASSIFIER_NOT_READY",
    "SET_MODE",
    "SPEECH_STARTED",
    "SPEECH_ENDED",
    "USER_TURN_STARTED",
    "CLARIFICATION",
]


@pytest.mark.parametrize("code", NOTICE_CODES)
def test_notice_accepts_every_documented_code(code: str) -> None:
    assert Notice.model_validate({"code": code, "text": ""}).code == code


@pytest.mark.parametrize("code", ["A", "A1", "ABC_DEF", "A_1", "X9_Y8_Z7"])
def test_notice_accepts_upper_snake_codes(code: str) -> None:
    assert Notice(code=code, text="t").code == code


@pytest.mark.parametrize(
    "code",
    ["", "lower", "Mixed_Case", "_LEADING", "TRAILING_", "DOUBLE__UNDERSCORE", "WITH SPACE",
     "WITH-DASH", "1LEADING_DIGIT", "ÜBER"],
)
def test_notice_rejects_non_upper_snake_codes(code: str) -> None:
    with pytest.raises(ValidationError):
        Notice(code=code, text="t")


def test_notice_text_may_be_empty() -> None:
    assert Notice(code="CLARIFICATION", text="").text == ""


def test_notice_text_must_be_string() -> None:
    with pytest.raises(ValidationError):
        Notice.model_validate({"code": "SET_MODE", "text": 5})


# --- text.input ------------------------------------------------------------------------------------


@pytest.mark.parametrize("text", ["a", "hello world", "x" * 8000, "ünïcödé ✓", "line1\nline2", "   "])
def test_text_input_accepts(text: str) -> None:
    assert TextInput(text=text).text == text


@pytest.mark.parametrize("text", ["", "x" * 8001, "y" * 20000])
def test_text_input_rejects_bad_length(text: str) -> None:
    with pytest.raises(ValidationError):
        TextInput(text=text)


@pytest.mark.parametrize("text", [None, 5, ["a"], {"a": 1}, True])
def test_text_input_rejects_non_string(text: Any) -> None:
    with pytest.raises(ValidationError):
        TextInput.model_validate({"text": text})


# --- hitl.answer ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("decision", ["APPROVE", "DECLINE"])
@pytest.mark.parametrize("surface", ["VOICE", "TAP", "DESKTOP_DIFF"])
@pytest.mark.parametrize("step", [1, 2])
def test_hitl_answer_accepts_all_combinations(decision: str, surface: str, step: int) -> None:
    parsed = HitlAnswer.model_validate(
        {"proposal_id": uid(), "decision": decision, "surface": surface, "confirmation_step": step}
    )
    assert parsed.decision == decision
    assert parsed.surface is Surface(surface)
    assert parsed.confirmation_step == step


@pytest.mark.parametrize("decision", ["", "approve", "YES", "MAYBE", None, True, 1])
def test_hitl_answer_rejects_bad_decision(decision: Any) -> None:
    data = payload_for("hitl.answer")
    data["decision"] = decision
    with pytest.raises(ValidationError):
        HitlAnswer.model_validate(data)


@pytest.mark.parametrize("surface", ["", "tap", "SWIPE", None, 0])
def test_hitl_answer_rejects_bad_surface(surface: Any) -> None:
    data = payload_for("hitl.answer")
    data["surface"] = surface
    with pytest.raises(ValidationError):
        HitlAnswer.model_validate(data)


@pytest.mark.parametrize("step", [0, 3, -1, 100, 1.5, "1", None, True, False])
def test_hitl_answer_rejects_bad_confirmation_step(step: Any) -> None:
    data = payload_for("hitl.answer")
    data["confirmation_step"] = step
    with pytest.raises(ValidationError):
        HitlAnswer.model_validate(data)


# --- mode.state ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("mode", [m.value for m in CognitiveMode])
def test_mode_state_accepts_each_cognitive_mode(mode: str) -> None:
    data = payload_for("mode.state")
    data["cognitive_mode"] = mode
    assert ModeState.model_validate(data).cognitive_mode is CognitiveMode(mode)


@pytest.mark.parametrize("device", [d.value for d in DeviceClass])
def test_mode_state_accepts_each_device_class(device: str) -> None:
    data = payload_for("mode.state")
    data["device_class"] = device
    assert ModeState.model_validate(data).device_class is DeviceClass(device)


def test_cognitive_modes_are_the_three_documented_ones() -> None:
    assert {m.value for m in CognitiveMode} == {
        "MODE_1_KINETIC",
        "MODE_2_GLANCEABLE",
        "MODE_3_DEEP_AUDIT",
    }


def test_device_classes_are_the_two_documented_ones() -> None:
    assert {d.value for d in DeviceClass} == {"MOBILE_PORTRAIT_TOUCH", "DESKTOP_LANDSCAPE"}


@pytest.mark.parametrize("mode", ["", "MODE_4", "kinetic", "MODE_1", None, 1])
def test_mode_state_rejects_bad_cognitive_mode(mode: Any) -> None:
    data = payload_for("mode.state")
    data["cognitive_mode"] = mode
    with pytest.raises(ValidationError):
        ModeState.model_validate(data)


@pytest.mark.parametrize("device", ["", "TABLET", "desktop_landscape", None, 0])
def test_mode_state_rejects_bad_device_class(device: Any) -> None:
    data = payload_for("mode.state")
    data["device_class"] = device
    with pytest.raises(ValidationError):
        ModeState.model_validate(data)


@pytest.mark.parametrize("flag", [True, False])
def test_mode_state_manual_override_boolean(flag: bool) -> None:
    data = payload_for("mode.state")
    data["manual_override"] = flag
    assert ModeState.model_validate(data).manual_override is flag


@pytest.mark.parametrize("flag", [0, 1, "true", "false", None, "yes"])
def test_mode_state_manual_override_is_strict(flag: Any) -> None:
    data = payload_for("mode.state")
    data["manual_override"] = flag
    with pytest.raises(ValidationError):
        ModeState.model_validate(data)


def test_mode_state_affect_may_be_null() -> None:
    assert ModeState.model_validate(payload_for("mode.state")).affect is None


def test_mode_state_accepts_affect_estimate() -> None:
    data = payload_for("mode.state")
    data["affect"] = valid_affect()
    parsed = ModeState.model_validate(data)
    assert parsed.affect is not None
    assert parsed.affect.confidence == 0.5
    assert parsed.affect.updated_at == 1_700_000_000_000


@pytest.mark.parametrize(
    "field", ["arousal_phys", "frustration_ui", "urgency_task", "fatigue_cog", "confidence"]
)
@pytest.mark.parametrize("value", [-0.1, 1.1, "high", None])
def test_mode_state_affect_components_are_unit_range(field: str, value: Any) -> None:
    data = payload_for("mode.state")
    data["affect"] = valid_affect()
    data["affect"][field] = value
    with pytest.raises(ValidationError):
        ModeState.model_validate(data)


@pytest.mark.parametrize(
    "field",
    ["arousal_phys", "frustration_ui", "urgency_task", "fatigue_cog", "confidence", "updated_at"],
)
def test_mode_state_affect_requires_every_component(field: str) -> None:
    data = payload_for("mode.state")
    data["affect"] = valid_affect()
    del data["affect"][field]
    with pytest.raises(ValidationError):
        ModeState.model_validate(data)


def test_mode_state_affect_updated_at_must_be_int() -> None:
    data = payload_for("mode.state")
    data["affect"] = valid_affect()
    data["affect"]["updated_at"] = 1.5
    with pytest.raises(ValidationError):
        ModeState.model_validate(data)


def test_mode_state_activity_state_defaults_to_none() -> None:
    assert ModeState.model_validate(payload_for("mode.state")).activity_state is None


@pytest.mark.parametrize("state", [a.value for a in ActivityState])
def test_mode_state_accepts_each_activity_state(state: str) -> None:
    data = payload_for("mode.state")
    data["activity_state"] = state
    assert ModeState.model_validate(data).activity_state is ActivityState(state)


def test_mode_state_activity_state_may_be_null() -> None:
    data = payload_for("mode.state")
    data["activity_state"] = None
    assert ModeState.model_validate(data).activity_state is None


@pytest.mark.parametrize("state", ["", "FLYING", "running", 3])
def test_mode_state_rejects_bad_activity_state(state: Any) -> None:
    data = payload_for("mode.state")
    data["activity_state"] = state
    with pytest.raises(ValidationError):
        ModeState.model_validate(data)


def test_activity_states_are_the_six_documented_ones() -> None:
    assert {a.value for a in ActivityState} == {
        "STILL",
        "WALKING",
        "RUNNING",
        "ON_BICYCLE",
        "IN_VEHICLE",
        "UNKNOWN",
    }


# --- feedback.event ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("target", ["SELECTION", "KNOWLEDGE"])
def test_feedback_non_presentation_targets_without_knob(target: str) -> None:
    data = valid_feedback()
    data["target"] = target
    assert FeedbackEvent.model_validate(data).target == target


@pytest.mark.parametrize(
    "kind",
    ["TOO_LONG", "TOO_SHORT", "WRONG_TIME", "WRONG_MODE", "NOT_USEFUL", "MISSED_ITEM",
     "ALREADY_KNEW", "WRONG"],
)
def test_feedback_accepts_each_kind(kind: str) -> None:
    data = valid_feedback()
    data["kind"] = kind
    assert FeedbackEvent.model_validate(data).kind == kind


@pytest.mark.parametrize("kind", ["", "too_long", "BORING", None, 1])
def test_feedback_rejects_unknown_kind(kind: Any) -> None:
    data = valid_feedback()
    data["kind"] = kind
    with pytest.raises(ValidationError):
        FeedbackEvent.model_validate(data)


@pytest.mark.parametrize("scope", ["THIS_ONCE", "THIS_CONTEXT", "ALWAYS"])
def test_feedback_accepts_each_scope(scope: str) -> None:
    data = valid_feedback()
    data["scope"] = scope
    assert FeedbackEvent.model_validate(data).scope == scope


@pytest.mark.parametrize("scope", ["", "FOREVER", "always", None])
def test_feedback_rejects_unknown_scope(scope: Any) -> None:
    data = valid_feedback()
    data["scope"] = scope
    with pytest.raises(ValidationError):
        FeedbackEvent.model_validate(data)


@pytest.mark.parametrize("strength", ["MILD", "STRONG"])
def test_feedback_accepts_each_strength(strength: str) -> None:
    data = valid_feedback()
    data["strength"] = strength
    assert FeedbackEvent.model_validate(data).strength == strength


@pytest.mark.parametrize("strength", ["", "WEAK", "mild", None, 2])
def test_feedback_rejects_unknown_strength(strength: Any) -> None:
    data = valid_feedback()
    data["strength"] = strength
    with pytest.raises(ValidationError):
        FeedbackEvent.model_validate(data)


@pytest.mark.parametrize("target", ["", "UNKNOWN", "presentation", None])
def test_feedback_rejects_unknown_target(target: Any) -> None:
    data = valid_feedback()
    data["target"] = target
    with pytest.raises(ValidationError):
        FeedbackEvent.model_validate(data)


@pytest.mark.parametrize("knob", ["headline_words", "option_count", "detail_depth", "pacing"])
def test_feedback_presentation_requires_knob(knob: str) -> None:
    data = valid_feedback()
    data["target"] = "PRESENTATION"
    data["knob"] = knob
    assert FeedbackEvent.model_validate(data).knob == knob


def test_feedback_presentation_without_knob_is_rejected() -> None:
    data = valid_feedback()
    data["target"] = "PRESENTATION"
    data["knob"] = None
    with pytest.raises(ValidationError):
        FeedbackEvent.model_validate(data)


@pytest.mark.parametrize("target", ["SELECTION", "KNOWLEDGE"])
def test_feedback_knob_with_other_target_is_rejected(target: str) -> None:
    data = valid_feedback()
    data["target"] = target
    data["knob"] = "pacing"
    with pytest.raises(ValidationError):
        FeedbackEvent.model_validate(data)


def test_feedback_knob_with_correctness_is_rejected() -> None:
    data = valid_feedback()
    data["target"] = "CORRECTNESS"
    data["element_ref"] = {"element_kind": "CLAIM", "element_key": 0}
    data["knob"] = "pacing"
    with pytest.raises(ValidationError):
        FeedbackEvent.model_validate(data)


@pytest.mark.parametrize("knob", ["", "volume", "HEADLINE_WORDS", 3])
def test_feedback_rejects_unknown_knob(knob: Any) -> None:
    data = valid_feedback()
    data["target"] = "PRESENTATION"
    data["knob"] = knob
    with pytest.raises(ValidationError):
        FeedbackEvent.model_validate(data)


@pytest.mark.parametrize(
    "ref",
    [
        {"element_kind": "CLAIM", "element_key": 0},
        {"element_kind": "CLAIM", "element_key": 3},
        {"element_kind": "NODE", "element_key": "node_1"},
    ],
)
def test_feedback_correctness_accepts_claim_or_node_ref(ref: dict[str, Any]) -> None:
    data = valid_feedback()
    data["target"] = "CORRECTNESS"
    data["kind"] = "WRONG"
    data["element_ref"] = ref
    assert FeedbackEvent.model_validate(data).element_ref is not None


def test_feedback_correctness_without_element_ref_is_rejected() -> None:
    data = valid_feedback()
    data["target"] = "CORRECTNESS"
    data["element_ref"] = None
    with pytest.raises(ValidationError):
        FeedbackEvent.model_validate(data)


@pytest.mark.parametrize("key", [1, "attr_1"])
def test_feedback_correctness_rejects_matrix_attribute_ref(key: Any) -> None:
    data = valid_feedback()
    data["target"] = "CORRECTNESS"
    data["element_ref"] = {"element_kind": "MATRIX_ATTRIBUTE", "element_key": key}
    with pytest.raises(ValidationError):
        FeedbackEvent.model_validate(data)


def test_feedback_matrix_attribute_ref_allowed_for_selection() -> None:
    data = valid_feedback()
    data["element_ref"] = {"element_kind": "MATRIX_ATTRIBUTE", "element_key": 2}
    parsed = FeedbackEvent.model_validate(data)
    assert parsed.element_ref == ElementRef(element_kind="MATRIX_ATTRIBUTE", element_key=2)


def test_feedback_element_ref_is_required_but_nullable() -> None:
    data = valid_feedback()
    data["element_ref"] = None
    assert FeedbackEvent.model_validate(data).element_ref is None


@pytest.mark.parametrize("kind", ["CLAIM", "NODE", "MATRIX_ATTRIBUTE"])
def test_element_ref_accepts_each_kind(kind: str) -> None:
    assert ElementRef(element_kind=kind, element_key=1).element_kind == kind  # type: ignore[arg-type]


@pytest.mark.parametrize("kind", ["", "claim", "EDGE", None])
def test_element_ref_rejects_unknown_kind(kind: Any) -> None:
    with pytest.raises(ValidationError):
        ElementRef.model_validate({"element_kind": kind, "element_key": 1})


@pytest.mark.parametrize("key", [0, 1, 99, "a", "node-1", "n.1:x_y", "A" * 64])
def test_element_ref_accepts_int_or_id_keys(key: Any) -> None:
    assert ElementRef.model_validate({"element_kind": "NODE", "element_key": key}).element_key == key


@pytest.mark.parametrize("key", ["", "has space", "a/b", "A" * 65, 1.5, None, [1], True])
def test_element_ref_rejects_bad_keys(key: Any) -> None:
    with pytest.raises(ValidationError):
        ElementRef.model_validate({"element_kind": "NODE", "element_key": key})


# --- pkm.snapshot ----------------------------------------------------------------------------------------------


def test_pkm_snapshot_valid() -> None:
    parsed = PkmSnapshot.model_validate(payload_for("pkm.snapshot"))
    assert parsed.pkm.items[0].concept_key == "kubernetes"
    assert len(parsed.always_rules) == 1


def test_pkm_snapshot_allows_empty_rules_and_items() -> None:
    parsed = PkmSnapshot.model_validate({"pkm": {"items": []}, "always_rules": []})
    assert parsed.pkm.items == ()
    assert parsed.always_rules == []


@pytest.mark.parametrize("version", [0, 2, "1", None])
def test_pkm_snapshot_rejects_other_schema_versions(version: Any) -> None:
    data = payload_for("pkm.snapshot")
    data["pkm"]["schema_version"] = version
    with pytest.raises(ValidationError):
        PkmSnapshot.model_validate(data)


@pytest.mark.parametrize("volatility", ["CORE", "ARCH", "TRANSIENT"])
def test_pkm_snapshot_item_volatility_classes(volatility: str) -> None:
    data = payload_for("pkm.snapshot")
    data["pkm"]["items"][0]["volatility_class"] = volatility
    assert PkmSnapshot.model_validate(data).pkm.items[0].volatility_class == volatility


@pytest.mark.parametrize("volatility", ["", "core", "STABLE", None])
def test_pkm_snapshot_rejects_bad_volatility(volatility: Any) -> None:
    data = payload_for("pkm.snapshot")
    data["pkm"]["items"][0]["volatility_class"] = volatility
    with pytest.raises(ValidationError):
        PkmSnapshot.model_validate(data)


@pytest.mark.parametrize("f0", [-0.1, 1.5, "x", None])
def test_pkm_snapshot_rejects_bad_f0(f0: Any) -> None:
    data = payload_for("pkm.snapshot")
    data["pkm"]["items"][0]["f0"] = f0
    with pytest.raises(ValidationError):
        PkmSnapshot.model_validate(data)


@pytest.mark.parametrize("key", ["", "k" * 201])
def test_pkm_snapshot_rejects_bad_concept_key_length(key: str) -> None:
    data = payload_for("pkm.snapshot")
    data["pkm"]["items"][0]["concept_key"] = key
    with pytest.raises(ValidationError):
        PkmSnapshot.model_validate(data)


@pytest.mark.parametrize("knob", ["headline_words", "option_count", "detail_depth", "pacing"])
def test_pkm_snapshot_always_rule_knobs(knob: str) -> None:
    data = payload_for("pkm.snapshot")
    data["always_rules"][0]["knob"] = knob
    assert PkmSnapshot.model_validate(data).always_rules[0].knob == knob


def test_pkm_snapshot_rejects_unknown_rule_knob() -> None:
    data = payload_for("pkm.snapshot")
    data["always_rules"][0]["knob"] = "volume"
    with pytest.raises(ValidationError):
        PkmSnapshot.model_validate(data)


@pytest.mark.parametrize("value", [5, "short"])
def test_pkm_snapshot_always_rule_value_int_or_string(value: Any) -> None:
    data = payload_for("pkm.snapshot")
    data["always_rules"][0]["value"] = value
    assert PkmSnapshot.model_validate(data).always_rules[0].value == value


@pytest.mark.parametrize("value", [1.5, None, [1], True])
def test_pkm_snapshot_always_rule_value_rejects_other_types(value: Any) -> None:
    data = payload_for("pkm.snapshot")
    data["always_rules"][0]["value"] = value
    with pytest.raises(ValidationError):
        PkmSnapshot.model_validate(data)


def test_pkm_snapshot_rejects_rule_with_non_v4_id() -> None:
    data = payload_for("pkm.snapshot")
    data["always_rules"][0]["rule_id"] = "nope"
    with pytest.raises(ValidationError):
        PkmSnapshot.model_validate(data)


def test_pkm_snapshot_rejects_extra_fields_inside_pkm() -> None:
    data = payload_for("pkm.snapshot")
    data["pkm"]["extra"] = 1
    with pytest.raises(ValidationError):
        PkmSnapshot.model_validate(data)


# --- control ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("action", ["stop", "pause", "resume", "capme_enable", "capme_disable"])
def test_control_accepts_each_action(action: str) -> None:
    assert Control(action=action).action == action  # type: ignore[arg-type]


@pytest.mark.parametrize("action", ["", "STOP", "Pause", "start", "halt", None, 1])
def test_control_rejects_unknown_action(action: Any) -> None:
    with pytest.raises(ValidationError):
        Control.model_validate({"action": action})


# --- ack -----------------------------------------------------------------------------------------------------------


def test_ack_carries_acked_id() -> None:
    ident = uid()
    assert str(Ack.model_validate({"id": ident}).id) == ident


def test_models_are_independent_of_input_mutation() -> None:
    data = payload_for("hitl.answer")
    parsed = HitlAnswer.model_validate(copy.deepcopy(data))
    data["decision"] = "DECLINE"
    assert parsed.decision == "APPROVE"


def test_events_module_exports_enums() -> None:
    assert events.Surface.TAP.value == "TAP"
    assert events.Surface.VOICE.value == "VOICE"
    assert events.Surface.DESKTOP_DIFF.value == "DESKTOP_DIFF"
