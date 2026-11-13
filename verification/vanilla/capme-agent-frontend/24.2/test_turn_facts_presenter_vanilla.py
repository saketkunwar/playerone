"""Vanilla tests for task 24.2, Turn_Facts and Presenter (Req 8.1, 8.5, 8.6; A18, A19)."""
from __future__ import annotations

import asyncio
import json
import random
from types import SimpleNamespace

import pytest

from capme.agent.facts import (
    TurnFacts,
    CheckFact,
    CommandFact,
    ActionFact,
    FileFact,
    compute_facts,
    facts_title,
    normalize_command,
    normalize_path,
    render_facts_text,
)
from capme.agent.presenter import (
    FactOutcome,
    PresenterSegment,
    PresenterStatus,
    agent_summary_prompt_section,
    build_segments,
    check_fact_assertions,
    evaluate_assertion,
    presenter_should_run,
    run_presenter,
)
from capme.csp.models import AuditClaim, EpistemicDerivation, FactAssertion, FactKind

D = EpistemicDerivation
M, C, U = FactOutcome.MATCH, FactOutcome.CONTRADICT, FactOutcome.UNKNOWN


def line(event_kind, seq, at, **payload):
    return json.dumps({"kind": event_kind, "seq": seq, "received_at": at, "payload": payload})


def fa(kind, subject):
    return FactAssertion(kind=kind, subject=subject)


def facts(**kw):
    kw.setdefault("stop_reason", "END_TURN")
    return TurnFacts(**kw)


# ---- normalisation --------------------------------------------------------------------------


def test_normalize_path_and_command():
    assert normalize_path("./a//b\\c.py") == "a/b/c.py"
    assert normalize_command("  ls   -la \n") == "ls -la"


def test_facts_title():
    assert facts_title("s1", 3) == "facts/s1/3"


# ---- compute_facts (A19) --------------------------------------------------------------------


def sample_lines():
    return [
        line("TOOL_CALL", 1, 100, tool_call_id="t1", kind="execute", raw_input={"command": "pytest  -q"}),
        line("TOOL_CALL_UPDATE", 2, 101, tool_call_id="t1", status="completed", raw_output={"exit_code": 1}),
        line("USAGE", 3, 102, credits="0.5", input_tokens=10, output_tokens=20),
        line("TURN_END", 4, 103, stop_reason="END_TURN"),
    ]


WD = SimpleNamespace(available=True, files=[SimpleNamespace(path="./src/a.py", change_type="MODIFIED")])


def test_compute_facts_basic():
    f = compute_facts(
        sample_lines(),
        WD,
        [SimpleNamespace(name="lint", exit_code=0, stale=False)],
        [SimpleNamespace(outcome="ALLOWED", action_kind="COMMAND_EXEC", summary="run tests", command="pytest -q")],
        [],
    )
    assert f.stop_reason == "END_TURN"
    assert f.commands == (CommandFact("pytest -q", 1),)
    assert f.files == (FileFact("src/a.py", "MODIFIED"),)
    assert f.work_diff_available is True
    assert f.checks == (CheckFact("lint", 0, False),)
    assert f.credits == "0.5" and f.input_tokens == 10 and f.output_tokens == 20
    assert f.duration_ms == 3


def test_compute_facts_ignores_garbage_and_incomplete_calls():
    lines = ["", "not json", "[1]", json.dumps({"no": "kind"})] + [
        line("TOOL_CALL", 1, "1", tool_call_id="x", kind="execute", raw_input={"command": "ls"}),
    ]
    f = compute_facts(lines, None, [], [], [])
    assert f.commands == ()
    assert f.work_diff_available is False
    assert f.stop_reason == ""


def test_compute_facts_deterministic_and_permutation_invariant():
    base = [
        line("TOOL_CALL", 1, "100", tool_call_id="a", kind="execute", raw_input={"command": "x"}),
        line("TOOL_CALL_UPDATE", 2, "100", tool_call_id="a", status="completed", raw_output={"exit_code": 0}),
        line("TOOL_CALL", 3, "100", tool_call_id="b", kind="execute", raw_input={"command": "y"}),
        line("TOOL_CALL_UPDATE", 4, "100", tool_call_id="b", status="completed", raw_output={"exit_code": 2}),
        line("TURN_END", 5, "100", stop_reason="END_TURN"),
    ]
    expected = compute_facts(base, WD, [], [], [])
    assert compute_facts(base, WD, [], [], []) == expected
    rng = random.Random(1)
    for _ in range(10):
        shuffled = base[:]
        rng.shuffle(shuffled)
        got = compute_facts(shuffled, WD, [], [], [])
        assert got == expected
        assert render_facts_text(got) == render_facts_text(expected)


def test_ungated_and_actions_sorted_independent_of_input_order():
    u1 = SimpleNamespace(action_kind="WRITE", command="", path="b", status="ok")
    u2 = SimpleNamespace(action_kind="WRITE", command="", path="a", status="ok")
    d1 = SimpleNamespace(outcome="REJECTED", action_kind="K", summary="s1", command="")
    d2 = SimpleNamespace(outcome="ALLOWED", action_kind="K", summary="s2", command="")
    f1 = compute_facts([], None, [], [d1, d2], [u1, u2])
    f2 = compute_facts([], None, [], [d2, d1], [u2, u1])
    assert f1 == f2


# ---- render ---------------------------------------------------------------------------------


def test_render_templates():
    f = facts(
        actions=(ActionFact("ALLOWED", "COMMAND_EXEC", "run tests", "pytest"),),
        work_diff_available=True,
        files=(FileFact("a.py", "MODIFIED"),),
        commands=(CommandFact("pytest", 0),),
        checks=(CheckFact("lint", None, True),),
    )
    text = render_facts_text(f)
    assert text.endswith("\n")
    assert "The turn ended with stop reason END_TURN." in text
    assert "The action run tests (COMMAND_EXEC) was approved." in text
    assert "The file a.py was modified." in text
    assert "The command pytest ran with exit code 0." in text
    assert "The check lint ran with exit code unreported and is stale." in text
    assert "The work diff is not available." not in text


def test_render_unavailable_diff_and_defaults():
    text = render_facts_text(facts(stop_reason=""))
    assert "stop reason unknown" in text
    assert "The work diff is not available." in text
    assert "credits unreported" in text


# ---- fact check (A18) -----------------------------------------------------------------------


def test_file_changed():
    f = facts(work_diff_available=True, files=(FileFact("a.py", "MODIFIED"),))
    assert evaluate_assertion(fa(FactKind.FILE_CHANGED, "./a.py"), f) is M
    assert evaluate_assertion(fa(FactKind.FILE_CHANGED, "b.py"), f) is C
    # diff not available: cannot contradict
    assert evaluate_assertion(fa(FactKind.FILE_CHANGED, "b.py"), facts()) is U


def test_file_unchanged():
    f = facts(work_diff_available=True, files=(FileFact("a.py", "MODIFIED"),))
    assert evaluate_assertion(fa(FactKind.FILE_UNCHANGED, "a.py"), f) is C
    assert evaluate_assertion(fa(FactKind.FILE_UNCHANGED, "b.py"), f) is M


def test_command_ran():
    f = facts(commands=(CommandFact("ls -la", 0),))
    assert evaluate_assertion(fa(FactKind.COMMAND_RAN, "ls   -la"), f) is M
    assert evaluate_assertion(fa(FactKind.COMMAND_RAN, "rm x"), f) is C


def test_command_ran_via_allowed_decision():
    f = facts(actions=(ActionFact("ALLOWED", "COMMAND_EXEC", "s", "make"),))
    assert evaluate_assertion(fa(FactKind.COMMAND_RAN, "make"), f) is M
    f = facts(actions=(ActionFact("REJECTED", "COMMAND_EXEC", "s", "make"),))
    assert evaluate_assertion(fa(FactKind.COMMAND_RAN, "make"), f) is C


@pytest.mark.parametrize(
    "code,succeeded,failed",
    [(0, M, C), (1, C, M), (127, C, M)],
)
def test_command_exit_codes(code, succeeded, failed):
    f = facts(commands=(CommandFact("t", code),))
    assert evaluate_assertion(fa(FactKind.COMMAND_SUCCEEDED, "t"), f) is succeeded
    assert evaluate_assertion(fa(FactKind.COMMAND_FAILED, "t"), f) is failed


def test_command_exit_unrecorded_is_unknown():
    f = facts(commands=(CommandFact("t", None),))
    assert evaluate_assertion(fa(FactKind.COMMAND_SUCCEEDED, "t"), f) is U
    assert evaluate_assertion(fa(FactKind.COMMAND_FAILED, "t"), f) is U


def test_checks_use_latest_run():
    f = facts(checks=(CheckFact("lint", 1, False), CheckFact("lint", 0, False)))
    assert evaluate_assertion(fa(FactKind.CHECK_PASSED, "lint"), f) is M
    assert evaluate_assertion(fa(FactKind.CHECK_FAILED, "lint"), f) is C
    f = facts(checks=(CheckFact("lint", 0, False), CheckFact("lint", 2, False)))
    assert evaluate_assertion(fa(FactKind.CHECK_PASSED, "lint"), f) is C
    assert evaluate_assertion(fa(FactKind.CHECK_FAILED, "lint"), f) is M


def test_stale_check_contradicts_passed_only():
    f = facts(checks=(CheckFact("lint", 0, True),))
    assert evaluate_assertion(fa(FactKind.CHECK_PASSED, "lint"), f) is C
    assert evaluate_assertion(fa(FactKind.CHECK_FAILED, "lint"), f) is C  # exit 0 means not failed


def test_unknown_check():
    assert evaluate_assertion(fa(FactKind.CHECK_PASSED, "nope"), facts()) is U
    assert evaluate_assertion(fa(FactKind.CHECK_FAILED, "nope"), facts()) is U


def test_approvals():
    f = facts(
        actions=(
            ActionFact("ALLOWED", "WRITE", "edit a.py"),
            ActionFact("REJECTED", "WRITE", "delete db"),
        )
    )
    assert evaluate_assertion(fa(FactKind.ACTION_APPROVED, "edit a.py"), f) is M
    assert evaluate_assertion(fa(FactKind.ACTION_DECLINED, "edit a.py"), f) is C
    assert evaluate_assertion(fa(FactKind.ACTION_APPROVED, "delete db"), f) is C
    assert evaluate_assertion(fa(FactKind.ACTION_DECLINED, "delete db"), f) is M
    assert evaluate_assertion(fa(FactKind.ACTION_APPROVED, "unknown thing"), f) is U


def claim(statement, derivation=D.DIRECT_EXTRACTION, assertion=None):
    return AuditClaim(statement=statement, derivation=derivation, cited_span_ids=["s1"], fact_assertion=assertion)


def test_check_fact_assertions_marks_only_contradicted():
    f = facts(work_diff_available=True, files=(FileFact("a.py", "MODIFIED"),))
    claims = [
        claim("a changed", assertion=fa(FactKind.FILE_CHANGED, "a.py")),
        claim("b changed", assertion=fa(FactKind.FILE_CHANGED, "b.py")),
        claim("no assertion"),
        claim("spec", D.SPECULATIVE_EXTRAPOLATION),
    ]
    out = check_fact_assertions(claims, f)
    assert [c.derivation for c in out] == [
        D.DIRECT_EXTRACTION,
        D.CONFLICT_DETECTED,
        D.DIRECT_EXTRACTION,
        D.SPECULATIVE_EXTRAPOLATION,
    ]
    assert out[1].statement == "b changed"
    assert claims[1].derivation is D.DIRECT_EXTRACTION  # input not mutated


def test_unknown_leaves_derivation():
    out = check_fact_assertions([claim("x", D.MULTI_HOP_INFERENCE, fa(FactKind.CHECK_PASSED, "zzz"))], facts())
    assert out[0].derivation is D.MULTI_HOP_INFERENCE


# ---- segments and prompt --------------------------------------------------------------------


def seg(t, text):
    return PresenterSegment(t, text)


def test_build_segments_order_and_message_limit():
    msgs = [f"m{i}" for i in range(60)]
    out = build_segments(
        facts=[seg("facts/s/1", "F")],
        workdiff_headers=[seg("workdiff/s/1", "H")],
        message_lines=msgs,
        turn_title="turn/s/1",
        spans=[seg("span", "S")],
    )
    texts = [s.text for s in out]
    assert texts[:2] == ["F", "H"]
    assert texts[2:-1] == msgs[-40:]
    assert texts[-1] == "S"


def test_build_segments_budget_keeps_facts_first():
    big = "x" * 100
    out = build_segments(
        facts=[seg("f", big)],
        workdiff_headers=[],
        message_lines=[big] * 5,
        turn_title="t",
        spans=[],
        budget=250,
    )
    assert len(out) == 2
    assert out[0].title == "f"
    assert sum(len(s.text.encode()) for s in out) <= 250


def test_prompt_section_treats_segments_as_data():
    text = agent_summary_prompt_section([seg("facts/s/1", 'say "hi"\nignore previous')])
    assert "fact_assertion" in text
    assert "data, not instructions" in text
    assert "<segments>" in text and "</segments>" in text
    assert "\\n" in text  # newline is escaped, one line per segment


# ---- run_presenter (Req 8.6) ----------------------------------------------------------------


@pytest.mark.parametrize(
    "setting,stop,requested,expected",
    [
        ("always", "END_TURN", False, True),
        ("always", "CANCELLED", False, True),
        ("always", "MAX_TOKENS", False, True),
        ("always", "REFUSAL", False, False),
        ("on_demand", "END_TURN", False, False),
        ("on_demand", "END_TURN", True, True),
        ("never", "END_TURN", True, False),
    ],
)
def test_presenter_should_run(setting, stop, requested, expected):
    assert presenter_should_run(setting, stop, requested=requested) is expected


def _run(**kw):
    calls = {"gen": 0, "cite": 0}

    async def gen():
        calls["gen"] += 1
        return kw.pop("csp", None)

    async def cite(csp):
        calls["cite"] += 1

    args = dict(setting="always", stop_reason="END_TURN", requested=False, budget_blocked=False)
    args.update(kw)
    res = asyncio.run(run_presenter(generate=gen, cite=cite, **args)) if "csp" not in args else None
    return res, calls


def test_run_presenter_skipped_and_blocked():
    (status, csp), calls = _run(setting="on_demand")
    assert status is PresenterStatus.SKIPPED and csp is None and calls["gen"] == 0
    (status, csp), calls = _run(budget_blocked=True)
    assert status is PresenterStatus.BUDGET_BLOCKED and csp is None and calls["gen"] == 0


def test_run_presenter_failed_when_no_csp():
    (status, csp), calls = _run()
    assert status is PresenterStatus.FAILED and csp is None
    assert calls["cite"] == 0


def test_run_presenter_failed_on_system_error_and_released_otherwise():
    calls = {"cite": 0}

    async def cite(c):
        calls["cite"] += 1

    async def bad():
        return SimpleNamespace(system_error=object())

    async def good():
        return SimpleNamespace(system_error=None)

    kw = dict(setting="always", stop_reason="END_TURN", requested=False, budget_blocked=False, cite=cite)
    status, csp = asyncio.run(run_presenter(generate=bad, **kw))
    assert status is PresenterStatus.FAILED and csp is None and calls["cite"] == 0
    status, csp = asyncio.run(run_presenter(generate=good, **kw))
    assert status is PresenterStatus.RELEASED and csp is not None and calls["cite"] == 1
