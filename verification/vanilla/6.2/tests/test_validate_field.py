"""validate_field: per-field validation of streamed top-level values (Req 2.5)."""

from __future__ import annotations

import json
from typing import Any

import pytest
from helpers import make_doc, make_full_doc

from capme.csp.errors import Step, ValidationFailure
from capme.csp.models import SystemErrorKind
from capme.csp.validator import validate_field


def field(name: str, value: Any) -> ValidationFailure | None:
    return validate_field(name, json.dumps(value))


@pytest.mark.parametrize("name", list(make_full_doc()))
def test_every_field_of_a_valid_document_passes(name: str) -> None:
    assert field(name, make_full_doc()[name]) is None


def test_minimal_document_fields_pass() -> None:
    for name, value in make_doc().items():
        assert field(name, value) is None, name


@pytest.mark.parametrize(
    "name,value",
    [
        ("epistemic_summary", {"earcon_cue": "LOUD", "dominant_derivation": "DIRECT_EXTRACTION", "has_unresolved_conflict": False}),
        ("epistemic_summary", {"earcon_cue": "CHIME_VERIFIED"}),
        ("epistemic_summary", "not an object"),
        ("epistemic_summary", {"earcon_cue": "CHIME_VERIFIED", "dominant_derivation": "DIRECT_EXTRACTION", "has_unresolved_conflict": False, "x": 1}),
        ("spoken_projection", {"bluf_headline": "x"}),
        ("spoken_projection", {"bluf_headline": "x", "voice_options_prompt": "", "grammar_triggers": [{"phrase": "", "mapped_action_id": "a"}]}),
        ("csp_version", 1),
        ("csp_version", None),
        ("message_id", "6ba7b810-9dad-11d1-80b4-00c04fd430c8"),
        ("message_id", "nope"),
        ("provenance_ledger", [{"span_id": "s1"}]),
        ("provenance_ledger", {"span_id": "s1"}),
        ("provenance_ledger", [{"span_id": "s1", "source_title": "T", "byte_start": -1, "byte_end": 4}]),
        ("audit_claims", [{"statement": "", "derivation": "DIRECT_EXTRACTION", "cited_span_ids": []}]),
        ("audit_claims", [{"statement": "ok", "derivation": "WISHFUL", "cited_span_ids": []}]),
        ("visual_topology", {"topology_kind": "BLOB", "nodes": [], "edges": []}),
        ("visual_topology", {"topology_kind": "CAUSAL_CHAIN", "nodes": [{"id": "n"}], "edges": []}),
        ("comparative_matrix", {"entities": [], "attributes": [{"attribute_id": "a", "label": "A", "priority_rank": 0}], "cells": []}),
        ("hitl_proposal", {"target_resource": "r"}),
        ("hitl_proposal", {"target_resource": "r", "target_scope": "../x", "state_before": 1, "state_after": 2, "human_rationale": "why"}),
        ("glossary", [{"concept_key": "k"}]),
        ("glossary", "text"),
    ],
)
def test_invalid_field_is_a_structure_schema_failure(name: str, value: Any) -> None:
    failure = field(name, value)
    assert isinstance(failure, ValidationFailure)
    assert failure.kind is SystemErrorKind.SCHEMA_FAILURE
    assert failure.step == Step.STRUCTURE
    assert 0 < len(failure.reason) <= 500


def test_failure_reason_points_at_the_bad_member() -> None:
    failure = field("epistemic_summary", {"earcon_cue": "LOUD", "dominant_derivation": "DIRECT_EXTRACTION", "has_unresolved_conflict": False})
    assert failure is not None and "earcon_cue" in failure.reason


def test_failure_reason_does_not_echo_the_bad_value() -> None:
    failure = field("epistemic_summary", {"earcon_cue": "LEAKYVALUE98765", "dominant_derivation": "DIRECT_EXTRACTION", "has_unresolved_conflict": False})
    assert failure is not None and "LEAKYVALUE98765" not in failure.reason


@pytest.mark.parametrize("raw", ["", "{", '{"a":', "nope", "{'a': 1}", "NaN", "Infinity", "-Infinity", "[1,", '"unterminated'])
def test_unparseable_raw_value_is_a_parse_failure(raw: str) -> None:
    failure = validate_field("epistemic_summary", raw)
    assert isinstance(failure, ValidationFailure)
    assert failure.kind is SystemErrorKind.PARSE_FAILURE
    assert failure.step == Step.PARSE


@pytest.mark.parametrize("name", ["bogus", "", "System_Error", "EPISTEMIC_SUMMARY", "csp-version"])
def test_unknown_field_name_is_rejected(name: str) -> None:
    failure = validate_field(name, "{}")
    assert isinstance(failure, ValidationFailure)
    assert failure.kind is SystemErrorKind.SCHEMA_FAILURE
    assert failure.step == Step.STRUCTURE


def test_system_error_field_is_reserved() -> None:
    failure = field("system_error", {"kind": "PARSE_FAILURE", "reason": "x"})
    assert isinstance(failure, ValidationFailure)
    assert failure.kind is SystemErrorKind.SCHEMA_FAILURE


def test_whitespace_around_raw_value_is_tolerated() -> None:
    assert validate_field("csp_version", ' \n"1.0.0"\t ') is None


def test_returns_none_not_a_csp_for_success() -> None:
    assert validate_field("glossary", "[]") is None


def test_optional_field_may_be_null() -> None:
    for name in ("visual_topology", "comparative_matrix", "hitl_proposal", "glossary"):
        assert validate_field(name, "null") is None


def test_required_field_may_not_be_null() -> None:
    for name in ("epistemic_summary", "spoken_projection", "provenance_ledger", "audit_claims", "message_id"):
        failure = validate_field(name, "null")
        assert isinstance(failure, ValidationFailure), name


def test_field_validation_does_not_check_cross_references() -> None:
    # A claim citing a span that is not (yet) in the ledger is a whole-document check (step 4).
    value = [{"statement": "ok", "derivation": "DIRECT_EXTRACTION", "cited_span_ids": ["later"]}]
    assert field("audit_claims", value) is None


def test_field_validation_does_not_check_headline_length() -> None:
    value = make_doc()["spoken_projection"]
    value["bluf_headline"] = "short"
    assert field("spoken_projection", value) is None
