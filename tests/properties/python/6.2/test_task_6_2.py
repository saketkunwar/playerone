"""Locked Hypothesis harness for task 6.2.

Property IR
===========

* Property 1 / Req 1.1-1.22: canonical JSON is deterministic, UTF-8 and
  non-ASCII preserving; parsing and serialization are inverse operations;
  required-field absence, optional-field defaults, model-owned values, and
  SYSTEM_ERROR shapes follow the CSP model definitions.
* Property 2 / Req 2.4-2.8 and design component 1: the scanner emits the
  exact ordered FIELD_COMPLETE/DOCUMENT_COMPLETE stream, preserves raw JSON
  values across nesting, strings, escapes, arrays, and arbitrary token
  boundaries, emits a draft earcon only for the permitted first-key shape,
  and reports SCAN_ERROR for empty, malformed, and post-root garbage input.
* Property 3 / Req 1.2-1.3 and design validation steps 1-8: version, fence,
  structural, referential, temporal, headline, and provenance failures have
  the specified kind and step; valid bi-temporal intervals and byte ranges
  are accepted at their boundaries.
* Property 4 / Req 1.10-1.15 and design component 1: source bytes are the
  sole authority for spliced text; invalid UTF-8, byte-boundary errors,
  unavailable sources, unknown citations, duplicate ids, and discarded LLM
  confidence/risk values behave exactly as specified.
* Property 5 / Req 1.16-1.17 and design component 2: verified_cue covers the
  complete SYSTEM_ERROR, conflict, HITL, and four derivation decision table
  without asserting an unspecified cue representation.
* Property 6 / Req 1.7 and 10.1-10.3: headline word-count and speech-duration
  boundaries, the 0.55 arousal threshold, half-up ceiling formula, and
  monotonicity hold without asserting values that cannot change acceptance at
  the configured rate.
* Property 7 / Req 1.8-1.9 and design data models: topology kinds, node/edge
  boundaries and defaults, matrix positive/unique ranks, HITL required fields
  and scope grammar, and all fixed optional defaults accept and reject at the
  specified boundaries.
* Existing generated properties remain in force for UUIDv4, enums, ranges,
  references, uniqueness, optional proposal/matrix rules, and chunk
  partition invariance. No new property assumes a Jev/LLM/network fixture.

Limitations grounded in the permitted interfaces: the design specifies
pipeline release ordering, Jev-derived enrichment, Allen pair classification,
HITL routing, and computed confidence, but this task's exposed harness
interfaces contain no pipeline, Jev, Allen, or gate entry point. The tests
therefore assert the deterministic CSP validator, model, scanner, and
verified_cue rules that are directly callable; they do not invent signatures
for those unavailable components or assert unspecified computed confidence
values.

Assumed signatures
==================

The design gives the following exact interfaces, which this harness imports:

* ``capme.csp.models`` exports ``CSP``, ``AffectEstimate``,
  ``SystemErrorKind``, ``EpistemicDerivation``, ``Earcon``, ``NodeStatus``,
  ``TopologyKind``, and the CSP submodels. ``CSP`` is a frozen Pydantic v2
  model and supports ``model_dump``/equality.
* ``capme.csp.validator`` exports ``ValidationFailure`` with ``kind``,
  ``reason``, and ``step`` fields; ``validate_csp(raw, *,
  expected_message_id, headline_ceiling, sources)`` returns either ``CSP`` or
  ``ValidationFailure``; ``make_system_error(kind, reason)`` returns ``CSP``;
  ``csp_to_json(csp)`` returns
  ``bytes``; ``csp_from_json(data)`` accepts ``bytes`` and returns ``CSP``;
  and ``validate_field(name, raw_value)`` returns ``None`` or
  ``ValidationFailure`` for one completed top-level field.
* ``capme.csp.headline.headline_ceiling(affect)`` accepts an
  ``AffectEstimate | None`` and returns ``int``.
* ``capme.csp.earcon_rule.verified_cue(csp)`` accepts a ``CSP`` and returns an
  ``Earcon | None``.
* ``capme.csp.stream_scanner`` exports ``ScanEvent`` and
  ``CspStreamScanner``; ``feed(delta)`` and ``finish()`` each return
  ``list[ScanEvent]``. A scan event exposes ``kind``, ``key``, and ``raw``.
* The validator's ``sources`` argument is not consulted when
  ``provenance_ledger`` is empty. For provenance tests, the harness assumes
  the synchronous adaptation implied by the synchronous ``validate_csp``
  signature: ``sources.resolve(title)`` returns an object with ``source_id``
  (or ``None``), ``sources.read_bytes(source_id, start, end)`` returns bytes,
  and ``sources.length(source_id)`` returns an integer byte length.

No test uses a repository fixture, writes a file, contacts a service, or
invokes a classifier.
"""

from __future__ import annotations

import json
import math
import re
import uuid
from typing import Any

import pytest
from hypothesis import given, strategies as st
from pydantic import ValidationError

from capme.csp.earcon_rule import verified_cue
from capme.csp.headline import headline_ceiling
from capme.csp.models import AffectEstimate, CSP, SystemErrorKind
from capme.csp.stream_scanner import CspStreamScanner
from capme.csp.validator import (
    SUPPORTED_MAJOR,
    SUPPORTED_MIN_MINOR,
    ValidationFailure,
    csp_from_json,
    csp_to_json,
    make_system_error,
    validate_csp,
    validate_field,
)


EXPECTED_MESSAGE_ID = uuid.UUID("6f4a2e38-5f03-4e7f-8f1c-92a8c04b5510")
MALFORMED_HEADLINE = "That response was malformed. Please retry."
PARSE_HEADLINE = "I couldn't read that response. Please retry."


class _NoSources:
    """Runtime placeholder for validation cases with an empty ledger."""


NO_SOURCES = _NoSources()


WORDS = st.sampled_from(
    [
        "alpha",
        "beta",
        "café",
        "δelta",
        "路径",
        "verified",
        "result",
        "supports",
        "the",
        "claim",
        "today",
        "clearly",
    ]
)


@st.composite
def headline_strategy(draw: st.DrawFn) -> str:
    return " ".join(draw(st.lists(WORDS, min_size=12, max_size=32)))


def _base_document(
    *,
    version: str = "1.0.0",
    message_id: uuid.UUID = EXPECTED_MESSAGE_ID,
    headline: str = "alpha beta café δelta 路径 verified result supports the claim today clearly",
) -> dict[str, Any]:
    # Dict insertion order is normative for the scanner's streaming order.
    return {
        "epistemic_summary": {
            "earcon_cue": "CHIME_VERIFIED",
            "dominant_derivation": "DIRECT_EXTRACTION",
            "has_unresolved_conflict": False,
        },
        "spoken_projection": {
            "bluf_headline": headline,
            "voice_options_prompt": "Why, source, or pin?",
            "grammar_triggers": [],
        },
        "csp_version": version,
        "message_id": str(message_id),
        "provenance_ledger": [],
        "audit_claims": [],
    }


@st.composite
def valid_csp_document(draw: st.DrawFn) -> dict[str, Any]:
    document = _base_document(headline=draw(headline_strategy()))

    if draw(st.booleans()):
        document["visual_topology"] = {
            "topology_kind": "CAUSAL_CHAIN",
            "nodes": [
                {
                    "id": "node-a",
                    "label": "A β",
                    "status": "NOMINAL",
                    "criticality_weight": draw(st.sampled_from([0.0, 0.5, 1.0])),
                    "epistemic_type": "DIRECT_EXTRACTION",
                    "provenance_span_ids": [],
                }
            ],
            "edges": [],
        }

    if draw(st.booleans()):
        document["comparative_matrix"] = {
            "entities": [{"entity_id": "entity-a", "label": "Entity α", "is_anomalous": False}],
            "attributes": [
                {"attribute_id": "attribute-a", "label": "Value", "priority_rank": 1, "unit": "u"}
            ],
            "cells": [
                {
                    "entity_id": "entity-a",
                    "attribute_id": "attribute-a",
                    "value": "β",
                    "provenance_span_ids": [],
                }
            ],
        }

    if draw(st.booleans()):
        document["hitl_proposal"] = {
            "target_resource": "resource-a",
            "target_scope": "prod/service",
            "state_before": {"enabled": False},
            "state_after": {"enabled": True},
            "human_rationale": "Apply the requested change.",
            "risk_tier": "LOW",
            "reversible": draw(st.sampled_from([0.0, 0.5, 1.0])),
        }

    if draw(st.booleans()):
        document["glossary"] = [{"concept_key": "entity-a", "definition": "A short definition."}]

    return document


@st.composite
def version_strings(draw: st.DrawFn) -> str:
    valid = draw(st.booleans())
    if valid:
        major = SUPPORTED_MAJOR
        minor = draw(st.integers(min_value=SUPPORTED_MIN_MINOR, max_value=4))
        patch = draw(st.integers(min_value=0, max_value=4))
        return f"{major}.{minor}.{patch}"
    return draw(
        st.one_of(
            st.sampled_from(
                [
                    "",
                    "1",
                    "1.0",
                    "1.0.0.0",
                    "01.0.0",
                    "1.00.0",
                    "1.0.00",
                    "-1.0.0",
                    " 1.0.0",
                    "1.0.0 ",
                    "v1.0.0",
                    "2.0.0",
                ]
            ),
            st.text(min_size=0, max_size=24),
        )
    )


def _json(document: dict[str, Any]) -> str:
    return json.dumps(document, ensure_ascii=False, separators=(",", ":"))


def _validate(
    raw: str,
    *,
    headline_limit: int = 32,
    sources: Any = NO_SOURCES,
) -> CSP | ValidationFailure:
    return validate_csp(
        raw,
        expected_message_id=EXPECTED_MESSAGE_ID,
        headline_ceiling=headline_limit,
        sources=sources,
    )


def _failure_kind(result: ValidationFailure) -> str:
    kind = result.kind
    return str(getattr(kind, "value", kind))


def _event_signature(event: Any) -> tuple[Any, Any, Any]:
    return (
        getattr(event.kind, "value", event.kind),
        event.key,
        event.raw,
    )


@given(valid_csp_document())
def test_property_1_csp_json_round_trip(document: dict[str, Any]) -> None:
    """Feature: capme-engine, Property 1: CSP JSON round-trip."""
    original = csp_from_json(_json(document).encode("utf-8"))
    first = csp_to_json(original)
    parsed = csp_from_json(first)
    second = csp_to_json(parsed)

    assert second == first
    assert parsed == original
    assert json.loads(first.decode("utf-8"))["csp_version"] == document["csp_version"]


@given(st.text(max_size=500, alphabet=st.characters(blacklist_categories=("Cs",))))
def test_property_1_system_error_json_round_trip(reason: str) -> None:
    """Feature: capme-engine, Property 1: SYSTEM_ERROR round-trip."""
    for kind in SystemErrorKind:
        original = make_system_error(kind, reason)
        first = csp_to_json(original)
        parsed = csp_from_json(first)
        assert csp_to_json(parsed) == first
        assert parsed == original


@given(version_strings())
def test_property_3_version_acceptance_is_exact(version: str) -> None:
    """Feature: capme-engine, Property 3: csp_version acceptance rule."""
    result = _validate(_json(_base_document(version=version)))
    matches = re.fullmatch(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)", version)
    expected_valid = bool(matches) and int(matches.group(1)) == SUPPORTED_MAJOR and int(matches.group(2)) >= SUPPORTED_MIN_MINOR

    if expected_valid:
        assert not isinstance(result, ValidationFailure)
        assert result.message_id == EXPECTED_MESSAGE_ID
    else:
        assert isinstance(result, ValidationFailure)
        assert _failure_kind(result) == "VERSION_MISMATCH"
        system_error = make_system_error(SystemErrorKind.VERSION_MISMATCH, result.reason)
        assert system_error.spoken_projection.bluf_headline == MALFORMED_HEADLINE
        assert system_error.system_error.kind.value == "VERSION_MISMATCH"


def test_validator_reports_parse_and_schema_failure_codes() -> None:
    """Feature: capme-engine, Property 3: parse and schema failure codes."""
    parse_failure = _validate("not JSON")
    assert isinstance(parse_failure, ValidationFailure)
    assert _failure_kind(parse_failure) == "PARSE_FAILURE"

    schema_failure = _validate(_json({"csp_version": "1.0.0"}))
    assert isinstance(schema_failure, ValidationFailure)
    assert _failure_kind(schema_failure) == "SCHEMA_FAILURE"

    parse_error = make_system_error(SystemErrorKind.PARSE_FAILURE, parse_failure.reason)
    assert parse_error.spoken_projection.bluf_headline == PARSE_HEADLINE
    assert parse_error.system_error.kind.value == "PARSE_FAILURE"


def test_validator_accepts_all_required_fields_without_optional_fields() -> None:
    """Feature: capme-engine, Property 3: required CSP fields are sufficient."""
    result = _validate(_json(_base_document()))
    assert not isinstance(result, ValidationFailure), result


@pytest.mark.parametrize(
    "missing",
    [
        "csp_version",
        "message_id",
        "epistemic_summary",
        "spoken_projection",
        "provenance_ledger",
        "audit_claims",
    ],
)
def test_validator_rejects_each_missing_required_field(missing: str) -> None:
    """Feature: capme-engine, Property 3: required-field rejection."""
    document = _base_document()
    del document[missing]
    result = _validate(_json(document))
    assert isinstance(result, ValidationFailure)
    assert _failure_kind(result) == "SCHEMA_FAILURE"


@pytest.mark.parametrize(
    ("field_path", "replacement"),
    [
        (("message_id",), "not-a-uuid"),
        (("message_id",), "6f4a2e38-5f03-4e7f-1f1c-92a8c04b5510"),
        (("epistemic_summary", "earcon_cue"), "NOT_AN_EARCON"),
        (("epistemic_summary", "dominant_derivation"), "NOT_A_DERIVATION"),
        (("epistemic_summary", "has_unresolved_conflict"), "not-a-bool"),
        (("spoken_projection", "bluf_headline"), "too short"),
        (
            ("spoken_projection", "grammar_triggers"),
            [
                {"phrase": "x", "mapped_action_id": "a"},
                {"phrase": "y", "mapped_action_id": "b"},
                {"phrase": "z", "mapped_action_id": "c"},
                {"phrase": "w", "mapped_action_id": "d"},
            ],
        ),
    ],
)
def test_validator_rejects_structural_mutations(
    field_path: tuple[str, ...], replacement: Any
) -> None:
    """Feature: capme-engine, Property 3: structural schema rejection."""
    document = _base_document()
    target: Any = document
    for part in field_path[:-1]:
        target = target[part]
    target[field_path[-1]] = replacement
    result = _validate(_json(document))
    assert isinstance(result, ValidationFailure)
    assert _failure_kind(result) == "SCHEMA_FAILURE"


def test_validator_rejects_referential_and_uniqueness_mutations() -> None:
    """Feature: capme-engine, Property 3: referential validation rules."""
    duplicate_nodes = _base_document()
    duplicate_nodes["visual_topology"] = {
        "topology_kind": "CAUSAL_CHAIN",
        "nodes": [
            {
                "id": "same",
                "status": "NOMINAL",
                "criticality_weight": 0.0,
                "epistemic_type": "DIRECT_EXTRACTION",
                "provenance_span_ids": [],
            },
            {
                "id": "same",
                "status": "WARNING",
                "criticality_weight": 1.0,
                "epistemic_type": "SPECULATIVE_EXTRAPOLATION",
                "provenance_span_ids": [],
            },
        ],
        "edges": [],
    }
    result = _validate(_json(duplicate_nodes))
    assert isinstance(result, ValidationFailure)
    assert _failure_kind(result) == "SCHEMA_FAILURE"

    bad_edge = _base_document()
    bad_edge["visual_topology"] = {
        "topology_kind": "TEMPORAL_TIMELINE",
        "nodes": [
            {
                "id": "node-a",
                "status": "NOMINAL",
                "criticality_weight": 0.5,
                "epistemic_type": "DIRECT_EXTRACTION",
                "provenance_span_ids": [],
            }
        ],
        "edges": [{"source": "node-a", "target": "missing", "weight": 1.0}],
    }
    result = _validate(_json(bad_edge))
    assert isinstance(result, ValidationFailure)
    assert _failure_kind(result) == "SCHEMA_FAILURE"

    duplicate_priority = _base_document()
    duplicate_priority["comparative_matrix"] = {
        "entities": [],
        "attributes": [
            {"attribute_id": "a", "label": "A", "priority_rank": 1},
            {"attribute_id": "b", "label": "B", "priority_rank": 1},
        ],
        "cells": [],
    }
    result = _validate(_json(duplicate_priority))
    assert isinstance(result, ValidationFailure)
    assert _failure_kind(result) == "SCHEMA_FAILURE"


def test_property_4_system_error_shape_and_earcon_suppression() -> None:
    """Feature: capme-engine, Property 4: SYSTEM_ERROR CSPs carry and trigger no earcon."""
    headlines = {
        "PARSE_FAILURE": PARSE_HEADLINE,
        "SCHEMA_FAILURE": MALFORMED_HEADLINE,
        "VERSION_MISMATCH": MALFORMED_HEADLINE,
    }
    errors = [make_system_error(kind, "reason with β and {braces}") for kind in SystemErrorKind]
    assert len({error.message_id for error in errors}) == len(errors)

    for error in errors:
        kind = error.system_error.kind.value
        assert error.csp_version == "1.0.0"
        assert error.message_id.version == 4
        assert error.epistemic_summary.earcon_cue is None
        assert error.epistemic_summary.dominant_derivation is None
        assert error.epistemic_summary.has_unresolved_conflict is False
        assert error.spoken_projection.bluf_headline == headlines[kind]
        assert error.spoken_projection.voice_options_prompt == ""
        assert error.spoken_projection.grammar_triggers == []
        assert error.provenance_ledger == []
        assert error.audit_claims == []
        assert error.visual_topology is None
        assert error.comparative_matrix is None
        assert error.hitl_proposal is None
        assert error.glossary is None
        assert verified_cue(error) is None


def _partition(text: str, sizes: list[int]) -> list[str]:
    chunks: list[str] = []
    cursor = 0
    for size in sizes:
        if cursor >= len(text):
            break
        next_cursor = min(len(text), cursor + max(1, size))
        chunks.append(text[cursor:next_cursor])
        cursor = next_cursor
    if cursor < len(text):
        chunks.append(text[cursor:])
    return chunks


@st.composite
def scanner_document(draw: st.DrawFn) -> str:
    document = _base_document(
        headline='alpha "quoted" beta {braced} café δelta 路径 verified result supports the claim today clearly'
    )
    raw = _json(document)
    prefix = "  \n" if draw(st.booleans()) else ""
    if draw(st.booleans()):
        return f"{prefix}```json\n{raw}\n```"
    return prefix + raw


@given(scanner_document(), st.lists(st.integers(min_value=1, max_value=25), max_size=180))
def test_property_5_stream_scanner_partition_invariance(document: str, sizes: list[int]) -> None:
    """Feature: capme-engine, Property 5: stream scanner is chunking-invariant."""
    whole = CspStreamScanner()
    whole_events = whole.feed(document) + whole.finish()

    partitioned = CspStreamScanner()
    chunks = _partition(document, sizes)
    partitioned_events: list[Any] = []
    for chunk in chunks:
        partitioned_events.extend(partitioned.feed(chunk))
    partitioned_events.extend(partitioned.finish())

    assert [_event_signature(event) for event in partitioned_events] == [
        _event_signature(event) for event in whole_events
    ]
    assert sum(_event_signature(event)[0] == "DRAFT_EARCON" for event in whole_events) == 1
    assert sum(_event_signature(event)[0] == "DOCUMENT_COMPLETE" for event in whole_events) == 1


def test_property_5_scanner_requires_first_key_shape_for_draft_earcon() -> None:
    """Feature: capme-engine, Property 5: draft earcon first-key guard."""
    wrong_nested_order = (
        '{"epistemic_summary":{"dominant_derivation":"DIRECT_EXTRACTION",'
        '"earcon_cue":"CHIME_VERIFIED","has_unresolved_conflict":false}}'
    )
    invalid_cue = (
        '{"epistemic_summary":{"earcon_cue":"INVALID",'
        '"dominant_derivation":"DIRECT_EXTRACTION","has_unresolved_conflict":false}}'
    )
    for raw in (wrong_nested_order, invalid_cue):
        scanner = CspStreamScanner()
        events = scanner.feed(raw) + scanner.finish()
        assert all(_event_signature(event)[0] != "DRAFT_EARCON" for event in events)


def test_property_5_scanner_reports_partial_and_malformed_input() -> None:
    """Feature: capme-engine, Property 5: malformed and partial input is reported."""
    for raw in ('{"epistemic_summary":', '{"epistemic_summary": {"earcon_cue": "CHIME_VERIFIED"}'):
        scanner = CspStreamScanner()
        events = scanner.feed(raw) + scanner.finish()
        assert any(_event_signature(event)[0] == "SCAN_ERROR" for event in events)


@given(st.floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False))
def test_property_6_headline_ceiling_has_exact_boundaries_and_formula(arousal: float) -> None:
    """Feature: capme-engine, Property 6: headline ceiling and word-count acceptance."""
    null_limit = headline_ceiling(None)
    estimate = AffectEstimate(
        arousal_phys=arousal,
        frustration_ui=0.0,
        urgency_task=0.0,
        fatigue_cog=0.0,
        confidence=1.0,
        updated_at=0,
    )
    actual = headline_ceiling(estimate)
    if arousal <= 0.55:
        assert actual == 32
    else:
        assert actual == math.floor(32 - 20 * (arousal - 0.55) / 0.45 + 0.5)
    assert null_limit == 32


def test_property_6_headline_ceiling_monotonic_and_boundary_values() -> None:
    """Feature: capme-engine, Property 6: arousal compression boundaries."""
    values = [
        headline_ceiling(None),
        headline_ceiling(
            AffectEstimate(
                arousal_phys=0.55,
                frustration_ui=0.0,
                urgency_task=0.0,
                fatigue_cog=0.0,
                confidence=1.0,
                updated_at=0,
            )
        ),
        headline_ceiling(
            AffectEstimate(
                arousal_phys=1.0,
                frustration_ui=0.0,
                urgency_task=0.0,
                fatigue_cog=0.0,
                confidence=1.0,
                updated_at=0,
            )
        ),
    ]
    assert values == [32, 32, 12]
    assert values[0] >= values[1] >= values[2]


@given(
    st.integers(min_value=10, max_value=34),
    st.sampled_from([None, 0.0, 0.55, 0.550001, 1.0]),
)
def test_property_6_validator_accepts_exactly_headline_ceiling(
    word_count: int, arousal: float | None
) -> None:
    """Feature: capme-engine, Property 6: validator word-count acceptance."""
    if arousal is None:
        limit = headline_ceiling(None)
    else:
        limit = headline_ceiling(
            AffectEstimate(
                arousal_phys=arousal,
                frustration_ui=0.0,
                urgency_task=0.0,
                fatigue_cog=0.0,
                confidence=1.0,
                updated_at=0,
            )
        )
    headline = " ".join(["word"] * word_count)
    result = _validate(_json(_base_document(headline=headline)), headline_limit=limit)
    expected = 12 <= word_count <= limit and word_count * 60 / 165 < 15
    if expected:
        assert not isinstance(result, ValidationFailure), result
    else:
        assert isinstance(result, ValidationFailure)
        assert _failure_kind(result) == "SCHEMA_FAILURE"


def test_property_6_duration_and_word_boundaries_at_default_rate() -> None:
    """Feature: capme-engine, Property 6: 12/32 accepted and 11/33 rejected."""
    for count, accepted in ((11, False), (12, True), (32, True), (33, False)):
        result = _validate(_json(_base_document(headline="word " * (count - 1) + "word")))
        assert isinstance(result, ValidationFailure) is (not accepted)
        if not accepted:
            assert _failure_kind(result) == "SCHEMA_FAILURE"


class _MemorySources:
    """Synchronous test SourceStore used by the synchronous validator contract."""

    def __init__(self, content: bytes | None = b"Hello") -> None:
        self.content = content

    def resolve(self, source_title: str) -> Any:
        if source_title != "source-a" or self.content is None:
            return None
        return type("SourceRef", (), {"source_id": "source-a-id"})()

    def read_bytes(self, source_id: str, start: int, end: int) -> bytes:
        assert source_id == "source-a-id"
        assert self.content is not None
        return self.content[start:end]

    def length(self, source_id: str) -> int:
        assert source_id == "source-a-id"
        assert self.content is not None
        return len(self.content)


def _document_with_source_span() -> dict[str, Any]:
    document = _base_document()
    document["provenance_ledger"] = [
        {
            "span_id": "span-a",
            "source_title": "source-a",
            "byte_start": 0,
            "byte_end": 5,
            "text": "LLM supplied text must be discarded",
        }
    ]
    document["audit_claims"] = [
        {
            "statement": "The source supports this claim.",
            "derivation": "DIRECT_EXTRACTION",
            "cited_span_ids": ["span-a"],
        }
    ]
    return document


def test_validator_splices_source_bytes_and_discards_llm_span_text() -> None:
    """Feature: capme-engine, Property 3: provenance bytes are authoritative."""
    result = validate_csp(
        _json(_document_with_source_span()),
        expected_message_id=EXPECTED_MESSAGE_ID,
        headline_ceiling=32,
        sources=_MemorySources(),
    )
    assert not isinstance(result, ValidationFailure), result
    assert result.provenance_ledger[0].text == "Hello"


@pytest.mark.parametrize(
    "source_store, byte_start, byte_end",
    [
        (_MemorySources(None), 0, 5),
        (_MemorySources(b"Hi"), 0, 5),
        (_MemorySources(b"\xff"), 0, 1),
    ],
)
def test_validator_rejects_unavailable_out_of_range_and_non_utf8_sources(
    source_store: _MemorySources, byte_start: int, byte_end: int
) -> None:
    """Feature: capme-engine, Property 3: provenance source validation."""
    document = _document_with_source_span()
    document["provenance_ledger"][0]["byte_start"] = byte_start
    document["provenance_ledger"][0]["byte_end"] = byte_end
    result = validate_csp(
        _json(document),
        expected_message_id=EXPECTED_MESSAGE_ID,
        headline_ceiling=32,
        sources=source_store,
    )
    assert isinstance(result, ValidationFailure)
    assert _failure_kind(result) == "SCHEMA_FAILURE"


def test_validator_rejects_unresolved_references_and_optional_field_mutations() -> None:
    """Feature: capme-engine, Property 3: cross-field reference validation."""
    missing_span = _base_document()
    missing_span["audit_claims"] = [
        {
            "statement": "A claim with a missing citation.",
            "derivation": "DIRECT_EXTRACTION",
            "cited_span_ids": ["missing"],
        }
    ]
    result = _validate(_json(missing_span))
    assert isinstance(result, ValidationFailure)
    assert _failure_kind(result) == "SCHEMA_FAILURE"

    missing_node_span = _base_document()
    missing_node_span["visual_topology"] = {
        "topology_kind": "CAUSAL_CHAIN",
        "nodes": [
            {
                "id": "node-a",
                "status": "NOMINAL",
                "criticality_weight": 0.5,
                "epistemic_type": "DIRECT_EXTRACTION",
                "provenance_span_ids": ["missing"],
            }
        ],
        "edges": [],
    }
    result = _validate(_json(missing_node_span))
    assert isinstance(result, ValidationFailure)
    assert _failure_kind(result) == "SCHEMA_FAILURE"

    invalid_scope = _base_document()
    invalid_scope["hitl_proposal"] = {
        "target_resource": "resource-a",
        "target_scope": "prod/../service",
        "state_before": {},
        "state_after": {},
        "human_rationale": "Invalid path",
    }
    result = _validate(_json(invalid_scope))
    assert isinstance(result, ValidationFailure)
    assert _failure_kind(result) == "SCHEMA_FAILURE"

    missing_proposal_field = _base_document()
    missing_proposal_field["hitl_proposal"] = {
        "target_resource": "resource-a",
        "target_scope": "prod/service",
        "state_before": {},
        "state_after": {},
    }
    result = _validate(_json(missing_proposal_field))
    assert isinstance(result, ValidationFailure)
    assert _failure_kind(result) == "SCHEMA_FAILURE"


def test_validator_discards_llm_risk_fields_and_assigns_proposal_uuid() -> None:
    """Feature: capme-engine, Property 3: LLM risk fields are not trusted."""
    document = _base_document()
    document["hitl_proposal"] = {
        "target_resource": "resource-a",
        "target_scope": "prod/service",
        "state_before": {"enabled": False},
        "state_after": {"enabled": True},
        "human_rationale": "Apply the requested change.",
        "risk_tier": "HIGH_CRITICAL",
        "reversible": 0.0,
    }
    result = _validate(_json(document))
    assert not isinstance(result, ValidationFailure), result
    assert result.hitl_proposal.risk_tier is None
    assert result.hitl_proposal.reversible is None
    assert result.hitl_proposal.proposal_id is not None
    assert result.hitl_proposal.proposal_id.version == 4


@given(
    st.floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False),
    st.floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False),
)
def test_property_6_headline_ceiling_is_monotone_in_arousal(a1: float, a2: float) -> None:
    """Feature: capme-engine, Property 6: headline ceiling is monotone."""
    low, high = sorted((a1, a2))
    def estimate(arousal: float) -> AffectEstimate:
        return AffectEstimate(
            arousal_phys=arousal,
            frustration_ui=0.0,
            urgency_task=0.0,
            fatigue_cog=0.0,
            confidence=1.0,
            updated_at=0,
        )

    assert headline_ceiling(estimate(low)) >= headline_ceiling(estimate(high))


def test_validator_field_scanner_contract_accepts_and_rejects_completed_fields() -> None:
    """Feature: capme-engine, Property 5: completed fields are validated before release."""
    document = _base_document()
    for name, value in document.items():
        assert validate_field(
            name, json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        ) is None

    invalid = validate_field(
        "epistemic_summary",
        '{"earcon_cue":"NOT_AN_EARCON","dominant_derivation":"DIRECT_EXTRACTION",'
        '"has_unresolved_conflict":false}',
    )
    assert isinstance(invalid, ValidationFailure)
    assert _failure_kind(invalid) == "SCHEMA_FAILURE"

    unknown = validate_field("unknown_top_level_field", "null")
    assert isinstance(unknown, ValidationFailure)
    assert _failure_kind(unknown) == "SCHEMA_FAILURE"


# ---------------------------------------------------------------------------
# Strengthening examples for the locked harness (Task 6.1 re-run)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("dominant", "has_conflict", "risk", "expected"),
    [
        ("DIRECT_EXTRACTION", False, None, "CHIME_VERIFIED"),
        ("MULTI_HOP_INFERENCE", False, None, "TONE_INFERRED"),
        ("SPECULATIVE_EXTRAPOLATION", False, None, "TONE_SPECULATIVE"),
        ("CONFLICT_DETECTED", False, None, "ALERT_CONFLICT"),
        ("DIRECT_EXTRACTION", True, None, "ALERT_CONFLICT"),
        ("MULTI_HOP_INFERENCE", True, "LOW", "ALERT_CONFLICT"),
        ("SPECULATIVE_EXTRAPOLATION", True, "HIGH_CRITICAL", "ALERT_CONFLICT"),
        ("CONFLICT_DETECTED", True, "MEDIUM", "ALERT_CONFLICT"),
        ("DIRECT_EXTRACTION", False, "LOW", "PROMPT_HITL"),
        ("MULTI_HOP_INFERENCE", False, "MEDIUM", "PROMPT_HITL"),
        ("SPECULATIVE_EXTRAPOLATION", False, "HIGH_CRITICAL", "PROMPT_HITL"),
        ("CONFLICT_DETECTED", False, "LOW", "ALERT_CONFLICT"),
        ("DIRECT_EXTRACTION", False, "NONE", "CHIME_VERIFIED"),
    ],
)
def test_verified_cue_complete_decision_table(
    dominant: str, has_conflict: bool, risk: str | None, expected: str
) -> None:
    """Req 1.16-1.17 and 12.9: conflict and HITL suppression precede derivation."""
    document = _base_document()
    document["epistemic_summary"] = {
        "earcon_cue": "CHIME_VERIFIED",
        "dominant_derivation": dominant,
        "has_unresolved_conflict": has_conflict,
    }
    if risk is not None:
        document["hitl_proposal"] = {
            "target_resource": "resource-a",
            "target_scope": "prod/service",
            "state_before": {"enabled": False},
            "state_after": {"enabled": True},
            "human_rationale": "Apply the requested change.",
            "risk_tier": risk,
            "reversible": 0.99,
        }
    csp = csp_from_json(_json(document).encode("utf-8"))
    cue = verified_cue(csp)
    assert cue is not None
    assert getattr(cue, "value", cue) == expected


@pytest.mark.parametrize("kind", list(SystemErrorKind))
def test_verified_cue_suppresses_every_system_error(kind: SystemErrorKind) -> None:
    """Req 1.20 and design earcon rule: SYSTEM_ERROR has no verified cue."""
    assert verified_cue(make_system_error(kind, "failure")) is None


def _source_document(byte_start: int, byte_end: int, *, content_text: str = "0123456789") -> dict[str, Any]:
    document = _base_document()
    document["provenance_ledger"] = [
        {
            "span_id": "span-a",
            "source_title": "source-a",
            "byte_start": byte_start,
            "byte_end": byte_end,
            "text": "untrusted model text",
        }
    ]
    document["audit_claims"] = [
        {
            "statement": "A source-backed claim.",
            "derivation": "DIRECT_EXTRACTION",
            "cited_span_ids": ["span-a"],
        }
    ]
    return document


@pytest.mark.parametrize(
    ("start", "end", "expected_ok", "expected_step"),
    [
        (0, 1, True, None),
        (0, 10, True, None),
        (9, 10, True, None),
        (5, 5, False, 7),
        (5, 4, False, 7),
        (0, 11, False, 7),
        (-1, 1, False, 3),
    ],
)
def test_provenance_byte_interval_boundaries(
    start: int, end: int, expected_ok: bool, expected_step: int | None
) -> None:
    """Req 1.10-1.12: 0 <= start < end <= source byte length."""
    result = validate_csp(
        _json(_source_document(start, end)),
        expected_message_id=EXPECTED_MESSAGE_ID,
        headline_ceiling=32,
        sources=_MemorySources(b"0123456789"),
    )
    assert isinstance(result, ValidationFailure) is (not expected_ok)
    if isinstance(result, ValidationFailure):
        assert _failure_kind(result) == "SCHEMA_FAILURE"
        assert result.step == expected_step


@given(st.integers(min_value=0, max_value=8), st.integers(min_value=1, max_value=10))
def test_generated_valid_and_reversed_source_ranges(start: int, end: int) -> None:
    """Req 1.10: every generated strict range accepts; non-strict ranges fail."""
    result = validate_csp(
        _json(_source_document(start, end)),
        expected_message_id=EXPECTED_MESSAGE_ID,
        headline_ceiling=32,
        sources=_MemorySources(b"0123456789"),
    )
    if start < end:
        assert not isinstance(result, ValidationFailure), result
    else:
        assert isinstance(result, ValidationFailure)
        assert _failure_kind(result) == "SCHEMA_FAILURE"
        assert result.step == 7


@pytest.mark.parametrize(
    ("valid_from", "valid_to", "expected_ok"),
    [
        ("2024-01-01T00:00:00Z", "2024-01-01T00:00:01Z", True),
        ("2024-01-01T00:00:00Z", "2024-01-02T00:00:00Z", True),
        ("2024-01-01T00:00:00Z", "2024-01-01T00:00:00Z", False),
        ("2024-01-02T00:00:00Z", "2024-01-01T00:00:00Z", False),
    ],
)
def test_bitemporal_interval_strict_order(
    valid_from: str, valid_to: str, expected_ok: bool
) -> None:
    """Req 12.3 and validation step 5: valid_from must be less than valid_to."""
    document = _source_document(0, 5)
    document["provenance_ledger"][0]["entity_key"] = "entity-a"
    document["provenance_ledger"][0]["claim_predicate"] = "state"
    document["provenance_ledger"][0]["valid_from"] = valid_from
    document["provenance_ledger"][0]["valid_to"] = valid_to
    source_store = _MemorySources(b"0123456789") if expected_ok else NO_SOURCES
    result = _validate(_json(document), sources=source_store)
    assert isinstance(result, ValidationFailure) is (not expected_ok)
    if isinstance(result, ValidationFailure):
        assert _failure_kind(result) == "SCHEMA_FAILURE"
        assert result.step == 5


@given(st.text(min_size=1, max_size=24, alphabet=st.characters(max_codepoint=127)))
def test_generated_ascii_source_splicing_uses_source_bytes(text: str) -> None:
    """Req 1.11: every accepted source slice replaces the model's text."""
    content = text.encode("utf-8")
    document = _source_document(0, len(content))
    result = validate_csp(
        _json(document),
        expected_message_id=EXPECTED_MESSAGE_ID,
        headline_ceiling=32,
        sources=_MemorySources(content),
    )
    assert not isinstance(result, ValidationFailure), result
    assert result.provenance_ledger[0].text == text


@pytest.mark.parametrize(
    ("content", "start", "end", "expected"),
    [
        ("AéB".encode("utf-8"), 1, 3, "é"),
        ("AéB".encode("utf-8"), 2, 3, None),
        (b"\xff", 0, 1, None),
    ],
)
def test_utf8_splicing_and_multibyte_boundaries(
    content: bytes, start: int, end: int, expected: str | None
) -> None:
    """Req 1.12: byte ranges must decode as UTF-8, including multibyte edges."""
    result = validate_csp(
        _json(_source_document(start, end)),
        expected_message_id=EXPECTED_MESSAGE_ID,
        headline_ceiling=32,
        sources=_MemorySources(content),
    )
    if expected is None:
        assert isinstance(result, ValidationFailure)
        assert _failure_kind(result) == "SCHEMA_FAILURE"
        assert result.step == 7
    else:
        assert not isinstance(result, ValidationFailure), result
        assert result.provenance_ledger[0].text == expected


@pytest.mark.parametrize(
    "raw",
    [
        "  \n" + _json(_base_document()),
        "\n```json\n" + _json(_base_document()) + "\n```\n",
        "```json" + _json(_base_document()) + "```",
    ],
)
def test_validator_strips_only_the_specified_json_fence(raw: str) -> None:
    """Design validation step 1: whitespace and one ```json fence are accepted."""
    unfenced = _validate(_json(_base_document()))
    fenced = _validate(raw)
    assert not isinstance(unfenced, ValidationFailure), unfenced
    assert not isinstance(fenced, ValidationFailure), fenced
    assert fenced == unfenced


@pytest.mark.parametrize("raw", ["```" + _json(_base_document()) + "```", "```JSON\n{}\n```"])
def test_validator_rejects_unspecified_fence_forms(raw: str) -> None:
    """Design step 1 names only the lowercase json fence form."""
    result = _validate(raw)
    assert isinstance(result, ValidationFailure)
    assert _failure_kind(result) == "PARSE_FAILURE"
    assert result.step == 1


def test_validator_discards_confidence_in_addition_to_risk_values() -> None:
    """Design step 8: LLM confidence is not a truth-bearing input."""
    document = _base_document()
    document["audit_claims"] = [
        {
            "statement": "A claim with untrusted confidence.",
            "derivation": "DIRECT_EXTRACTION",
            "cited_span_ids": [],
            "confidence": 0.01,
        }
    ]
    document["hitl_proposal"] = {
        "target_resource": "resource-a",
        "target_scope": "prod/service",
        "state_before": {"enabled": False},
        "state_after": {"enabled": True},
        "human_rationale": "Apply the requested change.",
        "risk_tier": "HIGH_CRITICAL",
        "reversible": 0.0,
    }
    result = _validate(_json(document))
    assert not isinstance(result, ValidationFailure), result
    assert result.audit_claims[0].confidence is None
    assert result.hitl_proposal.risk_tier is None
    assert result.hitl_proposal.reversible is None
    assert result.hitl_proposal.proposal_id is not None
    assert result.hitl_proposal.proposal_id.version == 4


def test_canonical_json_has_fixed_order_utf8_and_no_escaped_non_ascii() -> None:
    """Req 1.21-1.22 and canonical serialization rules."""
    document = _base_document(headline="alpha café δelta 路径 verified result supports the claim today clearly")
    original = csp_from_json(_json(document).encode("utf-8"))
    encoded = csp_to_json(original)
    decoded = encoded.decode("utf-8")
    keys = list(json.loads(decoded).keys())
    assert keys == [
        "epistemic_summary",
        "spoken_projection",
        "csp_version",
        "message_id",
        "provenance_ledger",
        "audit_claims",
    ]
    assert "café" in decoded
    assert "δelta" in decoded
    assert "\\u00e9" not in decoded
    assert "\\u03b4" not in decoded
    assert b"\xc3\xa9" in encoded
    assert csp_to_json(original) == encoded
    assert csp_from_json(encoded) == original


def test_model_defaults_and_required_absence_follow_data_models() -> None:
    """Design data models: exact optional defaults are observable at parse time."""
    minimal = csp_from_json(_json(_base_document()).encode("utf-8"))
    assert minimal.visual_topology is None
    assert minimal.comparative_matrix is None
    assert minimal.hitl_proposal is None
    assert minimal.glossary is None
    assert minimal.system_error is None
    assert minimal.provenance_ledger == []
    assert minimal.audit_claims == []

    expanded = _base_document()
    expanded["provenance_ledger"] = [
        {"span_id": "s", "source_title": "source-a", "byte_start": 0, "byte_end": 1}
    ]
    expanded["audit_claims"] = [
        {"statement": "claim", "derivation": "DIRECT_EXTRACTION", "cited_span_ids": []}
    ]
    expanded["visual_topology"] = {
        "topology_kind": "CAUSAL_CHAIN",
        "nodes": [
            {
                "id": "n",
                "status": "NOMINAL",
                "criticality_weight": 0.0,
                "epistemic_type": "DIRECT_EXTRACTION",
                "provenance_span_ids": [],
            }
        ],
        "edges": [{"source": "n", "target": "n"}],
    }
    expanded["comparative_matrix"] = {
        "entities": [{"entity_id": "e", "label": "E"}],
        "attributes": [{"attribute_id": "a", "label": "A", "priority_rank": 1}],
        "cells": [{"entity_id": "e", "attribute_id": "a", "value": None}],
    }
    expanded["hitl_proposal"] = {
        "target_resource": "resource-a",
        "target_scope": "prod/service",
        "state_before": {},
        "state_after": {},
        "human_rationale": "r",
    }
    parsed = csp_from_json(_json(expanded).encode("utf-8"))
    assert parsed.provenance_ledger[0].text is None
    assert parsed.provenance_ledger[0].valid_from is None
    assert parsed.provenance_ledger[0].valid_to is None
    assert parsed.audit_claims[0].confidence is None
    assert parsed.visual_topology.nodes[0].label is None
    assert parsed.visual_topology.nodes[0].concept_key is None
    assert parsed.visual_topology.edges[0].weight == 1.0
    assert getattr(parsed.visual_topology.edges[0].kind, "value", parsed.visual_topology.edges[0].kind) == "DEFAULT"
    assert parsed.comparative_matrix.entities[0].is_anomalous is False
    assert parsed.comparative_matrix.cells[0].provenance_span_ids == []
    assert parsed.hitl_proposal.proposal_id is None
    assert parsed.hitl_proposal.risk_tier is None
    assert parsed.hitl_proposal.reversible is None

    for required in ("csp_version", "message_id", "epistemic_summary", "spoken_projection", "provenance_ledger", "audit_claims"):
        missing = _base_document()
        del missing[required]
        with pytest.raises(ValidationError):
            csp_from_json(_json(missing).encode("utf-8"))


@pytest.mark.parametrize(
    ("raw", "kind", "step"),
    [
        ("not JSON", "PARSE_FAILURE", 1),
        (_json(_base_document(version="2.0.0")), "VERSION_MISMATCH", 2),
        (_json({"csp_version": "1.0.0"}), "SCHEMA_FAILURE", 3),
        (_json({**_base_document(), "visual_topology": {"topology_kind": "CAUSAL_CHAIN", "nodes": [{"id": "n", "status": "NOMINAL", "criticality_weight": 0, "epistemic_type": "DIRECT_EXTRACTION", "provenance_span_ids": []}, {"id": "n", "status": "WARNING", "criticality_weight": 1, "epistemic_type": "DIRECT_EXTRACTION", "provenance_span_ids": []}], "edges": []}}), "SCHEMA_FAILURE", 4),
    ],
)
def test_validator_early_failure_kind_and_step(raw: str, kind: str, step: int) -> None:
    """Design validation order: the first failing step controls the result."""
    result = _validate(raw)
    assert isinstance(result, ValidationFailure)
    assert _failure_kind(result) == kind
    assert result.step == step


def test_validator_reports_each_later_failure_step() -> None:
    """Design validation steps 5-7: temporal, headline, and source failures."""
    temporal = _source_document(0, 5)
    temporal["provenance_ledger"][0].update(
        {"valid_from": "2024-01-02T00:00:00Z", "valid_to": "2024-01-01T00:00:00Z"}
    )
    too_short = _base_document(headline="one two three four five six seven eight nine ten eleven")
    missing_source = _source_document(0, 5)
    cases = [(_json(temporal), 5), (_json(too_short), 6), (_json(missing_source), 7)]
    for raw, step in cases:
        result = _validate(raw)
        assert isinstance(result, ValidationFailure)
        assert _failure_kind(result) == "SCHEMA_FAILURE"
        assert result.step == step


def _golden_events(raw: str) -> list[Any]:
    scanner = CspStreamScanner()
    return scanner.feed(raw) + scanner.finish()


def test_scanner_golden_sequence_and_raw_top_level_values() -> None:
    """Design scanner contract: draft, raw field completions, then document end."""
    raw = (
        '{"epistemic_summary":{"earcon_cue":"CHIME_VERIFIED",'
        '"dominant_derivation":"DIRECT_EXTRACTION",'
        '"has_unresolved_conflict":false},'
        '"items":[{"text":"a\\\"b"},[1,2,true]],'
        '"label":"café"}'
    )
    events = _golden_events(raw)
    assert [getattr(event.kind, "value", event.kind) for event in events] == [
        "DRAFT_EARCON",
        "FIELD_COMPLETE",
        "FIELD_COMPLETE",
        "FIELD_COMPLETE",
        "DOCUMENT_COMPLETE",
    ]
    assert [(event.key, event.raw) for event in events if getattr(event.kind, "value", event.kind) == "FIELD_COMPLETE"] == [
        (
            "epistemic_summary",
            '{"earcon_cue":"CHIME_VERIFIED","dominant_derivation":"DIRECT_EXTRACTION","has_unresolved_conflict":false}',
        ),
        ("items", '[{"text":"a\\\"b"},[1,2,true]]'),
        ("label", '"café"'),
    ]


def test_scanner_golden_empty_nested_and_multiple_field_documents() -> None:
    """Design scanner: nested objects/arrays are one raw top-level value."""
    for raw, expected_keys in [
        ('{"a":{},"b":[]}', ["a", "b"]),
        ('{"a":{"x":[{"y":"\\\\"}]},"b":null,"c":123}', ["a", "b", "c"]),
    ]:
        events = _golden_events(raw)
        assert [
            event.key
            for event in events
            if getattr(event.kind, "value", event.kind) == "FIELD_COMPLETE"
        ] == expected_keys
        assert sum(getattr(event.kind, "value", event.kind) == "DOCUMENT_COMPLETE" for event in events) == 1

    empty_events = _golden_events("")
    assert [getattr(event.kind, "value", event.kind) for event in empty_events] == ["SCAN_ERROR"]


def test_scanner_reports_malformed_tokens_and_post_root_garbage() -> None:
    """Design scanner: structural errors are SCAN_ERROR/PARSE_FAILURE events."""
    malformed = [
        '{"a":}',
        '{"a":"unterminated}',
        '{"a":[1,}',
        '{"a":1,}',
    ]
    for raw in malformed:
        events = _golden_events(raw)
        kinds = [getattr(event.kind, "value", event.kind) for event in events]
        assert "SCAN_ERROR" in kinds
        assert "DOCUMENT_COMPLETE" not in kinds

    trailing = CspStreamScanner()
    events = trailing.feed("{}") + trailing.feed(" \n") + trailing.finish()
    assert [getattr(event.kind, "value", event.kind) for event in events] == ["DOCUMENT_COMPLETE"]

    garbage = CspStreamScanner()
    events = garbage.feed("{}x") + garbage.finish()
    assert any(getattr(event.kind, "value", event.kind) == "SCAN_ERROR" for event in events)


@pytest.mark.parametrize(
    "raw",
    [
        '{"epistemic_summary":{"earcon_cue":"CHIME_VERIFIED"}}',
        '{"epistemic_summary":{"earcon_cue":"TONE_INFERRED"}}',
        '{"epistemic_summary":{"earcon_cue":"TONE_SPECULATIVE"}}',
        '{"epistemic_summary":{"earcon_cue":"ALERT_CONFLICT"}}',
        '{"epistemic_summary":{"earcon_cue":"PROMPT_HITL"}}',
    ],
)
def test_scanner_draft_table_accepts_each_earcon_name(raw: str) -> None:
    """Req 2.6-2.7: every valid first earcon value gets one draft event."""
    events = _golden_events(raw)
    assert sum(getattr(event.kind, "value", event.kind) == "DRAFT_EARCON" for event in events) == 1


@pytest.mark.parametrize(
    "raw",
    [
        '{"epistemic_summary":{"earcon_cue":null}}',
        '{"epistemic_summary":{"earcon_cue":1}}',
        '{"epistemic_summary":{"earcon_cue":"NOT_AN_EARCON"}}',
        '{"spoken_projection":{},"epistemic_summary":{"earcon_cue":"CHIME_VERIFIED"}}',
    ],
)
def test_scanner_suppresses_draft_for_invalid_or_wrong_first_shape(raw: str) -> None:
    """Req 2.7: invalid cue and any other first-key shape suppress the draft."""
    events = _golden_events(raw)
    assert all(getattr(event.kind, "value", event.kind) != "DRAFT_EARCON" for event in events)


def test_scanner_is_stable_at_every_character_chunk_boundary() -> None:
    """Design D-3: token-state handling remains correct for every split point."""
    raw = (
        '  ```json\n{"epistemic_summary":{"earcon_cue":"CHIME_VERIFIED",'
        '"dominant_derivation":"DIRECT_EXTRACTION","has_unresolved_conflict":false},'
        '"text":"escaped \\\" quote café", "array":[true, {"n": 2}]}\n```'
    )
    expected = [_event_signature(event) for event in _golden_events(raw)]
    for split in range(1, len(raw)):
        scanner = CspStreamScanner()
        actual = [_event_signature(event) for event in scanner.feed(raw[:split])]
        actual.extend(_event_signature(event) for event in scanner.feed(raw[split:]))
        actual.extend(_event_signature(event) for event in scanner.finish())
        assert actual == expected


@pytest.mark.parametrize("arousal, expected", [(0.0, 32), (0.55, 32), (0.550001, 32), (0.775, 22), (1.0, 12)])
def test_headline_ceiling_all_specified_arousal_thresholds(arousal: float, expected: int) -> None:
    """Req 10.2-10.3: threshold, midpoint, and endpoint ceilings are exact."""
    affect = AffectEstimate(
        arousal_phys=arousal,
        frustration_ui=0.0,
        urgency_task=0.0,
        fatigue_cog=0.0,
        confidence=1.0,
        updated_at=0,
    )
    assert headline_ceiling(affect) == expected


@pytest.mark.parametrize("count, accepted", [(11, False), (12, True), (32, True), (33, False)])
def test_headline_word_and_duration_boundaries_are_explicit(count: int, accepted: bool) -> None:
    """Req 1.7 and 10.1: exact word limits remain the acceptance boundary."""
    result = _validate(_json(_base_document(headline=" ".join(["word"] * count))))
    assert isinstance(result, ValidationFailure) is (not accepted)
    if not accepted:
        assert _failure_kind(result) == "SCHEMA_FAILURE"
        assert result.step == 6


@pytest.mark.parametrize("topology_kind", [
    "CAUSAL_CHAIN", "SYSTEM_ARCHITECTURE", "STATE_DIFF", "DEPENDENCY_GRAPH", "TEMPORAL_TIMELINE"
])
def test_topology_kinds_and_node_edge_boundaries_accept(topology_kind: str) -> None:
    """Req 1.8 and design models: enum and inclusive numeric boundaries."""
    document = _base_document()
    document["visual_topology"] = {
        "topology_kind": topology_kind,
        "nodes": [
            {"id": "low", "status": "NOMINAL", "criticality_weight": 0.0, "epistemic_type": "DIRECT_EXTRACTION", "provenance_span_ids": []},
            {"id": "high", "status": "CRITICAL", "criticality_weight": 1.0, "epistemic_type": "CONFLICT_DETECTED", "provenance_span_ids": []},
        ],
        "edges": [
            {"source": "low", "target": "high", "weight": 0.0},
            {"source": "high", "target": "low", "weight": 1.0},
        ],
    }
    result = _validate(_json(document))
    assert not isinstance(result, ValidationFailure), result


@pytest.mark.parametrize(
    ("path", "replacement"),
    [
        (("visual_topology", "nodes", 0, "criticality_weight"), -0.01),
        (("visual_topology", "nodes", 0, "criticality_weight"), 1.01),
        (("visual_topology", "edges", 0, "weight"), -0.01),
        (("visual_topology", "edges", 0, "weight"), 1.01),
    ],
)
def test_topology_numeric_boundaries_reject(path: tuple[Any, ...], replacement: float) -> None:
    """Req 1.8: node weights and edge weights are closed [0, 1] intervals."""
    document = _base_document()
    document["visual_topology"] = {
        "topology_kind": "CAUSAL_CHAIN",
        "nodes": [{"id": "n", "status": "NOMINAL", "criticality_weight": 0.5, "epistemic_type": "DIRECT_EXTRACTION", "provenance_span_ids": []}],
        "edges": [{"source": "n", "target": "n"}],
    }
    target: Any = document
    for part in path[:-1]:
        target = target[part]
    target[path[-1]] = replacement
    result = _validate(_json(document))
    assert isinstance(result, ValidationFailure)
    assert _failure_kind(result) == "SCHEMA_FAILURE"


@pytest.mark.parametrize("priority", [1, 2, 100])
def test_matrix_positive_unique_priority_boundary_accepts(priority: int) -> None:
    """Req 1.9: priority_rank is a positive integer and unique within a matrix."""
    document = _base_document()
    document["comparative_matrix"] = {
        "entities": [{"entity_id": "e", "label": "E"}],
        "attributes": [{"attribute_id": "a", "label": "A", "priority_rank": priority}],
        "cells": [],
    }
    result = _validate(_json(document))
    assert not isinstance(result, ValidationFailure), result


@pytest.mark.parametrize("scope", ["prod", "prod/service", "a/b/c", "a-b/_x"])
def test_hitl_scope_grammar_accepts_valid_boundaries(scope: str) -> None:
    """Design HitlProposal model: non-empty slash-separated scopes are valid."""
    document = _base_document()
    document["hitl_proposal"] = {
        "target_resource": "resource-a",
        "target_scope": scope,
        "state_before": None,
        "state_after": {"enabled": True},
        "human_rationale": "r",
    }
    result = _validate(_json(document))
    assert not isinstance(result, ValidationFailure), result


@pytest.mark.parametrize("scope", ["", "/prod", "prod/", "prod//service", "prod/../service", "../service"])
def test_hitl_scope_grammar_rejects_invalid_boundaries(scope: str) -> None:
    """Design HitlProposal model: parent traversal and empty path segments fail."""
    document = _base_document()
    document["hitl_proposal"] = {
        "target_resource": "resource-a",
        "target_scope": scope,
        "state_before": {},
        "state_after": {},
        "human_rationale": "r",
    }
    result = _validate(_json(document))
    assert isinstance(result, ValidationFailure)
    assert _failure_kind(result) == "SCHEMA_FAILURE"


@pytest.mark.parametrize("missing", ["target_resource", "target_scope", "state_before", "state_after", "human_rationale"])
def test_hitl_required_fields_each_reject_when_absent(missing: str) -> None:
    """Req 1.15: every HITL proposal field named by the requirement is required."""
    document = _base_document()
    document["hitl_proposal"] = {
        "target_resource": "resource-a",
        "target_scope": "prod/service",
        "state_before": {},
        "state_after": {},
        "human_rationale": "r",
    }
    del document["hitl_proposal"][missing]
    result = _validate(_json(document))
    assert isinstance(result, ValidationFailure)
    assert _failure_kind(result) == "SCHEMA_FAILURE"


def test_provenance_duplicate_span_ids_reject() -> None:
    """Req 1.10 and 1.14: span identity and citation integrity are enforced."""
    document = _source_document(0, 5)
    document["provenance_ledger"].append(
        {"span_id": "span-a", "source_title": "source-a", "byte_start": 0, "byte_end": 1}
    )
    result = _validate(_json(document))
    assert isinstance(result, ValidationFailure)
    assert _failure_kind(result) == "SCHEMA_FAILURE"


@pytest.mark.parametrize("status", ["NOMINAL", "WARNING", "CRITICAL", "CONFLICT"])
def test_topology_node_status_enum_accepts_every_defined_value(status: str) -> None:
    """Req 1.8: every NodeStatus value is accepted."""
    document = _base_document()
    document["visual_topology"] = {
        "topology_kind": "CAUSAL_CHAIN",
        "nodes": [{"id": "n", "status": status, "criticality_weight": 0.5, "epistemic_type": "DIRECT_EXTRACTION", "provenance_span_ids": []}],
        "edges": [],
    }
    result = _validate(_json(document))
    assert not isinstance(result, ValidationFailure), result


def test_topology_unknown_status_and_invalid_node_ids_reject() -> None:
    """Req 1.8 and design Id model: enum and identifier constraints are enforced."""
    for replacement in ("UNKNOWN", ""):
        document = _base_document()
        document["visual_topology"] = {
            "topology_kind": "CAUSAL_CHAIN",
            "nodes": [{"id": replacement, "status": "NOMINAL", "criticality_weight": 0.5, "epistemic_type": "DIRECT_EXTRACTION", "provenance_span_ids": []}],
            "edges": [],
        }
        if replacement == "UNKNOWN":
            document["visual_topology"]["nodes"][0]["status"] = replacement
        result = _validate(_json(document))
        assert isinstance(result, ValidationFailure)
        assert _failure_kind(result) == "SCHEMA_FAILURE"


@pytest.mark.parametrize("length", [1, 300])
def test_hitl_string_minimum_and_maximum_boundaries_accept(length: int) -> None:
    """Design HitlProposal model: target and rationale limits are inclusive."""
    document = _base_document()
    document["hitl_proposal"] = {
        "target_resource": "r" if length == 1 else "r" * 300,
        "target_scope": "prod/service",
        "state_before": {},
        "state_after": {},
        "human_rationale": "r" if length == 1 else "r" * 2000,
    }
    result = _validate(_json(document))
    assert not isinstance(result, ValidationFailure), result


@pytest.mark.parametrize("field", ["target_resource", "human_rationale"])
def test_hitl_string_minimums_reject_empty_values(field: str) -> None:
    """Design HitlProposal model: target_resource and human_rationale are non-empty."""
    document = _base_document()
    document["hitl_proposal"] = {
        "target_resource": "resource-a",
        "target_scope": "prod/service",
        "state_before": {},
        "state_after": {},
        "human_rationale": "r",
    }
    document["hitl_proposal"][field] = ""
    result = _validate(_json(document))
    assert isinstance(result, ValidationFailure)
    assert _failure_kind(result) == "SCHEMA_FAILURE"
