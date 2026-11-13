"""Locked PBT harness for capme-agent-frontend task 24.2 (A11).

The tests exercise the deterministic Turn_Facts and fact-assertion boundary.
Presenter/provider integration belongs to the builder and vanilla harnesses;
no model or network call is made here.
"""

from __future__ import annotations

import inspect
import json
from types import SimpleNamespace
from typing import Any, Callable

from hypothesis import given, settings, strategies as st

from capme.agent.facts import compute_facts, render_facts_text
from capme.agent import presenter


@st.composite
def _fact_inputs(draw: st.DrawFn) -> tuple[
    list[str], dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]
]:
    """Generate ACP-shaped event lines and work/check inputs for A19."""
    path = (
        "src/"
        + draw(
            st.text(
                st.characters(whitelist_categories=("Ll", "Nd")),
                min_size=1,
                max_size=12,
            )
        )
        + ".py"
    )
    check_name = draw(
        st.text(
            st.characters(whitelist_categories=("Ll", "Nd")),
            min_size=1,
            max_size=12,
        )
    )
    command = draw(
        st.sampled_from(
            ("pytest -q", "python -m compileall src", "git diff --check")
        )
    )
    exit_code = draw(st.integers(min_value=0, max_value=2))
    changed = draw(st.sampled_from(("ADDED", "MODIFIED", "DELETED")))
    stale = draw(st.booleans())
    decision = draw(st.sampled_from(("ALLOWED", "REJECTED", "DEFERRED")))
    stop_reason = draw(
        st.sampled_from(("END_TURN", "CANCELLED", "MAX_TOKENS"))
    )

    # Equal timestamps are deliberate: A19 requires the facts not to depend
    # on arrival ordering when seq values distinguish simultaneous lines.
    records = [
        {
            "agent_session_id": "00000000-0000-4000-8000-000000000001",
            "turn_index": 1,
            "seq": 1,
            "received_at": 1_000,
            "kind": "TOOL_CALL",
            "payload": {
                "tool_call_id": "tool-1",
                "title": command,
                "kind": "execute",
                "status": "completed",
                "raw_input": {"command": command},
                "raw_output": {"exit_code": exit_code},
                "locations": None,
                "content": None,
            },
        },
        {
            "agent_session_id": "00000000-0000-4000-8000-000000000001",
            "turn_index": 1,
            "seq": 2,
            "received_at": 1_000,
            "kind": "PERMISSION_REQUEST",
            "payload": {
                "request_id": "request-1",
                "tool_call": {"kind": "execute", "raw_input": {"command": command}},
                "options": [],
                "meta": {},
                "decision": decision,
            },
        },
        {
            "agent_session_id": "00000000-0000-4000-8000-000000000001",
            "turn_index": 1,
            "seq": 3,
            "received_at": 1_000,
            "kind": "USAGE",
            "payload": {
                "credits": "1.5",
                "input_tokens": 11,
                "output_tokens": 7,
                "context_percent": 42,
            },
        },
        {
            "agent_session_id": "00000000-0000-4000-8000-000000000001",
            "turn_index": 1,
            "seq": 4,
            "received_at": 1_000,
            "kind": "TURN_END",
            "payload": {"stop_reason": stop_reason},
        },
    ]
    record_lines = [json.dumps(item, sort_keys=True, separators=(",", ":")) for item in records]
    work_diff = {
        "available": True,
        "files": [{"path": path, "change_type": changed}],
    }
    check_runs = [{"name": check_name, "exit_code": exit_code, "stale": stale}]
    decisions = [
        {
            "proposal_id": "proposal-1",
            "outcome": decision,
            "action_kind": "COMMAND_EXEC",
            "command": command,
            "summary": command,
        }
    ]
    ungated = [
        {"action_kind": "COMMAND_EXEC", "command": command, "status": "completed"}
    ]
    return record_lines, work_diff, check_runs, decisions, ungated


def _empty_fact_inputs() -> tuple[
    list[str], dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]
]:
    return [], {"available": True, "files": []}, [], [], []


def _enum_value(value: Any) -> Any:
    return getattr(value, "value", value)


def _claim_derivation(claim: Any) -> Any:
    if isinstance(claim, dict):
        return claim["derivation"]
    return getattr(claim, "derivation")


def _claim_fact_assertion(claim: Any) -> Any:
    if isinstance(claim, dict):
        return claim.get("fact_assertion")
    return getattr(claim, "fact_assertion", None)


def _make_fact_assertion(kind: str, subject: str) -> Any:
    fact_kind = getattr(presenter, "FactKind", None)
    kind_value = getattr(fact_kind, kind, kind) if fact_kind is not None else kind
    fact_assertion = getattr(presenter, "FactAssertion", None)
    if fact_assertion is not None:
        return fact_assertion(kind=kind_value, subject=subject)
    return SimpleNamespace(kind=kind_value, subject=subject)


def _make_claim(kind: str | None, subject: str = "missing.py") -> Any:
    assertion = None if kind is None else _make_fact_assertion(kind, subject)
    return SimpleNamespace(fact_assertion=assertion, derivation="DIRECT_EXTRACTION")


def _fact_checker() -> Callable[..., Any]:
    """Resolve the pure A11 checker without silently skipping A18."""
    for name in (
        "check_fact_assertions",
        "apply_fact_check",
        "fact_check",
        "check_claims_against_facts",
    ):
        candidate = getattr(presenter, name, None)
        if callable(candidate):
            return candidate
    raise AssertionError(
        "A11 must expose a pure fact-check operation in capme.agent.presenter"
    )


def _run_fact_check(claim: Any, facts: Any) -> Any:
    checker = _fact_checker()
    csp = SimpleNamespace(audit_claims=[claim], dominant_derivation="DIRECT_EXTRACTION")
    parameters = inspect.signature(checker).parameters
    names = set(parameters)
    kwargs: dict[str, Any] = {}
    if "claim" in names:
        kwargs["claim"] = claim
    elif "claims" in names:
        kwargs["claims"] = [claim]
    elif "csp" in names:
        kwargs["csp"] = csp
    if "facts" in names:
        kwargs["facts"] = facts
    elif "turn_facts" in names:
        kwargs["turn_facts"] = facts
    if kwargs and len(kwargs) == len(names):
        result = checker(**kwargs)
    else:
        candidates = (
            (claim, facts),
            (facts, claim),
            ([claim], facts),
            (facts, [claim]),
            (csp, facts),
            (facts, csp),
        )
        last_error: Exception | None = None
        for args in candidates:
            try:
                result = checker(*args)
                break
            except (AttributeError, TypeError, KeyError, ValueError) as error:
                last_error = error
        else:
            raise AssertionError("could not call the A11 fact-check operation") from last_error

    if result is None:
        return claim
    if isinstance(result, (list, tuple)):
        return result[0]
    if hasattr(result, "audit_claims"):
        return result.audit_claims[0]
    if isinstance(result, dict) and "audit_claims" in result:
        return result["audit_claims"][0]
    return result


@settings(max_examples=40, deadline=None)
@given(_fact_inputs())
def test_turn_facts_and_rendering_are_deterministic(
    inputs: tuple[
        list[str], dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]
    ]
) -> None:
    """A19: equal Turn_Record/Work_Check inputs produce equal facts and bytes."""
    record_lines, work_diff, check_runs, decisions, ungated = inputs
    first = compute_facts(record_lines, work_diff, check_runs, decisions, ungated)
    second = compute_facts(
        list(record_lines),
        dict(work_diff),
        list(check_runs),
        list(decisions),
        list(ungated),
    )
    assert first == second
    assert render_facts_text(first) == render_facts_text(second)


@settings(max_examples=20, deadline=None)
@given(_fact_inputs())
def test_equal_timestamp_record_permutation_does_not_change_facts(
    inputs: tuple[
        list[str], dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]
    ]
) -> None:
    """A19: equal-timestamp lines are canonicalized independently of arrival order."""
    record_lines, work_diff, check_runs, decisions, ungated = inputs
    reordered = list(reversed(record_lines))
    original = compute_facts(record_lines, work_diff, check_runs, decisions, ungated)
    permuted = compute_facts(reordered, work_diff, check_runs, decisions, ungated)
    assert original == permuted
    assert render_facts_text(original) == render_facts_text(permuted)


def test_fact_assertion_contradiction_sets_conflict_derivation() -> None:
    """A18: a FILE_CHANGED claim absent from an available Work_Diff conflicts."""
    record_lines, work_diff, check_runs, decisions, ungated = _empty_fact_inputs()
    facts = compute_facts(record_lines, work_diff, check_runs, decisions, ungated)
    claim = _make_claim("FILE_CHANGED", "missing.py")
    checked = _run_fact_check(claim, facts)
    assert _enum_value(_claim_derivation(checked)) == "CONFLICT_DETECTED"


def test_claim_without_fact_assertion_keeps_engine_derivation() -> None:
    """A18: non-audited claims remain governed by the engine derivation."""
    record_lines, work_diff, check_runs, decisions, ungated = _empty_fact_inputs()
    facts = compute_facts(record_lines, work_diff, check_runs, decisions, ungated)
    claim = _make_claim(None)
    checked = _run_fact_check(claim, facts)
    assert _enum_value(_claim_derivation(checked)) == "DIRECT_EXTRACTION"
    assert _claim_fact_assertion(checked) is None
