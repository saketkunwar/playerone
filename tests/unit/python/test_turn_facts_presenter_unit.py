import asyncio
import json

from capme.agent.facts import compute_facts, render_facts_text
from capme.agent.presenter import (
    FactAssertion, FactKind, FactOutcome, PresenterSegment, PresenterStatus,
    build_segments, evaluate_assertion, presenter_should_run, run_presenter,
)


def _facts():
    line = json.dumps({"kind": "TOOL_CALL", "seq": 1, "received_at": 1, "payload": {
        "tool_call_id": "t", "kind": "execute", "status": "completed",
        "raw_input": {"command": "pytest   -q"}, "raw_output": {"exit_code": 1}}})
    return compute_facts([line], {"available": True, "files": [{"path": "./a.py", "change_type": "ADDED"}]},
                         [{"name": "lint", "exit_code": 0, "stale": True}],
                         [{"outcome": "REJECTED", "action_kind": "FILE_WRITE", "summary": "write b"}], [])


def _ev(kind, subject):
    return evaluate_assertion(FactAssertion(kind=FactKind(kind), subject=subject), _facts())


def test_table():
    assert _ev("FILE_CHANGED", "a.py") is FactOutcome.MATCH
    assert _ev("FILE_CHANGED", "z.py") is FactOutcome.CONTRADICT
    assert _ev("FILE_UNCHANGED", "a.py") is FactOutcome.CONTRADICT
    assert _ev("COMMAND_RAN", "pytest -q") is FactOutcome.MATCH
    assert _ev("COMMAND_SUCCEEDED", "pytest -q") is FactOutcome.CONTRADICT
    assert _ev("COMMAND_FAILED", "pytest -q") is FactOutcome.MATCH
    assert _ev("CHECK_PASSED", "lint") is FactOutcome.CONTRADICT  # stale
    assert _ev("CHECK_FAILED", "nope") is FactOutcome.UNKNOWN
    assert _ev("ACTION_APPROVED", "write b") is FactOutcome.CONTRADICT
    assert _ev("ACTION_DECLINED", "write b") is FactOutcome.MATCH
    assert "pytest -q" in render_facts_text(_facts())


def test_budget_and_gating():
    segs = build_segments(facts=[PresenterSegment("f", "x" * 100)], workdiff_headers=[],
                          message_lines=[], turn_title="t", spans=[PresenterSegment("s", "y" * 30000)])
    assert [s.title for s in segs] == ["f"]
    assert presenter_should_run("always", "END_TURN")
    assert not presenter_should_run("always", "REFUSAL")
    assert not presenter_should_run("on_demand", "END_TURN")
    assert presenter_should_run("on_demand", "REFUSAL", requested=True)


def test_failed_and_blocked():
    async def none():
        return None

    async def cite(_c):
        raise AssertionError

    async def go(blocked):
        return await run_presenter(setting="always", stop_reason="END_TURN", requested=False,
                                   budget_blocked=blocked, generate=none, cite=cite)

    assert asyncio.run(go(False))[0] is PresenterStatus.FAILED
    assert asyncio.run(go(True))[0] is PresenterStatus.BUDGET_BLOCKED
