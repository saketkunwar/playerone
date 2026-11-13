"""Locked property harness for A7 Ungated_Action detection.

Property IR, derived from Req 10.1 and 10.2 and Req 25.8/25.12:

* A12: each final, completed state-changing tool call is classified exactly once.
  A bridge ALLOWED decision wins; at ROUTINE/YOLO a policy ALLOW is next; all
  remaining mutating completions are UNGATED. At ROUTINE/YOLO a Hard_Stop is
  also recorded, including when a bridge approval was incorrectly present.
  ASK does not create a Hard_Stop record.
* A12: each Work_Diff path is ignored, covered by an approved file target,
  covered by a Policy_Allowed edit/delete/move target, or explained by an
  approved command. At ROUTINE/YOLO a Policy_Allowed command does not explain
  a path inside a configured critical scope. Uncovered paths are recorded.
* A32: no completed state-changing tool call is omitted or classified twice.

The policy double obeys the amended A7 contract: Hard_Stop and
policy_allowed are disjoint, and a Hard_Stop always returns DENY.
"""

from __future__ import annotations

from dataclasses import dataclass
from fnmatch import fnmatchcase
from typing import Any, Mapping
import tempfile

import hypothesis.strategies as st
from hypothesis import given, settings

from capme.agent import ungated


MUTATING_KINDS = frozenset({"edit", "delete", "move", "execute", "fetch"})
CLASSIFICATIONS = frozenset({"BRIDGE_APPROVED", "POLICY_ALLOWED", "UNGATED"})
AUTONOMOUS = frozenset({"ROUTINE", "YOLO"})
FILE_ACTIONS = {
    "edit": "FILE_WRITE",
    "delete": "FILE_DELETE",
    "move": "FILE_MOVE",
}


@dataclass(frozen=True)
class Case:
    tool_calls: list[dict[str, str]]
    decisions: list[dict[str, str]]
    work_diff: list[dict[str, str]]
    project: dict[str, Any]
    policy_allowed: frozenset[str]
    hard_stops: frozenset[str]


class PolicyDouble:
    """Observable Autonomy_Policy double for the detector's pure interface."""

    def __init__(self, case: Case) -> None:
        self.autonomy = str(case.project["autonomy"])
        self.policy_allowed = case.policy_allowed
        self.hard_stops = case.hard_stops

    def decide(self, action: Any, *_: Any, **__: Any) -> str:
        call_id = str(_value(action, "tool_call_id", "call_id", "id", default=""))
        if call_id in self.hard_stops:
            return "DENY"
        if self.autonomy in AUTONOMOUS and call_id in self.policy_allowed:
            return "ALLOW"
        return "ASK"

    def is_hard_stop(self, action: Any, *_: Any, **__: Any) -> bool:
        call_id = str(_value(action, "tool_call_id", "call_id", "id", default=""))
        return call_id in self.hard_stops


def _value(value: Any, *names: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        for name in names:
            if name in value:
                return value[name]
    for name in names:
        if hasattr(value, name):
            return getattr(value, name)
    return default


def _classification_map(result: Any) -> dict[str, str]:
    records = list(getattr(result, "classifications", []))
    output: dict[str, str] = {}
    for record in records:
        call_id = str(_value(record, "tool_call_id", "call_id", "id"))
        label = str(_value(record, "classification", "class"))
        assert call_id not in output, "a completed tool call was classified more than once"
        output[call_id] = label
    return output


def _ungated_identities(result: Any) -> set[tuple[str, str]]:
    identities: set[tuple[str, str]] = set()
    for record in list(getattr(result, "ungated", [])):
        source = str(_value(record, "source", "kind", default=""))
        if source in {"tool_call", "tool-call", "tool"}:
            detail = str(_value(record, "tool_call_id", "call_id", "id", default=""))
            identities.add(("tool_call", detail))
        elif source in {"work_diff", "work-diff", "diff"}:
            detail = str(_value(record, "path", "target", "detail", default=""))
            identities.add(("work_diff", detail))
        else:
            raise AssertionError(f"unknown Ungated_Action source: {source!r}")
    return identities


def _expected_classifications(case: Case) -> dict[str, str]:
    approved_ids = {
        str(decision["tool_call_id"])
        for decision in case.decisions
        if decision["decision"] == "ALLOWED"
    }
    expected: dict[str, str] = {}
    for call in case.tool_calls:
        if call["kind"] not in MUTATING_KINDS or call["status"] != "completed":
            continue
        call_id = call["tool_call_id"]
        if call_id in approved_ids:
            expected[call_id] = "BRIDGE_APPROVED"
        elif case.project["autonomy"] in AUTONOMOUS and call_id in case.policy_allowed:
            expected[call_id] = "POLICY_ALLOWED"
        else:
            expected[call_id] = "UNGATED"
    return expected


def _expected_ungated(case: Case) -> set[tuple[str, str]]:
    expected: set[tuple[str, str]] = set()
    classifications = _expected_classifications(case)
    approved_ids = {
        str(decision["tool_call_id"])
        for decision in case.decisions
        if decision["decision"] == "ALLOWED"
    }
    approved_targets = {
        decision["target"]
        for decision in case.decisions
        if decision["decision"] == "ALLOWED"
        and decision["action_kind"] in {"FILE_WRITE", "FILE_DELETE", "FILE_MOVE"}
    }
    approved_command = any(
        decision["decision"] == "ALLOWED"
        and decision["action_kind"] == "COMMAND_EXEC"
        for decision in case.decisions
    )
    autonomous = case.project["autonomy"] in AUTONOMOUS
    critical_scopes = case.project["critical_scopes"]

    for call in case.tool_calls:
        call_id = call["tool_call_id"]
        if call_id not in classifications:
            continue
        if classifications[call_id] == "UNGATED":
            expected.add(("tool_call", call_id))
        if autonomous and call_id in case.hard_stops:
            expected.add(("tool_call", call_id))

    policy_targets = {
        call["target"]
        for call in case.tool_calls
        if call["tool_call_id"] in classifications
        and classifications[call["tool_call_id"]] == "POLICY_ALLOWED"
        and call["kind"] in FILE_ACTIONS
    }
    policy_command = any(
        call["tool_call_id"] in classifications
        and classifications[call["tool_call_id"]] == "POLICY_ALLOWED"
        and call["kind"] == "execute"
        for call in case.tool_calls
    )
    command_explains = approved_command or (autonomous and policy_command)

    for changed in case.work_diff:
        path = changed["path"]
        if any(fnmatchcase(path, pattern) for pattern in case.project["diff_ignore"]):
            continue
        if path in approved_targets or (autonomous and path in policy_targets):
            continue
        in_critical = autonomous and any(
            fnmatchcase(path, pattern) for pattern in critical_scopes
        )
        if in_critical:
            # An approved command explains a critical-scope change. A policy-
            # allowed command does not, as required by Req 25.8.
            if not approved_command:
                expected.add(("work_diff", path))
            continue
        if not command_explains:
            expected.add(("work_diff", path))
    return expected


def _invoke(case: Case) -> Any:
    detector = getattr(ungated, "detect_ungated_actions", None)
    assert callable(detector), "agent.ungated must expose detect_ungated_actions"
    # Keep each generated example isolated, as the locked harness convention
    # requires. The detector is pure and does not need to create files.
    with tempfile.TemporaryDirectory():
        return detector(
            tool_calls=case.tool_calls,
            decisions=case.decisions,
            work_diff=case.work_diff,
            project=case.project,
            policy=PolicyDouble(case),
        )


@st.composite
def cases(draw: st.DrawFn) -> Case:
    path = st.from_regex(r"[a-z][a-z0-9_/-]{0,14}", fullmatch=True)
    autonomy = draw(st.sampled_from(["ASK", "ROUTINE", "YOLO"]))
    count = draw(st.integers(min_value=0, max_value=8))
    ids = [f"call-{index}" for index in range(count)]
    kinds = draw(
        st.lists(
            st.sampled_from(sorted(MUTATING_KINDS | {"read", "search"})),
            min_size=count,
            max_size=count,
        )
    )
    statuses = draw(
        st.lists(
            st.sampled_from(["completed", "failed", "running"]),
            min_size=count,
            max_size=count,
        )
    )
    targets = draw(st.lists(path, min_size=count, max_size=count))
    tool_calls = [
        {
            "tool_call_id": call_id,
            "kind": kind,
            "status": status,
            "target": target,
        }
        for call_id, kind, status, target in zip(ids, kinds, statuses, targets)
    ]

    approved_ids = draw(st.sets(st.sampled_from(ids), max_size=count)) if ids else set()
    hard_stops = draw(st.sets(st.sampled_from(ids), max_size=count)) if ids else set()
    policy_pool = [call_id for call_id in ids if call_id not in hard_stops]
    policy_allowed = (
        draw(st.sets(st.sampled_from(policy_pool), max_size=len(policy_pool)))
        if policy_pool
        else set()
    )

    decisions: list[dict[str, str]] = []
    by_id = {call["tool_call_id"]: call for call in tool_calls}
    for call_id in sorted(approved_ids):
        call = by_id[call_id]
        action_kind = FILE_ACTIONS.get(call["kind"], "COMMAND_EXEC" if call["kind"] == "execute" else "NETWORK")
        decisions.append(
            {
                "tool_call_id": call_id,
                "decision": "ALLOWED",
                "action_kind": action_kind,
                "target": call["target"],
            }
        )

    diff_paths = draw(st.lists(path, unique=True, max_size=8))
    approved_extra_targets = (
        draw(st.sets(st.sampled_from(diff_paths), max_size=len(diff_paths)))
        if diff_paths
        else set()
    )
    for index, target in enumerate(sorted(approved_extra_targets)):
        decisions.append(
            {
                "tool_call_id": f"bridge-file-{index}",
                "decision": "ALLOWED",
                "action_kind": "FILE_WRITE",
                "target": target,
            }
        )
    if draw(st.booleans()):
        decisions.append(
            {
                "tool_call_id": "bridge-command",
                "decision": "ALLOWED",
                "action_kind": "COMMAND_EXEC",
                "target": "check-command",
            }
        )

    diff_ignore = draw(
        st.lists(
            st.sampled_from(["*.log", "build/**", "tmp/*", "ignored.txt"]),
            unique=True,
            max_size=4,
        )
    )
    critical_scopes = draw(
        st.lists(
            st.sampled_from(["critical/**", "secret/*", "prod/**"]),
            unique=True,
            max_size=3,
        )
    )
    return Case(
        tool_calls=tool_calls,
        decisions=decisions,
        work_diff=[{"path": item, "change": "MODIFIED"} for item in diff_paths],
        project={
            "autonomy": autonomy,
            "diff_ignore": diff_ignore,
            "critical_scopes": critical_scopes,
        },
        policy_allowed=frozenset(policy_allowed),
        hard_stops=frozenset(hard_stops),
    )


# Feature: capme-agent-frontend, Property A12: Ungated detection is complete and sound
@given(case=cases())
@settings(max_examples=200, deadline=None)
def test_a12_ungated_detection_is_complete_and_sound(case: Case) -> None:
    result = _invoke(case)
    expected_classifications = _expected_classifications(case)
    actual_classifications = _classification_map(result)

    assert actual_classifications == expected_classifications
    assert set(actual_classifications.values()) <= CLASSIFICATIONS
    assert len(actual_classifications) == len(
        list(getattr(result, "classifications", []))
    )
    assert _ungated_identities(result) == _expected_ungated(case)


# Feature: capme-agent-frontend, Property A32: Every completed state-changing tool call is classified exactly once
@given(case=cases().filter(lambda item: item.project["autonomy"] in AUTONOMOUS))
@settings(max_examples=200, deadline=None)
def test_a32_completed_state_changing_calls_are_classified_exactly_once(case: Case) -> None:
    result = _invoke(case)
    classifications = _classification_map(result)
    expected = _expected_classifications(case)

    assert classifications == expected
    assert set(classifications.values()) <= CLASSIFICATIONS
    assert len(classifications) == len(set(classifications))
    assert len(classifications) == len(list(getattr(result, "classifications", [])))

    # Every autonomous Hard_Stop completion is recorded, even if a stale
    # bridge decision also claims to have approved it.
    for call in case.tool_calls:
        if (
            call["tool_call_id"] in case.hard_stops
            and call["kind"] in MUTATING_KINDS
            and call["status"] == "completed"
        ):
            assert ("tool_call", call["tool_call_id"]) in _ungated_identities(result)

    # Policy_Allowed calls are classified, but do not create an ungated record
    # unless the call is also a Hard_Stop (which the strategy forbids).
    for call_id, classification in classifications.items():
        if classification == "POLICY_ALLOWED":
            assert ("tool_call", call_id) not in _ungated_identities(result)
