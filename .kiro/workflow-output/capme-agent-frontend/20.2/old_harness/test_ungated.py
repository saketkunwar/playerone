"""Locked properties for the ungated-action detector.

# Feature: capme-agent-frontend, Property A12: Ungated detection is complete and sound
# Feature: capme-agent-frontend, Property A32: Every completed state-changing tool call is classified exactly once

The detector is deterministic and does not use Jev, so this harness supplies a
small deterministic Autonomy_Policy double.  It deliberately exercises the
turn-end boundary: the detector sees final tool-call statuses, decisions made
in the turn, and the Work_Diff.
"""

from __future__ import annotations

from dataclasses import dataclass
from fnmatch import fnmatchcase
from typing import Any, Iterable, Mapping

import hypothesis.strategies as st
from hypothesis import given, settings

from capme.agent import ungated


MUTATING_KINDS = frozenset({"edit", "delete", "move", "execute", "fetch"})
CLASSIFICATIONS = frozenset({"BRIDGE_APPROVED", "POLICY_ALLOWED", "UNGATED"})


@dataclass(frozen=True)
class Case:
    autonomy: str
    tool_calls: list[dict[str, Any]]
    decisions: list[dict[str, Any]]
    work_diff: list[dict[str, str]]
    diff_ignore: list[str]
    policy_allowed: frozenset[str]
    hard_stops: frozenset[str]
    approved_targets: frozenset[str]
    policy_targets: frozenset[str]
    approved_command: bool
    policy_command: bool


class PolicyDouble:
    """Deterministic policy used to make the A12/A32 oracle executable."""

    def __init__(self, case: Case) -> None:
        self.case = case

    def decide(self, action: Any, *_: Any, **__: Any) -> str:
        call_id = _value(action, "tool_call_id", "call_id", "id", default="")
        if call_id in self.case.hard_stops:
            return "DENY"
        if self.case.autonomy in {"ROUTINE", "YOLO"} and call_id in self.case.policy_allowed:
            return "ALLOW"
        return "ASK"

    def is_hard_stop(self, action: Any, *_: Any, **__: Any) -> bool:
        call_id = _value(action, "tool_call_id", "call_id", "id", default="")
        return call_id in self.case.hard_stops


def _value(value: Any, *names: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        for name in names:
            if name in value:
                return value[name]
    for name in names:
        if hasattr(value, name):
            return getattr(value, name)
    return default


def _records(value: Any, name: str) -> list[Any]:
    if isinstance(value, Mapping):
        value = value.get(name, [])
    else:
        value = getattr(value, name, [])
    if isinstance(value, Mapping):
        return [dict(tool_call_id=key, classification=item) for key, item in value.items()]
    return list(value)


def _classification_map(result: Any) -> dict[str, str]:
    records = _records(result, "classifications")
    output: dict[str, str] = {}
    for record in records:
        call_id = _value(record, "tool_call_id", "call_id", "id")
        classification = _value(record, "classification", "class")
        assert call_id is not None
        assert classification is not None
        assert call_id not in output, "a completed tool call was classified more than once"
        output[str(call_id)] = str(classification)
    return output


def _ungated_records(result: Any) -> list[Any]:
    return _records(result, "ungated")


def _record_source(record: Any) -> str:
    return str(_value(record, "source", "kind", default=""))


def _record_detail(record: Any) -> str:
    return str(_value(record, "tool_call_id", "call_id", "path", "target", "detail", default=""))


def _expected_classification(case: Case, call: Mapping[str, Any]) -> str | None:
    if call["kind"] not in MUTATING_KINDS or call["status"] != "completed":
        return None
    call_id = str(call["tool_call_id"])
    if any(
        decision.get("tool_call_id") == call_id and decision.get("decision") == "ALLOWED"
        for decision in case.decisions
    ):
        return "BRIDGE_APPROVED"
    if case.autonomy in {"ROUTINE", "YOLO"} and call_id in case.policy_allowed:
        return "POLICY_ALLOWED"
    return "UNGATED"


def _expected_ungated(case: Case) -> set[tuple[str, str]]:
    expected: set[tuple[str, str]] = set()
    for call in case.tool_calls:
        classification = _expected_classification(case, call)
        call_id = str(call["tool_call_id"])
        # Hard stops are independently Ungated, including a call that was
        # incorrectly reported as bridge-approved or policy-allowed.
        if (
            call_id in case.hard_stops
            and call["kind"] in MUTATING_KINDS
            and call["status"] == "completed"
        ) or classification == "UNGATED":
            expected.add(("tool_call", call_id))

    command_explains = case.approved_command or (
        case.autonomy in {"ROUTINE", "YOLO"} and case.policy_command
    )
    for changed in case.work_diff:
        path = changed["path"]
        if any(fnmatchcase(path, pattern) for pattern in case.diff_ignore):
            continue
        if path in case.approved_targets:
            continue
        if case.autonomy in {"ROUTINE", "YOLO"} and path in case.policy_targets:
            continue
        if not command_explains:
            expected.add(("work_diff", path))
    return expected


def _actual_ungated(result: Any) -> set[tuple[str, str]]:
    actual: set[tuple[str, str]] = set()
    for record in _ungated_records(result):
        source = _record_source(record)
        detail = _record_detail(record)
        if source in {"tool_call", "tool-call", "tool"}:
            actual.add(("tool_call", detail))
        elif source in {"work_diff", "work-diff", "diff"}:
            actual.add(("work_diff", detail))
        else:
            # The source is part of the public Ungated_Action contract.  Keep
            # this assertion strict rather than silently accepting omissions.
            raise AssertionError(f"unknown Ungated_Action source: {source!r}")
    return actual


def _invoke(case: Case) -> Any:
    detector = getattr(ungated, "detect_ungated_actions", None)
    assert callable(detector), "agent.ungated must expose detect_ungated_actions"
    project = {
        "autonomy": case.autonomy,
        "diff_ignore": list(case.diff_ignore),
        "critical_scopes": [],
    }
    return detector(
        tool_calls=case.tool_calls,
        decisions=case.decisions,
        work_diff=case.work_diff,
        project=project,
        policy=PolicyDouble(case),
    )


@st.composite
def cases(draw: st.DrawFn) -> Case:
    autonomy = draw(st.sampled_from(["ASK", "ROUTINE", "YOLO"]))
    count = draw(st.integers(min_value=0, max_value=8))
    ids = [f"call-{index}" for index in range(count)]
    path_strategy = st.from_regex(r"[a-z][a-z0-9_/.-]{0,15}", fullmatch=True)
    calls: list[dict[str, Any]] = []
    for call_id in ids:
        calls.append(
            {
                "tool_call_id": call_id,
                "kind": draw(st.sampled_from(sorted(MUTATING_KINDS | {"read", "search"}))),
                "status": draw(st.sampled_from(["completed", "failed", "running"])),
                "target": draw(path_strategy),
            }
        )

    approved_ids = draw(st.sets(st.sampled_from(ids), max_size=count)) if ids else set()
    decisions = [
        {
            "tool_call_id": call_id,
            "decision": "ALLOWED",
            "action_kind": "FILE_WRITE",
            "target": f"target/{call_id}",
        }
        for call_id in sorted(approved_ids)
    ]
    paths = draw(st.lists(path_strategy, unique=True, max_size=8))
    ignores = draw(
        st.lists(
            st.sampled_from(["*.log", "build/**", "tmp/*", "ignored.txt"]),
            unique=True,
            max_size=4,
        )
    )
    approved_targets = (
        frozenset(draw(st.sets(st.sampled_from(paths), max_size=len(paths))))
        if paths
        else frozenset()
    )
    policy_targets = (
        frozenset(draw(st.sets(st.sampled_from(paths), max_size=len(paths))))
        if paths
        else frozenset()
    )
    policy_allowed = (
        frozenset(draw(st.sets(st.sampled_from(ids), max_size=count)))
        if ids
        else frozenset()
    )
    hard_stops = (
        frozenset(draw(st.sets(st.sampled_from(ids), max_size=count)))
        if ids
        else frozenset()
    )
    return Case(
        autonomy=autonomy,
        tool_calls=calls,
        decisions=decisions,
        work_diff=[{"path": path, "change": "MODIFIED"} for path in paths],
        diff_ignore=ignores,
        policy_allowed=policy_allowed,
        hard_stops=hard_stops,
        approved_targets=approved_targets,
        policy_targets=policy_targets,
        approved_command=draw(st.booleans()),
        policy_command=draw(st.booleans()),
    )


# Feature: capme-agent-frontend, Property A12: Ungated detection is complete and sound
@given(case=cases())
@settings(max_examples=120, deadline=None)
def test_a12_ungated_detection_is_complete_and_sound(case: Case) -> None:
    result = _invoke(case)
    expected = {
        call_id: classification
        for call in case.tool_calls
        if (classification := _expected_classification(case, call)) is not None
        for call_id in [str(call["tool_call_id"])]
    }
    actual = _classification_map(result)

    assert actual == expected
    assert set(actual.values()) <= CLASSIFICATIONS
    assert _actual_ungated(result) == _expected_ungated(case)


# Feature: capme-agent-frontend, Property A32: Every completed state-changing tool call is classified exactly once
@given(case=cases().filter(lambda item: item.autonomy in {"ROUTINE", "YOLO"}))
@settings(max_examples=120, deadline=None)
def test_a32_completed_state_changing_calls_are_classified_exactly_once(case: Case) -> None:
    result = _invoke(case)
    classifications = _classification_map(result)
    expected = {
        str(call["tool_call_id"]): classification
        for call in case.tool_calls
        if (classification := _expected_classification(case, call)) is not None
    }

    # Non-mutating and non-completed calls have no classification.  Every
    # completed state-changing call has exactly one of the three outcomes.
    assert classifications == expected
    assert set(classifications.values()) <= CLASSIFICATIONS
    assert len(classifications) == len(set(classifications))

    # A Hard_Stop is always recorded as Ungated, even if a stale or bypassed
    # approval record claims to have allowed the call.
    for call_id in case.hard_stops:
        call = next(call for call in case.tool_calls if call["tool_call_id"] == call_id)
        if call["kind"] in MUTATING_KINDS and call["status"] == "completed":
            assert ("tool_call", call_id) in _actual_ungated(result)

    # Policy-allowed calls are classified, but do not produce an ungated
    # notice/action of their own.
    for call_id, classification in classifications.items():
        if classification == "POLICY_ALLOWED":
            assert ("tool_call", call_id) not in _actual_ungated(result)
