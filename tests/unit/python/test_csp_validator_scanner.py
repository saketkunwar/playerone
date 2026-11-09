"""Unit tests for capme.csp beyond the locked harness (task 6.2)."""
from __future__ import annotations

import json
import uuid
from typing import Any

import pytest

from capme.csp import validator
from capme.csp.earcon_rule import verified_cue
from capme.csp.errors import Step, ValidationFailure
from capme.csp.models import CSP, Earcon, EpistemicDerivation, RiskTier, SystemErrorKind
from capme.csp.stream_scanner import CspStreamScanner
from capme.csp.validator import (
    csp_from_json,
    csp_to_json,
    make_system_error,
    validate_csp,
    validate_field,
)

MID = uuid.UUID("6f4a2e38-5f03-4e7f-8f1c-92a8c04b5510")
HEADLINE = " ".join(["word"] * 14)


class Sources:
    def __init__(self, content: bytes = b"Hello") -> None:
        self.content = content

    def resolve(self, source_title: str) -> Any:
        return type("R", (), {"source_id": "s"})() if source_title == "t" else None

    def read_bytes(self, source_id: str, start: int, end: int) -> bytes:
        return self.content[start:end]

    def length(self, source_id: str) -> int:
        return len(self.content)


def doc(**extra: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "epistemic_summary": {
            "earcon_cue": "CHIME_VERIFIED",
            "dominant_derivation": "DIRECT_EXTRACTION",
            "has_unresolved_conflict": False,
        },
        "spoken_projection": {"bluf_headline": HEADLINE, "voice_options_prompt": "", "grammar_triggers": []},
        "csp_version": "1.0.0",
        "message_id": str(MID),
        "provenance_ledger": [],
        "audit_claims": [],
    }
    base.update(extra)
    return base


def run(document: Any, raw: str | None = None, ceiling: int = 32, sources: Any = None) -> CSP | ValidationFailure:
    text = json.dumps(document) if raw is None else raw
    return validate_csp(text, expected_message_id=MID, headline_ceiling=ceiling, sources=sources or Sources())


def failure(result: CSP | ValidationFailure, kind: str, step: Step) -> ValidationFailure:
    assert isinstance(result, ValidationFailure), result
    assert result.kind == kind
    assert result.step == step
    return result


def span(**kw: Any) -> dict[str, Any]:
    return {"span_id": "a", "source_title": "t", "byte_start": 0, "byte_end": 5, **kw}


def test_fenced_json_is_accepted() -> None:
    assert isinstance(run(None, raw="  ```json\n" + json.dumps(doc()) + "\n```\n"), CSP)


def test_unfenced_garbage_and_nan_are_parse_failures() -> None:
    failure(run(None, raw="```json\nnope\n```"), "PARSE_FAILURE", Step.PARSE)
    failure(run(None, raw='{"x": NaN}'), "PARSE_FAILURE", Step.PARSE)


def test_step_numbers_follow_the_design_order() -> None:
    failure(run(doc(csp_version="2.0.0")), "VERSION_MISMATCH", Step.VERSION)
    failure(run(doc(csp_version=1)), "VERSION_MISMATCH", Step.VERSION)
    failure(run([1]), "SCHEMA_FAILURE", Step.STRUCTURE)
    failure(run(doc(provenance_ledger=[span(), span()])), "SCHEMA_FAILURE", Step.REFERENCES)


def test_message_id_must_be_the_turn_id() -> None:
    failure(run(doc(message_id=str(uuid.uuid4()))), "SCHEMA_FAILURE", Step.STRUCTURE)


def test_llm_supplied_system_error_is_rejected() -> None:
    failure(
        run(doc(system_error={"kind": "PARSE_FAILURE", "reason": "x"})), "SCHEMA_FAILURE", Step.STRUCTURE
    )


def test_null_summary_fields_are_rejected_outside_system_error() -> None:
    document = doc()
    document["epistemic_summary"]["earcon_cue"] = None
    failure(run(document), "SCHEMA_FAILURE", Step.STRUCTURE)


def test_reason_is_redacted_and_capped() -> None:
    result = failure(run(None, raw="Bearer abcdefghijklmnop " + "x" * 600), "PARSE_FAILURE", Step.PARSE)
    assert "abcdefghijklmnop" not in result.reason
    assert len(result.reason) <= 500
    assert len(make_system_error(SystemErrorKind.PARSE_FAILURE, "y" * 900).system_error.reason) == 500  # type: ignore[union-attr]


def test_validity_interval_must_be_ordered() -> None:
    ok = span(valid_from="2024-01-01T00:00:00Z", valid_to="2024-01-02T00:00:00Z")
    assert isinstance(run(doc(provenance_ledger=[ok])), CSP)
    bad = span(valid_from="2024-01-02T00:00:00Z", valid_to="2024-01-02T00:00:00Z")
    failure(run(doc(provenance_ledger=[bad])), "SCHEMA_FAILURE", Step.INTERVALS)
    assert isinstance(run(doc(provenance_ledger=[span(valid_from="2024-01-02T00:00:00Z")])), CSP)


def test_span_offsets_must_be_ordered_and_within_the_source() -> None:
    for start, end in ((5, 5), (4, 3), (0, 6)):
        failure(run(doc(provenance_ledger=[span(byte_start=start, byte_end=end)])), "SCHEMA_FAILURE", Step.PROVENANCE)
    failure(run(doc(provenance_ledger=[span(byte_start=-1)])), "SCHEMA_FAILURE", Step.STRUCTURE)
    assert isinstance(run(doc(provenance_ledger=[span(byte_start=4, byte_end=5)])), CSP)


def test_a_source_store_that_raises_is_unavailable() -> None:
    failure(run(doc(provenance_ledger=[span()]), sources=object()), "SCHEMA_FAILURE", Step.PROVENANCE)


def test_duration_clause_uses_the_speaking_rate(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(validator, "KOKORO_WPM", 100)  # 26 words take 15.6 s
    assert isinstance(run(doc()), CSP)  # 14 words take 8.4 s
    long_headline = doc()
    long_headline["spoken_projection"]["bluf_headline"] = " ".join(["w"] * 26)  # 15.6 s
    failure(run(long_headline), "SCHEMA_FAILURE", Step.HEADLINE)


def test_headline_ceiling_argument_is_used() -> None:
    assert isinstance(run(doc(), ceiling=14), CSP)
    failure(run(doc(), ceiling=13), "SCHEMA_FAILURE", Step.HEADLINE)


def test_references_checks() -> None:
    node = {
        "id": "n", "status": "NOMINAL", "criticality_weight": 0.1,
        "epistemic_type": "DIRECT_EXTRACTION", "provenance_span_ids": [],
    }
    ok = {"topology_kind": "STATE_DIFF", "nodes": [node], "edges": [{"source": "n", "target": "n"}]}
    assert isinstance(run(doc(visual_topology=ok)), CSP)
    bad = {**ok, "edges": [{"source": "x", "target": "n"}]}
    failure(run(doc(visual_topology=bad)), "SCHEMA_FAILURE", Step.REFERENCES)
    failure(run(doc(visual_topology={**ok, "nodes": [node, node]})), "SCHEMA_FAILURE", Step.REFERENCES)
    triggers = [{"phrase": "p", "mapped_action_id": f"a{i % 3}"} for i in range(6)]
    projection = {"bluf_headline": HEADLINE, "voice_options_prompt": "", "grammar_triggers": triggers}
    assert isinstance(run(doc(spoken_projection=projection)), CSP)
    triggers.append({"phrase": "p", "mapped_action_id": "a3"})
    failure(run(doc(spoken_projection=projection)), "SCHEMA_FAILURE", Step.REFERENCES)


def test_splice_checks() -> None:
    ledger = doc(provenance_ledger=[span()])
    result = run(ledger, sources=Sources(b"Hello world"))
    assert isinstance(result, CSP) and result.provenance_ledger[0].text == "Hello"
    failure(run(ledger, sources=Sources(b"Hell")), "SCHEMA_FAILURE", Step.PROVENANCE)
    failure(run(doc(provenance_ledger=[span(source_title="other")])), "SCHEMA_FAILURE", Step.PROVENANCE)
    failure(run(ledger, sources=Sources(b"\xe2\x82\xff\xff\xff")), "SCHEMA_FAILURE", Step.PROVENANCE)
    exact = run(ledger, sources=Sources(b"Hello"))
    assert isinstance(exact, CSP)


def test_llm_confidence_and_risk_are_discarded() -> None:
    claim = {"statement": "s", "derivation": "DIRECT_EXTRACTION", "cited_span_ids": [], "confidence": 0.9}
    result = run(doc(audit_claims=[claim]))
    assert isinstance(result, CSP) and result.audit_claims[0].confidence is None


def test_validate_field_parse_and_unknown() -> None:
    parse = validate_field("csp_version", "{not json")
    assert isinstance(parse, ValidationFailure) and parse.kind == "PARSE_FAILURE"
    assert validate_field("csp_version", "NaN") is not None
    unknown = validate_field("system_error", "null")
    assert isinstance(unknown, ValidationFailure) and unknown.kind == "SCHEMA_FAILURE"
    assert validate_field("message_id", json.dumps(str(MID))) is None
    assert validate_field("message_id", json.dumps(str(uuid.UUID(int=1)))) is not None


def test_canonical_json_omits_absent_optional_fields_and_keeps_order() -> None:
    result = run(doc(glossary=[{"concept_key": "k", "definition": "d"}]))
    assert isinstance(result, CSP)
    keys = list(json.loads(csp_to_json(result)))
    assert keys == [
        "epistemic_summary", "spoken_projection", "csp_version", "message_id",
        "provenance_ledger", "audit_claims", "glossary",
    ]
    assert b"visual_topology" not in csp_to_json(result)


def test_non_ascii_is_not_escaped() -> None:
    result = run(doc(glossary=[{"concept_key": "k", "definition": "é路"}]))
    assert isinstance(result, CSP)
    assert "é路".encode() in csp_to_json(result)


def test_datetimes_round_trip_in_utc_milliseconds() -> None:
    result = run(doc(provenance_ledger=[span(valid_from="2024-05-01T10:00:00.123456+02:00")]), sources=Sources())
    assert isinstance(result, CSP)
    first = csp_to_json(result)
    assert b'"valid_from":"2024-05-01T08:00:00.123Z"' in first
    assert csp_to_json(csp_from_json(first)) == first


def test_risk_tier_is_serialized_by_name_and_bad_names_fail() -> None:
    proposal = {
        "target_resource": "r", "target_scope": "a/b", "state_before": 1, "state_after": 2,
        "human_rationale": "h", "risk_tier": "HIGH_CRITICAL", "reversible": 0.25,
    }
    parsed = csp_from_json(json.dumps(doc(hitl_proposal=proposal)).encode())
    assert parsed.hitl_proposal is not None and parsed.hitl_proposal.risk_tier is RiskTier.HIGH_CRITICAL
    assert b'"risk_tier":"HIGH_CRITICAL"' in csp_to_json(parsed)
    failure(run(doc(hitl_proposal={**proposal, "risk_tier": "SEVERE"})), "SCHEMA_FAILURE", Step.STRUCTURE)


def test_target_scope_rejects_parent_segments() -> None:
    base = {"target_resource": "r", "state_before": 1, "state_after": 2, "human_rationale": "h"}
    for scope in ("a/..", "../a", "a//b", "/a", ""):
        failure(run(doc(hitl_proposal={**base, "target_scope": scope})), "SCHEMA_FAILURE", Step.STRUCTURE)
    assert isinstance(run(doc(hitl_proposal={**base, "target_scope": "a..b/c"})), CSP)


def _with(csp: CSP, **update: Any) -> CSP:
    return csp.model_copy(update=update)


def test_verified_cue_rules() -> None:
    base = run(doc())
    assert isinstance(base, CSP)
    assert verified_cue(base) is Earcon.CHIME_VERIFIED
    expected = {
        "MULTI_HOP_INFERENCE": Earcon.TONE_INFERRED,
        "SPECULATIVE_EXTRAPOLATION": Earcon.TONE_SPECULATIVE,
        "CONFLICT_DETECTED": Earcon.ALERT_CONFLICT,
    }
    for name, cue in expected.items():
        summary = base.epistemic_summary.model_copy(update={"dominant_derivation": EpistemicDerivation(name)})
        assert verified_cue(_with(base, epistemic_summary=summary)) is cue

    proposal_doc = {"target_resource": "r", "target_scope": "a", "state_before": 1, "state_after": 2, "human_rationale": "h"}
    with_proposal = run(doc(hitl_proposal=proposal_doc))
    assert isinstance(with_proposal, CSP) and with_proposal.hitl_proposal is not None
    for tier, cue in ((None, Earcon.CHIME_VERIFIED), (RiskTier.NONE, Earcon.CHIME_VERIFIED),
                      (RiskTier.LOW, Earcon.PROMPT_HITL), (RiskTier.MEDIUM, Earcon.PROMPT_HITL),
                      (RiskTier.HIGH_CRITICAL, Earcon.PROMPT_HITL)):
        proposal = with_proposal.hitl_proposal.model_copy(update={"risk_tier": tier})
        assert verified_cue(_with(with_proposal, hitl_proposal=proposal)) is cue

    proposal = with_proposal.hitl_proposal.model_copy(update={"risk_tier": RiskTier.LOW})
    conflicted = base.epistemic_summary.model_copy(update={"has_unresolved_conflict": True})
    assert verified_cue(_with(with_proposal, hitl_proposal=proposal, epistemic_summary=conflicted)) is Earcon.ALERT_CONFLICT
    dominant = base.epistemic_summary.model_copy(update={"dominant_derivation": EpistemicDerivation.CONFLICT_DETECTED})
    assert verified_cue(_with(with_proposal, hitl_proposal=proposal, epistemic_summary=dominant)) is Earcon.ALERT_CONFLICT


def scan(*chunks: str) -> list[tuple[str, str | None, str | None]]:
    scanner = CspStreamScanner()
    events = [e for c in chunks for e in scanner.feed(c)] + scanner.finish()
    return [(e.kind, e.key, e.raw) for e in events]


def test_scanner_emits_each_field_with_raw_text_before_the_document() -> None:
    text = json.dumps(doc(), separators=(",", ":"))
    events = scan(text)
    assert [e[0] for e in events] == [
        "DRAFT_EARCON", "FIELD_COMPLETE", "FIELD_COMPLETE", "FIELD_COMPLETE", "FIELD_COMPLETE",
        "FIELD_COMPLETE", "FIELD_COMPLETE", "DOCUMENT_COMPLETE",
    ]
    assert events[0] == ("DRAFT_EARCON", "earcon_cue", "CHIME_VERIFIED")
    expected = {k: json.dumps(v, separators=(",", ":")) for k, v in doc().items()}
    assert {k: r for kind, k, r in events if kind == "FIELD_COMPLETE"} == expected
    assert [k for kind, k, _ in events if kind == "FIELD_COMPLETE"] == list(doc())


def test_scanner_draft_arrives_before_the_summary_closes() -> None:
    scanner = CspStreamScanner()
    events = scanner.feed('```json\n{"epistemic_summary": {"earcon_cue": "ALERT_CONFLICT"')
    assert [(e.kind, e.raw) for e in events] == [("DRAFT_EARCON", "ALERT_CONFLICT")]


def test_scanner_draft_guards() -> None:
    cases = [
        '{"spoken_projection":{"a":"b"},"epistemic_summary":{"earcon_cue":"CHIME_VERIFIED"}}',
        '{"epistemic_summary":{"x":{"y":"z"},"earcon_cue":"CHIME_VERIFIED"}}',
        '{"epistemic_summary":{"earcon_cue":5,"other":"CHIME_VERIFIED"}}',
        '{"epistemic_summary":{"earcon_cue":"NOPE"}}',
        '{"epistemic_summary":"CHIME_VERIFIED"}',
        '{"epistemic_summary":{"earcon_cue":"\\u0043HIME_\\q"}}',
    ]
    for case in cases:
        assert all(kind != "DRAFT_EARCON" for kind, _, _ in scan(case)), case
    assert scan('{"epistemic_summary":{"earcon_cue":"\\u0043HIME_VERIFIED"}}')[0] == (
        "DRAFT_EARCON", "earcon_cue", "CHIME_VERIFIED")


def test_scanner_errors() -> None:
    assert scan('hello {"a":1}')[0][0] == "SCAN_ERROR"
    assert scan('{"a":[1}')[0][0] == "SCAN_ERROR"
    assert scan('{"a":1]')[0][0] == "SCAN_ERROR"
    assert scan("") == [("SCAN_ERROR", None, "incomplete document")]
    assert scan('{"a":1}') [-1] == ("DOCUMENT_COMPLETE", None, None)


def test_scanner_allows_only_whitespace_and_a_fence_after_the_document() -> None:
    assert [e[0] for e in scan('{"a":1} \n```\n')] == ["FIELD_COMPLETE", "DOCUMENT_COMPLETE"]
    assert [e[0] for e in scan('{"a":1}', " ", "``", "`")] == ["FIELD_COMPLETE", "DOCUMENT_COMPLETE"]
    assert scan('{"a":1} trailing')[-1] == ("SCAN_ERROR", None, "text after the JSON object")
    assert scan('{"a":1}``')[-1][0] == "SCAN_ERROR"
    assert scan('{"a":1}````')[-1][0] == "SCAN_ERROR"


def test_scanner_ignores_input_after_an_error() -> None:
    assert [e[0] for e in scan('x{', '{"a":1}')] == ["SCAN_ERROR"]


def test_scanner_reports_structural_errors() -> None:
    for text in ('{"a":}', '{"a":1,}', '{,}', '{"a" 1}', '{1:2}', '{"a":[1,}', '{"\\q":1}'):
        kinds = [e[0] for e in scan(text)]
        assert "SCAN_ERROR" in kinds and "DOCUMENT_COMPLETE" not in kinds, text
    assert [e[0] for e in scan("{ }")] == ["DOCUMENT_COMPLETE"]
    assert scan('{"a\\u0062":1}')[0] == ("FIELD_COMPLETE", "ab", "1")


def test_scanner_handles_escapes_and_brackets_inside_strings() -> None:
    text = '{"a":"q\\"}]{","b":[{"c":"\\\\"}],"d":true}'
    events = scan(text)
    assert [(k, r) for kind, k, r in events if kind == "FIELD_COMPLETE"] == [
        ("a", '"q\\"}]{"'), ("b", '[{"c":"\\\\"}]'), ("d", "true")]
