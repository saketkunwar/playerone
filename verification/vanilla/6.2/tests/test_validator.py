"""validate_csp: one test group per validation step (Req 1.1-1.19, 10.1-10.3, 12.3)."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any
from uuid import UUID, uuid4

import pytest
from helpers import (
    HEADLINE_15,
    MESSAGE_ID,
    ExplodingSources,
    FakeSources,
    clone,
    dump,
    make_doc,
    make_full_doc,
    words,
)

from capme.csp.errors import Step, ValidationFailure
from capme.csp.models import CSP, SystemErrorKind
from capme.csp.validator import validate_csp

PARSE = SystemErrorKind.PARSE_FAILURE
SCHEMA = SystemErrorKind.SCHEMA_FAILURE
VERSION = SystemErrorKind.VERSION_MISMATCH


def run(
    raw: Any,
    *,
    ceiling: int = 32,
    sources: FakeSources | None = None,
    message_id: UUID = MESSAGE_ID,
) -> CSP | ValidationFailure:
    text = raw if isinstance(raw, str) else dump(raw)
    return validate_csp(
        text,
        expected_message_id=message_id,
        headline_ceiling=ceiling,
        sources=sources if sources is not None else FakeSources(),
    )


def expect_failure(result: CSP | ValidationFailure, kind: SystemErrorKind, step: Step) -> ValidationFailure:
    assert isinstance(result, ValidationFailure), "expected a failure, got a valid CSP"
    assert result.kind == kind
    assert result.step == step
    assert 0 < len(result.reason) <= 500
    return result


# ---------------------------------------------------------------- happy path


def test_minimal_document_is_accepted() -> None:
    result = run(make_doc())
    assert isinstance(result, CSP)
    assert result.message_id == MESSAGE_ID
    assert result.csp_version == "1.0.0"
    assert result.system_error is None
    assert result.visual_topology is None
    assert result.comparative_matrix is None
    assert result.hitl_proposal is None
    assert result.glossary is None


def test_full_document_is_accepted() -> None:
    result = run(make_full_doc())
    assert isinstance(result, CSP)
    assert result.visual_topology is not None and len(result.visual_topology.nodes) == 2
    assert result.comparative_matrix is not None and len(result.comparative_matrix.cells) == 4
    assert result.hitl_proposal is not None
    assert result.glossary is not None and result.glossary[0].concept_key == "replica"


def test_accepted_csp_is_frozen() -> None:
    result = run(make_doc())
    assert isinstance(result, CSP)
    with pytest.raises(Exception):
        result.csp_version = "1.1.0"  # type: ignore[misc]


def test_empty_ledger_and_claims_are_accepted() -> None:
    result = run(make_doc(provenance_ledger=[], audit_claims=[]))
    assert isinstance(result, CSP)


def test_sources_are_not_consulted_when_ledger_is_empty() -> None:
    sources = FakeSources()
    run(make_doc(provenance_ledger=[], audit_claims=[]), sources=sources)
    assert sources.resolved == []


# ------------------------------------------------- step 1: parsing (Req 1.18)


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "not json at all",
        "{",
        '{"a": 1',
        '{"a": 1} trailing',
        "{'single': 'quotes'}",
        '{"a": NaN}',
        '{"a": Infinity}',
        '{"a": -Infinity}',
        "```",
        "``` {}",
    ],
)
def test_unparseable_input_is_parse_failure(raw: str) -> None:
    expect_failure(run(raw), PARSE, Step.PARSE)


def test_parse_failure_wins_over_everything_else() -> None:
    expect_failure(run('{"csp_version": "9.9.9",'), PARSE, Step.PARSE)


def test_fenced_json_is_accepted() -> None:
    assert isinstance(run("```json\n" + dump(make_doc()) + "\n```"), CSP)


def test_fence_without_closing_fence_is_accepted() -> None:
    assert isinstance(run("```json\n" + dump(make_doc())), CSP)


def test_fence_with_surrounding_whitespace_is_accepted() -> None:
    assert isinstance(run("\n\n  ```json\r\n" + dump(make_doc()) + "\r\n```  \n"), CSP)


def test_leading_and_trailing_whitespace_without_fence_is_accepted() -> None:
    assert isinstance(run("  \n" + dump(make_doc()) + "\n\n"), CSP)


def test_fence_with_json_text_after_closing_fence_is_parse_failure() -> None:
    expect_failure(run("```json\n" + dump(make_doc()) + "\n```\nextra"), PARSE, Step.PARSE)


def test_unfenced_json_ending_in_backticks_is_parse_failure() -> None:
    expect_failure(run(dump(make_doc()) + "```"), PARSE, Step.PARSE)


@pytest.mark.parametrize("raw", ["[]", "[1, 2]", '"text"', "42", "null", "true"])
def test_valid_json_that_is_not_an_object_is_schema_failure(raw: str) -> None:
    expect_failure(run(raw), SCHEMA, Step.STRUCTURE)


# ---------------------------------------------- step 2: version (Req 1.2, 1.3)


@pytest.mark.parametrize("version", ["1.0.0", "1.1.0", "1.0.1", "1.25.300", "1.0.0000".replace("0000", "0")])
def test_supported_versions_are_accepted(version: str) -> None:
    assert isinstance(run(make_doc(csp_version=version)), CSP)


@pytest.mark.parametrize(
    "version",
    [
        "2.0.0",
        "0.9.0",
        "0.0.0",
        "10.0.0",
        "1.0",
        "1",
        "1.0.0.0",
        "v1.0.0",
        "1.0.0-beta",
        "1.0.0+build",
        "01.0.0",
        "1.00.0",
        "1.0.00",
        "1.-1.0",
        "1.a.0",
        "",
        " 1.0.0",
        "1.0.0 ",
        "1.0.0\n",
        "latest",
        1,
        1.0,
        None,
        True,
        ["1", "0", "0"],
        {"major": 1},
    ],
)
def test_unsupported_version_is_version_mismatch(version: Any) -> None:
    expect_failure(run(make_doc(csp_version=version)), VERSION, Step.VERSION)


def test_missing_version_is_schema_failure_not_mismatch() -> None:
    doc = make_doc()
    del doc["csp_version"]
    expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


def test_version_is_checked_before_structure() -> None:
    doc = make_doc(csp_version="2.0.0")
    del doc["audit_claims"]
    expect_failure(run(doc), VERSION, Step.VERSION)


def test_version_mismatch_reason_is_set() -> None:
    result = expect_failure(run(make_doc(csp_version="3.0.0")), VERSION, Step.VERSION)
    assert "csp_version" in result.reason


# ------------------------------------------ step 3: structure (Req 1.1, 1.4-1.9)


@pytest.mark.parametrize(
    "field",
    ["csp_version", "message_id", "epistemic_summary", "spoken_projection", "provenance_ledger", "audit_claims"],
)
def test_each_required_top_level_field_is_required(field: str) -> None:
    doc = make_doc()
    del doc[field]
    expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


@pytest.mark.parametrize("field", ["visual_topology", "comparative_matrix", "hitl_proposal", "glossary"])
def test_optional_fields_may_be_explicit_null(field: str) -> None:
    assert isinstance(run(make_doc(**{field: None})), CSP)


def test_unknown_top_level_field_is_rejected() -> None:
    expect_failure(run(make_doc(surprise=1)), SCHEMA, Step.STRUCTURE)


def test_unknown_nested_field_is_rejected() -> None:
    doc = make_doc()
    doc["epistemic_summary"]["extra"] = 1
    expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


def test_structure_failure_reason_names_the_location() -> None:
    doc = make_doc()
    del doc["audit_claims"]
    result = expect_failure(run(doc), SCHEMA, Step.STRUCTURE)
    assert "audit_claims" in result.reason


def test_structure_reason_does_not_echo_input_values() -> None:
    doc = make_doc()
    doc["epistemic_summary"]["dominant_derivation"] = "SUPERSECRETVALUE12345"
    result = expect_failure(run(doc), SCHEMA, Step.STRUCTURE)
    assert "SUPERSECRETVALUE12345" not in result.reason


# message_id (Req 1.4)


def test_message_id_must_match_the_turn_id() -> None:
    expect_failure(run(make_doc(), message_id=uuid4()), SCHEMA, Step.STRUCTURE)


@pytest.mark.parametrize(
    "value",
    [
        "00000000-0000-1000-8000-000000000000",  # version 1
        "6ba7b810-9dad-11d1-80b4-00c04fd430c8",  # version 1
        "6ba7b811-9dad-31d1-80b4-00c04fd430c8",  # version 3
        "886313e1-3b8a-5372-9b90-0c9aee199e5d",  # version 5
        "not-a-uuid",
        "",
        12345,
        None,
    ],
)
def test_message_id_must_be_a_version_4_uuid(value: Any) -> None:
    expect_failure(run(make_doc(message_id=value), message_id=uuid4()), SCHEMA, Step.STRUCTURE)


def test_message_id_accepts_any_version_4_uuid() -> None:
    mid = uuid4()
    result = run(make_doc(message_id=str(mid)), message_id=mid)
    assert isinstance(result, CSP) and result.message_id == mid


def test_message_id_uppercase_hex_is_accepted_when_it_matches() -> None:
    result = run(make_doc(message_id=str(MESSAGE_ID).upper()))
    assert isinstance(result, CSP)


# epistemic_summary (Req 1.6)


@pytest.mark.parametrize("key", ["earcon_cue", "dominant_derivation", "has_unresolved_conflict"])
def test_epistemic_summary_requires_each_member(key: str) -> None:
    doc = make_doc()
    del doc["epistemic_summary"][key]
    expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


@pytest.mark.parametrize("key", ["earcon_cue", "dominant_derivation"])
def test_null_cue_or_derivation_is_rejected_for_a_normal_csp(key: str) -> None:
    doc = make_doc()
    doc["epistemic_summary"][key] = None
    expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


@pytest.mark.parametrize("cue", ["LOUD", "chime_verified", "", 3, True])
def test_invalid_earcon_is_rejected(cue: Any) -> None:
    doc = make_doc()
    doc["epistemic_summary"]["earcon_cue"] = cue
    expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


@pytest.mark.parametrize(
    "cue", ["CHIME_VERIFIED", "TONE_INFERRED", "TONE_SPECULATIVE", "ALERT_CONFLICT", "PROMPT_HITL"]
)
def test_every_earcon_is_accepted(cue: str) -> None:
    doc = make_doc()
    doc["epistemic_summary"]["earcon_cue"] = cue
    assert isinstance(run(doc), CSP)


@pytest.mark.parametrize(
    "derivation", ["DIRECT_EXTRACTION", "MULTI_HOP_INFERENCE", "CONFLICT_DETECTED", "SPECULATIVE_EXTRAPOLATION"]
)
def test_every_derivation_is_accepted(derivation: str) -> None:
    doc = make_doc()
    doc["epistemic_summary"]["dominant_derivation"] = derivation
    assert isinstance(run(doc), CSP)


def test_unknown_derivation_is_rejected() -> None:
    doc = make_doc()
    doc["epistemic_summary"]["dominant_derivation"] = "GUESSWORK"
    expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


def test_conflict_flag_must_be_boolean() -> None:
    doc = make_doc()
    doc["epistemic_summary"]["has_unresolved_conflict"] = [True]
    expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


# system_error is reserved for the pipeline (Req 1.20)


def test_llm_supplied_system_error_is_rejected() -> None:
    doc = make_doc(system_error={"kind": "PARSE_FAILURE", "reason": "pretend"})
    expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


def test_llm_supplied_system_error_cannot_excuse_null_summary() -> None:
    doc = make_doc(system_error={"kind": "SCHEMA_FAILURE", "reason": "x"})
    doc["epistemic_summary"]["earcon_cue"] = None
    doc["epistemic_summary"]["dominant_derivation"] = None
    expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


# spoken_projection (Req 1.7)


@pytest.mark.parametrize("key", ["bluf_headline", "voice_options_prompt", "grammar_triggers"])
def test_spoken_projection_requires_each_member(key: str) -> None:
    doc = make_doc()
    del doc["spoken_projection"][key]
    expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


def test_empty_voice_options_prompt_and_no_triggers_are_accepted() -> None:
    doc = make_doc()
    doc["spoken_projection"]["voice_options_prompt"] = ""
    doc["spoken_projection"]["grammar_triggers"] = []
    assert isinstance(run(doc), CSP)


@pytest.mark.parametrize(
    "trigger",
    [
        {"phrase": "", "mapped_action_id": "a"},
        {"phrase": "x" * 81, "mapped_action_id": "a"},
        {"phrase": "ok", "mapped_action_id": ""},
        {"phrase": "ok", "mapped_action_id": "has space"},
        {"phrase": "ok", "mapped_action_id": "a" * 65},
        {"phrase": "ok"},
        {"mapped_action_id": "a"},
        {"phrase": "ok", "mapped_action_id": "a", "extra": 1},
    ],
)
def test_malformed_grammar_trigger_is_rejected(trigger: dict[str, Any]) -> None:
    doc = make_doc()
    doc["spoken_projection"]["grammar_triggers"] = [trigger]
    expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


@pytest.mark.parametrize("phrase", ["x", "x" * 80])
def test_trigger_phrase_length_boundaries_are_accepted(phrase: str) -> None:
    doc = make_doc()
    doc["spoken_projection"]["grammar_triggers"] = [{"phrase": phrase, "mapped_action_id": "a"}]
    assert isinstance(run(doc), CSP)


def _triggers(*action_ids: str) -> list[dict[str, str]]:
    return [{"phrase": f"phrase {i}", "mapped_action_id": a} for i, a in enumerate(action_ids)]


def test_three_distinct_actions_are_accepted() -> None:
    doc = make_doc()
    doc["spoken_projection"]["grammar_triggers"] = _triggers("a", "b", "c")
    assert isinstance(run(doc), CSP)


def test_many_triggers_sharing_three_actions_are_accepted() -> None:
    doc = make_doc()
    doc["spoken_projection"]["grammar_triggers"] = _triggers("a", "b", "c", "a", "b", "c", "a")
    assert isinstance(run(doc), CSP)


def test_four_distinct_actions_are_rejected() -> None:
    doc = make_doc()
    doc["spoken_projection"]["grammar_triggers"] = _triggers("a", "b", "c", "d")
    result = expect_failure(run(doc), SCHEMA, Step.REFERENCES)
    assert "action" in result.reason


# visual_topology (Req 1.8)


def _topology(doc: dict[str, Any]) -> dict[str, Any]:
    return doc["visual_topology"]


def _full_with(mutate: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    doc = make_full_doc()
    mutate(doc)
    return doc


@pytest.mark.parametrize("status", ["NOMINAL", "WARNING", "CRITICAL", "CONFLICT"])
def test_each_node_status_is_accepted(status: str) -> None:
    doc = _full_with(lambda d: _topology(d)["nodes"][0].update(status=status))
    assert isinstance(run(doc), CSP)


@pytest.mark.parametrize("status", ["OK", "nominal", "", None, 1])
def test_invalid_node_status_is_rejected(status: Any) -> None:
    doc = _full_with(lambda d: _topology(d)["nodes"][0].update(status=status))
    expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


@pytest.mark.parametrize("kind", ["CAUSAL_CHAIN", "SYSTEM_ARCHITECTURE", "STATE_DIFF", "DEPENDENCY_GRAPH", "TEMPORAL_TIMELINE"])
def test_each_topology_kind_is_accepted(kind: str) -> None:
    doc = _full_with(lambda d: _topology(d).update(topology_kind=kind))
    assert isinstance(run(doc), CSP)


def test_unknown_topology_kind_is_rejected() -> None:
    doc = _full_with(lambda d: _topology(d).update(topology_kind="PIE_CHART"))
    expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


@pytest.mark.parametrize("weight", [0, 0.0, 0.5, 1, 1.0])
def test_criticality_weight_inside_unit_interval_is_accepted(weight: float) -> None:
    doc = _full_with(lambda d: _topology(d)["nodes"][0].update(criticality_weight=weight))
    assert isinstance(run(doc), CSP)


@pytest.mark.parametrize("weight", [-0.01, 1.01, 2, -1, "high", None])
def test_criticality_weight_outside_unit_interval_is_rejected(weight: Any) -> None:
    doc = _full_with(lambda d: _topology(d)["nodes"][0].update(criticality_weight=weight))
    expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


@pytest.mark.parametrize("key", ["id", "status", "criticality_weight", "epistemic_type", "provenance_span_ids"])
def test_node_requires_each_mandatory_member(key: str) -> None:
    doc = _full_with(lambda d: _topology(d)["nodes"][0].pop(key))
    expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


def test_node_label_is_optional() -> None:
    doc = _full_with(lambda d: _topology(d)["nodes"][0].pop("label"))
    assert isinstance(run(doc), CSP)


def test_edge_weight_defaults_to_one() -> None:
    result = run(make_full_doc())
    assert isinstance(result, CSP) and result.visual_topology is not None
    assert result.visual_topology.edges[0].weight == 1.0
    assert result.visual_topology.edges[0].kind.value == "DEFAULT"


@pytest.mark.parametrize("weight", [-0.1, 1.5])
def test_edge_weight_outside_unit_interval_is_rejected(weight: float) -> None:
    doc = _full_with(lambda d: _topology(d)["edges"][0].update(weight=weight))
    expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


@pytest.mark.parametrize("key", ["source", "target"])
def test_edge_requires_source_and_target(key: str) -> None:
    doc = _full_with(lambda d: _topology(d)["edges"][0].pop(key))
    expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


def test_duplicate_node_id_is_rejected() -> None:
    doc = _full_with(lambda d: _topology(d)["nodes"][1].update(id="n1"))
    result = expect_failure(run(doc), SCHEMA, Step.REFERENCES)
    assert "node" in result.reason


@pytest.mark.parametrize("end", ["source", "target"])
def test_edge_to_unknown_node_is_rejected(end: str) -> None:
    doc = _full_with(lambda d: _topology(d)["edges"][0].update({end: "ghost"}))
    expect_failure(run(doc), SCHEMA, Step.REFERENCES)


def test_node_citing_unknown_span_is_rejected() -> None:
    doc = _full_with(lambda d: _topology(d)["nodes"][0].update(provenance_span_ids=["s1", "nope"]))
    result = expect_failure(run(doc), SCHEMA, Step.REFERENCES)
    assert "span" in result.reason


def test_topology_with_no_nodes_and_no_edges_is_accepted() -> None:
    doc = _full_with(lambda d: _topology(d).update(nodes=[], edges=[]))
    assert isinstance(run(doc), CSP)


def test_self_loop_edge_is_accepted() -> None:
    doc = _full_with(lambda d: _topology(d)["edges"].append({"source": "n1", "target": "n1"}))
    assert isinstance(run(doc), CSP)


# comparative_matrix (Req 1.9)


def _matrix(doc: dict[str, Any]) -> dict[str, Any]:
    return doc["comparative_matrix"]


@pytest.mark.parametrize("rank", [0, -1, 1.5, "first", None])
def test_priority_rank_must_be_a_positive_integer(rank: Any) -> None:
    doc = _full_with(lambda d: _matrix(d)["attributes"][0].update(priority_rank=rank))
    expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


def test_priority_rank_is_required() -> None:
    doc = _full_with(lambda d: _matrix(d)["attributes"][0].pop("priority_rank"))
    expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


def test_duplicate_priority_rank_is_rejected() -> None:
    doc = _full_with(lambda d: _matrix(d)["attributes"][1].update(priority_rank=1))
    result = expect_failure(run(doc), SCHEMA, Step.REFERENCES)
    assert "priority_rank" in result.reason


def test_non_contiguous_ranks_are_accepted() -> None:
    doc = _full_with(lambda d: _matrix(d)["attributes"][1].update(priority_rank=40))
    assert isinstance(run(doc), CSP)


@pytest.mark.parametrize("value", ["text", 7, -3, 2.5, 0, "", None])
def test_matrix_cell_value_types_are_accepted(value: Any) -> None:
    doc = _full_with(lambda d: _matrix(d)["cells"][0].update(value=value))
    assert isinstance(run(doc), CSP)


@pytest.mark.parametrize("value", [[1], {"a": 1}])
def test_matrix_cell_value_of_composite_type_is_rejected(value: Any) -> None:
    doc = _full_with(lambda d: _matrix(d)["cells"][0].update(value=value))
    expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


def test_matrix_cell_value_is_required() -> None:
    doc = _full_with(lambda d: _matrix(d)["cells"][0].pop("value"))
    expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


def test_empty_matrix_is_accepted() -> None:
    doc = _full_with(lambda d: _matrix(d).update(entities=[], attributes=[], cells=[]))
    assert isinstance(run(doc), CSP)


# hitl_proposal (Req 1.15)


def _proposal(doc: dict[str, Any]) -> dict[str, Any]:
    return doc["hitl_proposal"]


@pytest.mark.parametrize(
    "key", ["target_resource", "target_scope", "state_before", "state_after", "human_rationale"]
)
def test_proposal_requires_each_mandatory_member(key: str) -> None:
    doc = _full_with(lambda d: _proposal(d).pop(key))
    expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


@pytest.mark.parametrize("scope", ["prod", "prod/payments", "a/b/c/d", "a.b/c-d", "a..", "..a", "a/..b", "a/b..", "x y/z"])
def test_valid_target_scope_is_accepted(scope: str) -> None:
    doc = _full_with(lambda d: _proposal(d).update(target_scope=scope))
    assert isinstance(run(doc), CSP)


@pytest.mark.parametrize(
    "scope",
    ["", "..", "../etc", "a/..", "a/../b", "../..", "a/b/../c", "/abs", "a//b", "a/", "/", "a/b/"],
)
def test_traversal_empty_and_malformed_target_scope_is_rejected(scope: str) -> None:
    doc = _full_with(lambda d: _proposal(d).update(target_scope=scope))
    expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


def test_target_resource_length_limits() -> None:
    ok = _full_with(lambda d: _proposal(d).update(target_resource="r" * 300))
    assert isinstance(run(ok), CSP)
    for bad in ("", "r" * 301):
        doc = _full_with(lambda d, bad=bad: _proposal(d).update(target_resource=bad))
        expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


def test_rationale_length_limits() -> None:
    ok = _full_with(lambda d: _proposal(d).update(human_rationale="r" * 2000))
    assert isinstance(run(ok), CSP)
    for bad in ("", "r" * 2001):
        doc = _full_with(lambda d, bad=bad: _proposal(d).update(human_rationale=bad))
        expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


@pytest.mark.parametrize(
    "state",
    [{"a": [1, 2, {"b": None}]}, [1, "two", 3.0], "plain", 5, True, None],
)
def test_proposal_states_may_be_any_json(state: Any) -> None:
    doc = _full_with(lambda d: _proposal(d).update(state_before=state, state_after=state))
    result = run(doc)
    assert isinstance(result, CSP)
    assert result.hitl_proposal is not None
    assert result.hitl_proposal.state_before == state


def test_non_object_proposal_is_rejected() -> None:
    expect_failure(run(make_doc(hitl_proposal="approve")), SCHEMA, Step.STRUCTURE)


def test_proposal_with_invalid_risk_tier_name_is_rejected() -> None:
    doc = _full_with(lambda d: _proposal(d).update(risk_tier="EXTREME"))
    expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


# audit_claims (Req 1.13, 1.14)


@pytest.mark.parametrize("key", ["statement", "derivation", "cited_span_ids"])
def test_claim_requires_each_mandatory_member(key: str) -> None:
    doc = make_doc()
    del doc["audit_claims"][0][key]
    expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


@pytest.mark.parametrize("statement", ["", "s" * 1001])
def test_claim_statement_length_limits(statement: str) -> None:
    doc = make_doc()
    doc["audit_claims"][0]["statement"] = statement
    expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


def test_claim_statement_at_maximum_length_is_accepted() -> None:
    doc = make_doc()
    doc["audit_claims"][0]["statement"] = "s" * 1000
    assert isinstance(run(doc), CSP)


def test_claim_with_unknown_derivation_is_rejected() -> None:
    doc = make_doc()
    doc["audit_claims"][0]["derivation"] = "VIBES"
    expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


def test_claim_citing_unknown_span_is_rejected() -> None:
    doc = make_doc()
    doc["audit_claims"][0]["cited_span_ids"] = ["s1", "missing"]
    result = expect_failure(run(doc), SCHEMA, Step.REFERENCES)
    assert "span" in result.reason


def test_claim_with_no_citations_is_accepted() -> None:
    doc = make_doc()
    doc["audit_claims"][0]["cited_span_ids"] = []
    assert isinstance(run(doc), CSP)


def test_claim_may_cite_the_same_span_twice() -> None:
    doc = make_doc()
    doc["audit_claims"][0]["cited_span_ids"] = ["s1", "s1"]
    assert isinstance(run(doc), CSP)


# ids


@pytest.mark.parametrize("span_id", ["", "has space", "a/b", "a" * 65, "caf\u00e9", "semi;colon", 5, None])
def test_invalid_identifiers_are_rejected(span_id: Any) -> None:
    doc = make_doc()
    doc["provenance_ledger"][0]["span_id"] = span_id
    doc["audit_claims"][0]["cited_span_ids"] = []
    expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


@pytest.mark.parametrize("span_id", ["a", "A1", "span_1", "span-1", "span.1", "ns:span", "a" * 64, "0"])
def test_valid_identifiers_are_accepted(span_id: str) -> None:
    doc = make_doc()
    doc["provenance_ledger"][0]["span_id"] = span_id
    doc["audit_claims"][0]["cited_span_ids"] = [span_id]
    assert isinstance(run(doc), CSP)


# provenance_ledger structure (Req 1.10)


@pytest.mark.parametrize("key", ["span_id", "source_title", "byte_start", "byte_end"])
def test_span_requires_each_mandatory_member(key: str) -> None:
    doc = make_doc()
    del doc["provenance_ledger"][0][key]
    doc["audit_claims"][0]["cited_span_ids"] = []
    expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


@pytest.mark.parametrize("title", ["", "t" * 301])
def test_source_title_length_limits(title: str) -> None:
    doc = make_doc()
    doc["provenance_ledger"][0]["source_title"] = title
    expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


@pytest.mark.parametrize("start", [-1, 1.5, "four", None])
def test_byte_start_must_be_a_non_negative_integer(start: Any) -> None:
    doc = make_doc()
    doc["provenance_ledger"][0]["byte_start"] = start
    expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


@pytest.mark.parametrize("end", [0, -5, 9.5, "nine", None])
def test_byte_end_must_be_a_positive_integer(end: Any) -> None:
    doc = make_doc()
    doc["provenance_ledger"][0]["byte_end"] = end
    expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


def test_duplicate_span_id_is_rejected() -> None:
    doc = make_doc()
    doc["provenance_ledger"].append(dict(doc["provenance_ledger"][0]))
    result = expect_failure(run(doc), SCHEMA, Step.REFERENCES)
    assert "span_id" in result.reason


def test_naive_timestamp_is_rejected() -> None:
    doc = make_full_doc()
    doc["provenance_ledger"][0]["valid_from"] = "2024-01-01T00:00:00"
    expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


def test_garbage_timestamp_is_rejected() -> None:
    doc = make_full_doc()
    doc["provenance_ledger"][0]["recorded_at"] = "yesterday"
    expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


def test_timestamps_are_normalised_to_utc_milliseconds() -> None:
    doc = make_full_doc()
    doc["provenance_ledger"][0]["valid_from"] = "2024-01-01T01:00:00.123456+01:00"
    result = run(doc)
    assert isinstance(result, CSP)
    moment = result.provenance_ledger[0].valid_from
    assert moment is not None
    assert moment.utcoffset().total_seconds() == 0  # type: ignore[union-attr]
    assert (moment.year, moment.month, moment.day, moment.hour) == (2024, 1, 1, 0)
    assert moment.microsecond == 123000


# ------------------------------------------------- step 5: intervals (Req 12.3)


def _interval_doc(valid_from: str | None, valid_to: str | None) -> dict[str, Any]:
    doc = make_doc()
    span = doc["provenance_ledger"][0]
    if valid_from is not None:
        span["valid_from"] = valid_from
    if valid_to is not None:
        span["valid_to"] = valid_to
    return doc


def test_valid_from_before_valid_to_is_accepted() -> None:
    assert isinstance(run(_interval_doc("2024-01-01T00:00:00Z", "2024-01-01T00:00:00.001Z")), CSP)


def test_valid_from_equal_to_valid_to_is_rejected() -> None:
    expect_failure(run(_interval_doc("2024-01-01T00:00:00Z", "2024-01-01T00:00:00Z")), SCHEMA, Step.INTERVALS)


def test_valid_from_after_valid_to_is_rejected() -> None:
    expect_failure(run(_interval_doc("2025-01-01T00:00:00Z", "2024-01-01T00:00:00Z")), SCHEMA, Step.INTERVALS)


def test_interval_comparison_respects_time_zones() -> None:
    # 02:00+02:00 is 00:00Z, which is before 01:00Z.
    assert isinstance(run(_interval_doc("2024-01-01T02:00:00+02:00", "2024-01-01T01:00:00Z")), CSP)
    # 02:00Z is after 02:00+02:00 (= 00:00Z), so this interval is reversed.
    expect_failure(run(_interval_doc("2024-01-01T02:00:00Z", "2024-01-01T02:00:00+02:00")), SCHEMA, Step.INTERVALS)


def test_sub_millisecond_difference_collapses_to_equal_and_is_rejected() -> None:
    expect_failure(
        run(_interval_doc("2024-01-01T00:00:00.0001Z", "2024-01-01T00:00:00.0009Z")), SCHEMA, Step.INTERVALS
    )


@pytest.mark.parametrize("which", ["valid_from", "valid_to"])
def test_open_ended_interval_is_accepted(which: str) -> None:
    doc = _interval_doc("2025-01-01T00:00:00Z" if which == "valid_from" else None,
                        "2024-01-01T00:00:00Z" if which == "valid_to" else None)
    assert isinstance(run(doc), CSP)


def test_only_the_bad_span_fails_the_interval_check() -> None:
    doc = make_full_doc()
    doc["provenance_ledger"][1]["valid_from"] = "2024-05-01T00:00:00Z"
    doc["provenance_ledger"][1]["valid_to"] = "2024-04-01T00:00:00Z"
    expect_failure(run(doc), SCHEMA, Step.INTERVALS)


def test_node_interval_is_not_checked_by_the_validator() -> None:
    # Only provenance spans are covered by Req 12.3.
    doc = make_full_doc()
    node = doc["visual_topology"]["nodes"][0]
    node["valid_from"] = "2025-01-01T00:00:00Z"
    node["valid_to"] = "2024-01-01T00:00:00Z"
    assert isinstance(run(doc), CSP)


# --------------------------------------------- step 6: headline (Req 1.7, 10.x)


@pytest.mark.parametrize("count", [12, 13, 20, 31, 32])
def test_headline_within_limits_is_accepted(count: int) -> None:
    doc = make_doc()
    doc["spoken_projection"]["bluf_headline"] = words(count)
    assert isinstance(run(doc), CSP)


@pytest.mark.parametrize("count", [0, 1, 5, 11])
def test_headline_below_twelve_words_is_rejected(count: int) -> None:
    doc = make_doc()
    doc["spoken_projection"]["bluf_headline"] = words(count)
    result = expect_failure(run(doc), SCHEMA, Step.HEADLINE)
    assert str(count) in result.reason


@pytest.mark.parametrize("count", [33, 34, 60])
def test_headline_above_default_ceiling_is_rejected(count: int) -> None:
    doc = make_doc()
    doc["spoken_projection"]["bluf_headline"] = words(count)
    expect_failure(run(doc), SCHEMA, Step.HEADLINE)


@pytest.mark.parametrize("ceiling,count,ok", [(12, 12, True), (12, 13, False), (20, 20, True), (20, 21, False), (25, 24, True)])
def test_headline_ceiling_argument_is_honoured(ceiling: int, count: int, ok: bool) -> None:
    doc = make_doc()
    doc["spoken_projection"]["bluf_headline"] = words(count)
    result = run(doc, ceiling=ceiling)
    if ok:
        assert isinstance(result, CSP)
    else:
        expect_failure(result, SCHEMA, Step.HEADLINE)


def test_empty_headline_is_rejected() -> None:
    doc = make_doc()
    doc["spoken_projection"]["bluf_headline"] = ""
    expect_failure(run(doc), SCHEMA, Step.HEADLINE)


def test_whitespace_only_headline_is_rejected() -> None:
    doc = make_doc()
    doc["spoken_projection"]["bluf_headline"] = " \t\n "
    expect_failure(run(doc), SCHEMA, Step.HEADLINE)


def test_words_are_whitespace_delimited_tokens() -> None:
    doc = make_doc()
    # Twelve words separated by runs of mixed whitespace, with leading and trailing space.
    doc["spoken_projection"]["bluf_headline"] = "  " + " \t\n  ".join(f"w{i}" for i in range(12)) + "  \n"
    assert isinstance(run(doc), CSP)


def test_punctuated_tokens_count_as_single_words() -> None:
    doc = make_doc()
    doc["spoken_projection"]["bluf_headline"] = "well-known,state-of-the-art;e.g. 3.14/2.71 a b c d e f g h"
    # tokens: well-known,state-of-the-art;e.g. | 3.14/2.71 | a..h (8) = 10 -> too short
    expect_failure(run(doc), SCHEMA, Step.HEADLINE)


def test_non_ascii_words_are_counted() -> None:
    doc = make_doc()
    doc["spoken_projection"]["bluf_headline"] = " ".join(["caf\u00e9"] * 12)
    assert isinstance(run(doc), CSP)


def test_duration_limit_applies_even_with_a_large_ceiling() -> None:
    doc = make_doc()
    doc["spoken_projection"]["bluf_headline"] = words(41)  # 14.9 s at 165 wpm
    assert isinstance(run(doc, ceiling=100), CSP)
    doc["spoken_projection"]["bluf_headline"] = words(42)  # 15.27 s
    expect_failure(run(doc, ceiling=100), SCHEMA, Step.HEADLINE)


def test_headline_failure_is_schema_failure_kind() -> None:
    doc = make_doc()
    doc["spoken_projection"]["bluf_headline"] = words(3)
    assert expect_failure(run(doc), SCHEMA, Step.HEADLINE).kind is SCHEMA


# --------------------------------------------- step 7: provenance (Req 1.10-1.12)


def test_span_text_is_set_from_source_bytes() -> None:
    result = run(make_doc())
    assert isinstance(result, CSP)
    assert result.provenance_ledger[0].text == "quick"


def test_llm_supplied_span_text_is_discarded() -> None:
    doc = make_doc()
    doc["provenance_ledger"][0]["text"] = "FORGED QUOTE"
    result = run(doc)
    assert isinstance(result, CSP)
    assert result.provenance_ledger[0].text == "quick"


def test_every_span_is_spliced_from_its_own_source() -> None:
    result = run(make_full_doc())
    assert isinstance(result, CSP)
    assert [s.text for s in result.provenance_ledger] == ["quick", "na\u00efve"]


def test_whole_source_span_is_accepted() -> None:
    doc = make_doc()
    doc["provenance_ledger"][0].update(byte_start=0, byte_end=len(b"The quick brown fox jumps over the lazy dog."))
    result = run(doc)
    assert isinstance(result, CSP)
    assert result.provenance_ledger[0].text == "The quick brown fox jumps over the lazy dog."


def test_single_byte_span_is_accepted() -> None:
    doc = make_doc()
    doc["provenance_ledger"][0].update(byte_start=0, byte_end=1)
    result = run(doc)
    assert isinstance(result, CSP) and result.provenance_ledger[0].text == "T"


def test_two_spans_may_overlap_or_repeat_a_range() -> None:
    doc = make_doc()
    doc["provenance_ledger"].append(
        {"span_id": "s2", "source_title": "Doc A", "byte_start": 6, "byte_end": 15}
    )
    result = run(doc)
    assert isinstance(result, CSP)
    assert [s.text for s in result.provenance_ledger] == ["quick", "ick brown"]


def test_multibyte_span_uses_byte_offsets() -> None:
    doc = make_doc()
    # "na\u00efve" is 6 bytes (the diaeresis is two bytes); "caf\u00e9" starts at byte 7.
    doc["provenance_ledger"][0].update(source_title="Unicode", byte_start=7, byte_end=12)
    result = run(doc)
    assert isinstance(result, CSP)
    assert result.provenance_ledger[0].text == "caf\u00e9"


def test_cjk_span_is_decoded() -> None:
    data = "na\u00efve caf\u00e9 \u2014 \u65e5\u672c\u8a9e".encode("utf-8")
    doc = make_doc()
    doc["provenance_ledger"][0].update(source_title="Unicode", byte_start=len(data) - 9, byte_end=len(data))
    result = run(doc)
    assert isinstance(result, CSP) and result.provenance_ledger[0].text == "\u65e5\u672c\u8a9e"


def test_unknown_source_title_is_rejected() -> None:
    doc = make_doc()
    doc["provenance_ledger"][0]["source_title"] = "No Such Doc"
    expect_failure(run(doc), SCHEMA, Step.PROVENANCE)


def test_source_title_lookup_is_exact() -> None:
    doc = make_doc()
    doc["provenance_ledger"][0]["source_title"] = "doc a"
    expect_failure(run(doc), SCHEMA, Step.PROVENANCE)


def test_byte_end_past_source_length_is_rejected() -> None:
    doc = make_doc()
    doc["provenance_ledger"][0].update(byte_start=0, byte_end=len(b"The quick brown fox jumps over the lazy dog.") + 1)
    expect_failure(run(doc), SCHEMA, Step.PROVENANCE)


def test_byte_start_beyond_source_length_is_rejected() -> None:
    doc = make_doc()
    doc["provenance_ledger"][0].update(byte_start=500, byte_end=600)
    expect_failure(run(doc), SCHEMA, Step.PROVENANCE)


def test_byte_start_equal_to_byte_end_is_rejected() -> None:
    doc = make_doc()
    doc["provenance_ledger"][0].update(byte_start=5, byte_end=5)
    expect_failure(run(doc), SCHEMA, Step.PROVENANCE)


def test_byte_start_after_byte_end_is_rejected() -> None:
    doc = make_doc()
    doc["provenance_ledger"][0].update(byte_start=9, byte_end=4)
    expect_failure(run(doc), SCHEMA, Step.PROVENANCE)


def test_range_cutting_a_multibyte_character_is_rejected() -> None:
    doc = make_doc()
    # byte 3 is the second byte of the two-byte "\u00ef", so the slice [3, 6) starts mid-character.
    doc["provenance_ledger"][0].update(source_title="Unicode", byte_start=3, byte_end=6)
    result = expect_failure(run(doc), SCHEMA, Step.PROVENANCE)
    assert "UTF-8" in result.reason


def test_range_ending_inside_a_multibyte_character_is_rejected() -> None:
    doc = make_doc()
    doc["provenance_ledger"][0].update(source_title="Unicode", byte_start=0, byte_end=3)
    expect_failure(run(doc), SCHEMA, Step.PROVENANCE)


def test_source_with_invalid_utf8_is_rejected() -> None:
    doc = make_doc()
    doc["provenance_ledger"][0].update(source_title="Binary", byte_start=0, byte_end=4)
    sources = FakeSources({"Binary": b"\xff\xfe\x00\x01rest"})
    expect_failure(run(doc, sources=sources), SCHEMA, Step.PROVENANCE)


@pytest.mark.parametrize("where", ["resolve", "length", "read_bytes"])
def test_source_store_errors_are_a_schema_failure(where: str) -> None:
    result = run(make_doc(), sources=ExplodingSources(where))
    expect_failure(result, SCHEMA, Step.PROVENANCE)


def test_one_bad_span_fails_the_whole_document() -> None:
    doc = make_full_doc()
    doc["provenance_ledger"][1]["byte_end"] = 10_000
    expect_failure(run(doc), SCHEMA, Step.PROVENANCE)


def test_failed_validation_returns_no_csp() -> None:
    doc = make_doc()
    doc["provenance_ledger"][0]["source_title"] = "missing"
    assert not isinstance(run(doc), CSP)


# --------------------------------------- step 8: LLM values discarded (Req 1.15)


def test_claim_confidence_from_llm_is_discarded() -> None:
    doc = make_doc()
    doc["audit_claims"][0]["confidence"] = 0.99
    result = run(doc)
    assert isinstance(result, CSP)
    assert result.audit_claims[0].confidence is None


def test_claim_confidence_out_of_range_is_still_a_schema_failure() -> None:
    doc = make_doc()
    doc["audit_claims"][0]["confidence"] = 7
    expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


def test_proposal_risk_tier_and_reversible_from_llm_are_discarded() -> None:
    doc = make_full_doc()
    doc["hitl_proposal"]["risk_tier"] = "HIGH_CRITICAL"
    doc["hitl_proposal"]["reversible"] = 0.9
    result = run(doc)
    assert isinstance(result, CSP) and result.hitl_proposal is not None
    assert result.hitl_proposal.risk_tier is None
    assert result.hitl_proposal.reversible is None


def test_proposal_gets_a_fresh_version_4_id() -> None:
    result = run(make_full_doc())
    assert isinstance(result, CSP) and result.hitl_proposal is not None
    assert isinstance(result.hitl_proposal.proposal_id, UUID)
    assert result.hitl_proposal.proposal_id.version == 4


def test_llm_supplied_proposal_id_is_replaced() -> None:
    supplied = "11111111-2222-4333-8444-555555555555"
    doc = make_full_doc()
    doc["hitl_proposal"]["proposal_id"] = supplied
    result = run(doc)
    assert isinstance(result, CSP) and result.hitl_proposal is not None
    assert str(result.hitl_proposal.proposal_id) != supplied


def test_proposal_ids_differ_between_validations() -> None:
    a, b = run(make_full_doc()), run(make_full_doc())
    assert isinstance(a, CSP) and isinstance(b, CSP)
    assert a.hitl_proposal is not None and b.hitl_proposal is not None
    assert a.hitl_proposal.proposal_id != b.hitl_proposal.proposal_id


def test_no_proposal_means_no_proposal_id_work() -> None:
    result = run(make_doc())
    assert isinstance(result, CSP) and result.hitl_proposal is None


def test_discarding_happens_only_after_the_document_passes() -> None:
    # A failing document returns a failure object; nothing is mutated for the caller to see.
    doc = make_full_doc()
    doc["hitl_proposal"]["risk_tier"] = "LOW"
    doc["spoken_projection"]["bluf_headline"] = "too short"
    expect_failure(run(doc), SCHEMA, Step.HEADLINE)


# ---------------------------------------------------------- ordering of steps


def test_references_are_checked_before_intervals() -> None:
    doc = make_doc()
    doc["audit_claims"][0]["cited_span_ids"] = ["ghost"]
    doc["provenance_ledger"][0].update(valid_from="2025-01-01T00:00:00Z", valid_to="2024-01-01T00:00:00Z")
    expect_failure(run(doc), SCHEMA, Step.REFERENCES)


def test_intervals_are_checked_before_headline() -> None:
    doc = make_doc()
    doc["provenance_ledger"][0].update(valid_from="2025-01-01T00:00:00Z", valid_to="2024-01-01T00:00:00Z")
    doc["spoken_projection"]["bluf_headline"] = "short"
    expect_failure(run(doc), SCHEMA, Step.INTERVALS)


def test_headline_is_checked_before_provenance() -> None:
    doc = make_doc()
    doc["spoken_projection"]["bluf_headline"] = "short"
    doc["provenance_ledger"][0]["source_title"] = "missing"
    expect_failure(run(doc), SCHEMA, Step.HEADLINE)


def test_structure_is_checked_before_references() -> None:
    doc = make_doc()
    doc["audit_claims"][0]["cited_span_ids"] = ["ghost"]
    doc["epistemic_summary"]["earcon_cue"] = "BOGUS"
    expect_failure(run(doc), SCHEMA, Step.STRUCTURE)


def test_step_numbers_follow_the_design_table() -> None:
    assert [(s.name, int(s)) for s in Step] == [
        ("PARSE", 1),
        ("VERSION", 2),
        ("STRUCTURE", 3),
        ("REFERENCES", 4),
        ("INTERVALS", 5),
        ("HEADLINE", 6),
        ("PROVENANCE", 7),
    ]


# ------------------------------------------------------------- misc


def test_validate_csp_does_not_mutate_the_input_string_or_dict() -> None:
    doc = make_full_doc()
    before = clone(doc)
    run(doc)
    assert doc == before


def test_validation_is_repeatable_for_same_input() -> None:
    a, b = run(make_doc()), run(make_doc())
    assert isinstance(a, CSP) and isinstance(b, CSP)
    assert a == b


def test_failure_object_is_frozen_and_serialisable() -> None:
    failure = expect_failure(run("nope"), PARSE, Step.PARSE)
    with pytest.raises(Exception):
        failure.reason = "changed"  # type: ignore[misc]
    assert json.loads(failure.model_dump_json())["kind"] == "PARSE_FAILURE"


def test_raw_input_with_bom_like_prefix_is_parse_failure() -> None:
    expect_failure(run("\ufeff" + dump(make_doc())), PARSE, Step.PARSE)


def test_headline_constant_used_in_fixtures_is_valid() -> None:
    assert 12 <= len(HEADLINE_15.split()) <= 32
