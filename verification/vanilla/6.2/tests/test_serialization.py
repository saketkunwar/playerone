"""csp_to_json / csp_from_json and make_system_error (Req 1.3, 1.18-1.22)."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID, uuid4

import pytest
from helpers import FakeSources, dump, make_doc, make_full_doc, MESSAGE_ID, words
from pydantic import ValidationError

from capme.csp.errors import MALFORMED_HEADLINE, PARSE_HEADLINE, HEADLINES
from capme.csp.models import CSP, RiskTier, SystemErrorKind
from capme.csp.validator import (
    SUPPORTED_CSP_VERSION,
    csp_from_json,
    csp_to_json,
    make_system_error,
    validate_csp,
)


def validated(doc: dict[str, Any]) -> CSP:
    result = validate_csp(
        dump(doc), expected_message_id=MESSAGE_ID, headline_ceiling=32, sources=FakeSources()
    )
    assert isinstance(result, CSP), result
    return result


def parsed(csp: CSP) -> dict[str, Any]:
    return json.loads(csp_to_json(csp))


# ------------------------------------------------------------- canonical JSON


def test_output_is_utf8_bytes() -> None:
    assert isinstance(csp_to_json(validated(make_doc())), bytes)


def test_output_is_compact() -> None:
    text = csp_to_json(validated(make_full_doc())).decode("utf-8")
    assert "\n" not in text
    assert '", "' not in text and '": ' not in text
    assert text.startswith('{"epistemic_summary":{"earcon_cue":"CHIME_VERIFIED",')


def test_top_level_keys_follow_declaration_order() -> None:
    keys = list(parsed(validated(make_full_doc())))
    assert keys == [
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
    ]


def test_earcon_cue_is_the_first_key_of_epistemic_summary() -> None:
    assert list(parsed(validated(make_doc()))["epistemic_summary"]) == [
        "earcon_cue",
        "dominant_derivation",
        "has_unresolved_conflict",
    ]


def test_absent_optional_top_level_fields_are_omitted() -> None:
    doc = parsed(validated(make_doc()))
    for name in ("visual_topology", "comparative_matrix", "hitl_proposal", "glossary", "system_error"):
        assert name not in doc


def test_present_optional_fields_are_included() -> None:
    doc = parsed(validated(make_full_doc()))
    for name in ("visual_topology", "comparative_matrix", "hitl_proposal", "glossary"):
        assert name in doc
    assert "system_error" not in doc


def test_empty_glossary_is_kept_because_it_is_not_absent() -> None:
    csp = validated(make_doc(glossary=[]))
    assert parsed(csp)["glossary"] == []


def test_nested_none_values_are_kept_as_null() -> None:
    doc = parsed(validated(make_full_doc()))
    assert doc["comparative_matrix"]["cells"][3]["value"] is None
    assert doc["visual_topology"]["nodes"][1]["label"] is None


def test_enums_are_written_as_their_names() -> None:
    doc = parsed(validated(make_full_doc()))
    assert doc["visual_topology"]["nodes"][0]["status"] == "WARNING"
    assert doc["visual_topology"]["edges"][1]["kind"] == "PRECEDES"
    assert doc["audit_claims"][1]["derivation"] == "MULTI_HOP_INFERENCE"


def test_edge_defaults_are_written() -> None:
    edge = parsed(validated(make_full_doc()))["visual_topology"]["edges"][0]
    assert edge["weight"] == 1.0 and edge["kind"] == "DEFAULT"


def test_message_id_is_written_as_lowercase_hyphenated_text() -> None:
    mid = parsed(validated(make_doc()))["message_id"]
    assert mid == str(MESSAGE_ID)
    assert UUID(mid).version == 4


def test_spliced_span_text_is_serialised() -> None:
    doc = parsed(validated(make_doc()))
    assert doc["provenance_ledger"][0]["text"] == "quick"


def test_non_ascii_is_not_escaped() -> None:
    doc = make_doc()
    doc["audit_claims"][0]["statement"] = "caf\u00e9 \u65e5\u672c \U0001f600"
    raw = csp_to_json(validated(doc)).decode("utf-8")
    assert "caf\u00e9 \u65e5\u672c \U0001f600" in raw
    assert "\\u" not in raw


def test_control_characters_and_quotes_are_escaped() -> None:
    doc = make_doc()
    doc["audit_claims"][0]["statement"] = 'say "hi"\n\tback\\slash'
    csp = validated(doc)
    raw = csp_to_json(csp).decode("utf-8")
    assert "\n" not in raw
    assert json.loads(raw)["audit_claims"][0]["statement"] == 'say "hi"\n\tback\\slash'


def test_datetimes_are_utc_with_millisecond_precision_and_z_suffix() -> None:
    span = parsed(validated(make_full_doc()))["provenance_ledger"][0]
    assert span["valid_from"] == "2024-01-01T00:00:00.000Z"
    assert span["valid_to"] == "2024-06-01T00:00:00.250Z"
    assert span["recorded_at"] == "2024-02-01T12:30:45.123Z"


def test_offset_datetime_is_converted_to_utc() -> None:
    doc = make_full_doc()
    doc["provenance_ledger"][0]["recorded_at"] = "2024-03-01T10:00:00+05:30"
    assert parsed(validated(doc))["provenance_ledger"][0]["recorded_at"] == "2024-03-01T04:30:00.000Z"


def test_sub_millisecond_digits_are_truncated() -> None:
    doc = make_full_doc()
    doc["provenance_ledger"][0]["recorded_at"] = "2024-03-01T10:00:00.123987Z"
    assert parsed(validated(doc))["provenance_ledger"][0]["recorded_at"] == "2024-03-01T10:00:00.123Z"


def test_floats_use_shortest_representation() -> None:
    doc = make_full_doc()
    doc["visual_topology"]["nodes"][0]["criticality_weight"] = 0.1
    doc["visual_topology"]["edges"][1]["weight"] = 0.30000000000000004
    raw = csp_to_json(validated(doc)).decode("utf-8")
    assert '"criticality_weight":0.1,' in raw
    assert '"weight":0.30000000000000004' in raw
    assert '"weight":1.0,' in raw


def test_proposal_risk_tier_is_serialised_by_name_when_set() -> None:
    csp = validated(make_full_doc())
    csp.hitl_proposal.risk_tier = RiskTier.HIGH_CRITICAL  # type: ignore[union-attr]
    assert parsed(csp)["hitl_proposal"]["risk_tier"] == "HIGH_CRITICAL"


def test_serialisation_is_deterministic() -> None:
    csp = validated(make_full_doc())
    assert csp_to_json(csp) == csp_to_json(csp)


# ----------------------------------------------------------------- round trip


def test_round_trip_minimal_document() -> None:
    csp = validated(make_doc())
    first = csp_to_json(csp)
    again = csp_from_json(first)
    assert again == csp
    assert csp_to_json(again) == first


def test_round_trip_full_document() -> None:
    csp = validated(make_full_doc())
    first = csp_to_json(csp)
    again = csp_from_json(first)
    assert again == csp
    assert csp_to_json(again) == first


def test_round_trip_twice_is_stable() -> None:
    first = csp_to_json(validated(make_full_doc()))
    second = csp_to_json(csp_from_json(first))
    third = csp_to_json(csp_from_json(second))
    assert first == second == third


def test_round_trip_with_unicode_and_escapes() -> None:
    doc = make_full_doc()
    doc["audit_claims"][0]["statement"] = 'na\u00efve "quote" \\ \n \u2014 \U0001f600'
    doc["glossary"][0]["definition"] = "tab\there"
    csp = validated(doc)
    first = csp_to_json(csp)
    assert csp_to_json(csp_from_json(first)) == first
    assert csp_from_json(first) == csp


def test_round_trip_with_proposal_state_and_tier() -> None:
    doc = make_full_doc()
    doc["hitl_proposal"]["state_before"] = {"nested": [1, 2.5, None, "x", {"y": False}]}
    csp = validated(doc)
    csp.hitl_proposal.risk_tier = RiskTier.LOW  # type: ignore[union-attr]
    csp.hitl_proposal.reversible = 0.25  # type: ignore[union-attr]
    first = csp_to_json(csp)
    again = csp_from_json(first)
    assert again == csp
    assert again.hitl_proposal.risk_tier is RiskTier.LOW  # type: ignore[union-attr]
    assert csp_to_json(again) == first


def test_round_trip_with_claim_confidence() -> None:
    csp = validated(make_doc())
    csp.audit_claims[0].confidence = 0.8
    first = csp_to_json(csp)
    again = csp_from_json(first)
    assert again.audit_claims[0].confidence == 0.8
    assert csp_to_json(again) == first


def test_round_trip_normalises_non_utc_input_timestamps() -> None:
    doc = make_full_doc()
    doc["provenance_ledger"][0]["valid_from"] = "2024-01-01T05:00:00+05:00"
    csp = validated(doc)
    first = csp_to_json(csp)
    assert csp_to_json(csp_from_json(first)) == first
    assert csp_from_json(first) == csp


@pytest.mark.parametrize("kind", list(SystemErrorKind))
def test_round_trip_system_error(kind: SystemErrorKind) -> None:
    csp = make_system_error(kind, "something broke")
    first = csp_to_json(csp)
    again = csp_from_json(first)
    assert again == csp
    assert csp_to_json(again) == first


def test_round_trip_with_all_floats_at_unit_boundaries() -> None:
    doc = make_full_doc()
    doc["visual_topology"]["nodes"][0]["criticality_weight"] = 0
    doc["visual_topology"]["nodes"][1]["criticality_weight"] = 1
    csp = validated(doc)
    first = csp_to_json(csp)
    assert csp_to_json(csp_from_json(first)) == first


def test_from_json_rejects_garbage() -> None:
    with pytest.raises(ValidationError):
        csp_from_json(b"not json")


def test_from_json_rejects_schema_violation() -> None:
    doc = make_doc()
    del doc["audit_claims"]
    with pytest.raises(ValidationError):
        csp_from_json(dump(doc).encode())


def test_from_json_accepts_whitespace_formatted_input_and_reserialises_canonically() -> None:
    csp = validated(make_full_doc())
    pretty = json.dumps(parsed(csp), indent=2).encode("utf-8")
    again = csp_from_json(pretty)
    assert again == csp
    assert csp_to_json(again) == csp_to_json(csp)


def test_from_json_does_not_run_provenance_checks() -> None:
    # csp_from_json is a plain parse; a span with no text is acceptable to it.
    csp = csp_from_json(dump(make_doc()).encode())
    assert csp.provenance_ledger[0].text is None


# ------------------------------------------------------------- make_system_error


@pytest.mark.parametrize(
    "kind,headline",
    [
        (SystemErrorKind.PARSE_FAILURE, "I couldn't read that response. Please retry."),
        (SystemErrorKind.SCHEMA_FAILURE, "That response was malformed. Please retry."),
        (SystemErrorKind.VERSION_MISMATCH, "That response was malformed. Please retry."),
    ],
)
def test_system_error_headline_per_kind(kind: SystemErrorKind, headline: str) -> None:
    csp = make_system_error(kind, "why")
    assert csp.spoken_projection.bluf_headline == headline
    assert HEADLINES[kind] == headline


def test_headline_constants_match_the_spec_text() -> None:
    assert PARSE_HEADLINE == "I couldn't read that response. Please retry."
    assert MALFORMED_HEADLINE == "That response was malformed. Please retry."


@pytest.mark.parametrize("kind", list(SystemErrorKind))
def test_system_error_shape(kind: SystemErrorKind) -> None:
    csp = make_system_error(kind, "why")
    assert csp.csp_version == SUPPORTED_CSP_VERSION == "1.0.0"
    assert csp.message_id.version == 4
    assert csp.system_error is not None
    assert csp.system_error.kind is kind
    assert csp.system_error.reason == "why"
    assert csp.epistemic_summary.earcon_cue is None
    assert csp.epistemic_summary.dominant_derivation is None
    assert csp.epistemic_summary.has_unresolved_conflict is False
    assert csp.spoken_projection.voice_options_prompt == ""
    assert csp.spoken_projection.grammar_triggers == []
    assert csp.provenance_ledger == []
    assert csp.audit_claims == []
    assert csp.visual_topology is None
    assert csp.comparative_matrix is None
    assert csp.hitl_proposal is None
    assert csp.glossary is None


def test_system_error_has_a_fresh_message_id_each_time() -> None:
    ids = {make_system_error(SystemErrorKind.PARSE_FAILURE, "x").message_id for _ in range(20)}
    assert len(ids) == 20


def test_system_error_headline_is_exempt_from_the_word_range() -> None:
    # 7 words, below the 12-word minimum for normal CSPs (Req 1.20 exempts SYSTEM_ERROR).
    assert len(make_system_error(SystemErrorKind.PARSE_FAILURE, "x").spoken_projection.bluf_headline.split()) < 12


def test_system_error_json_has_only_the_expected_keys() -> None:
    doc = parsed(make_system_error(SystemErrorKind.SCHEMA_FAILURE, "bad shape"))
    assert list(doc) == [
        "epistemic_summary",
        "spoken_projection",
        "csp_version",
        "message_id",
        "provenance_ledger",
        "audit_claims",
        "system_error",
    ]
    assert doc["epistemic_summary"] == {"earcon_cue": None, "dominant_derivation": None, "has_unresolved_conflict": False}
    assert doc["system_error"] == {"kind": "SCHEMA_FAILURE", "reason": "bad shape"}


def test_system_error_reason_is_truncated_to_500() -> None:
    csp = make_system_error(SystemErrorKind.PARSE_FAILURE, "x" * 900)
    assert csp.system_error is not None and len(csp.system_error.reason) == 500


def test_system_error_reason_is_redacted() -> None:
    secret_like = "sk-ant-" + "A1b2C3d4E5f6G7h8"
    csp = make_system_error(SystemErrorKind.PARSE_FAILURE, f"failed with key {secret_like} in header")
    assert csp.system_error is not None
    assert secret_like not in csp.system_error.reason
    assert "[REDACTED]" in csp.system_error.reason


def test_system_error_with_empty_reason_is_allowed() -> None:
    csp = make_system_error(SystemErrorKind.VERSION_MISMATCH, "")
    assert csp.system_error is not None and csp.system_error.reason == ""


def test_system_error_csp_is_rejected_when_sent_back_through_validate_csp() -> None:
    raw = csp_to_json(make_system_error(SystemErrorKind.PARSE_FAILURE, "x")).decode()
    result = validate_csp(raw, expected_message_id=uuid4(), headline_ceiling=32, sources=FakeSources())
    assert not isinstance(result, CSP)


def test_a_headline_of_exactly_twelve_words_round_trips_as_plain_data() -> None:
    doc = make_doc()
    doc["spoken_projection"]["bluf_headline"] = words(12)
    csp = validated(doc)
    assert csp_from_json(csp_to_json(csp)) == csp
