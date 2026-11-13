"""Ungated action detection (component A7; Req 10.1 to 10.5, 25.8 to 25.10, 25.13).

Pure, deterministic functions. They see the final tool-call statuses, the Permission_Bridge
decisions of the turn, the Work_Diff and the Project settings, and return the classification of
every completed state-changing tool call plus the Ungated_Actions to record. No I/O, no LLM.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from fnmatch import fnmatchcase
from typing import Any, Iterable, Mapping, Sequence

MUTATING_KINDS = frozenset({"edit", "delete", "move", "execute", "fetch"})
_AUTONOMOUS = frozenset({"ROUTINE", "YOLO"})
_FILE_ACTIONS = frozenset({"FILE_WRITE", "FILE_DELETE", "FILE_MOVE"})
_KIND_TO_ACTION = {"edit": "FILE_WRITE", "delete": "FILE_DELETE", "move": "FILE_MOVE"}

UNGATED_ACTION = "UNGATED_ACTION"
ALERT_CONFLICT = "ALERT_CONFLICT"
RUN_FINISHED = "RUN_FINISHED"
RUN_NEEDS_YOU = "RUN_NEEDS_YOU"
TURN_TIME_LIMIT = "TURN_TIME_LIMIT"
AGENT_QUESTION = "AGENT_QUESTION"


class Classification(StrEnum):
    BRIDGE_APPROVED = "BRIDGE_APPROVED"
    POLICY_ALLOWED = "POLICY_ALLOWED"
    UNGATED = "UNGATED"


@dataclass(frozen=True)
class CallClassification:
    tool_call_id: str
    classification: str


@dataclass(frozen=True)
class _UngatedBase:
    source: str
    reason: str = "UNGATED"  # UNGATED, HARD_STOP or CRITICAL_SCOPE
    defer_reason: str = UNGATED_ACTION
    ledger_status: str = "PINNED_UNRESOLVED"
    notice_code: str = UNGATED_ACTION
    earcon: str = ALERT_CONFLICT


@dataclass(frozen=True)
class ToolCallUngated(_UngatedBase):
    tool_call_id: str = ""


@dataclass(frozen=True)
class WorkDiffUngated(_UngatedBase):
    path: str = ""


UngatedRecord = ToolCallUngated | WorkDiffUngated


@dataclass(frozen=True)
class DetectionResult:
    classifications: list[CallClassification] = field(default_factory=list)
    ungated: list[UngatedRecord] = field(default_factory=list)


def _get(value: Any, *names: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        for name in names:
            if name in value:
                return value[name]
        return default
    for name in names:
        if hasattr(value, name):
            return getattr(value, name)
    return default


def _text(value: Any) -> str:
    return str(getattr(value, "value", value))


def _matches_any(path: str, patterns: Iterable[str]) -> bool:
    return any(fnmatchcase(path, p) for p in patterns)


def _policy_verdict(policy: Any, call: Mapping[str, Any]) -> tuple[bool, bool]:
    """Return (allowed, hard_stop) for one tool call under the turn's Autonomy_Policy."""
    raw = policy.decide(call)
    verdict = _text(_get(raw, "decision", default=raw))
    rule = str(_get(raw, "rule", default=""))
    hard = verdict == "DENY" or rule.startswith("hard_stop")
    is_hard_stop = getattr(policy, "is_hard_stop", None)
    if callable(is_hard_stop) and is_hard_stop(call):
        hard = True
    return verdict == "ALLOW" and not hard, hard


def detect_ungated_actions(
    *,
    tool_calls: Sequence[Mapping[str, Any]],
    decisions: Sequence[Mapping[str, Any]],
    work_diff: Sequence[Mapping[str, Any]],
    project: Mapping[str, Any],
    policy: Any,
) -> DetectionResult:
    """Classify the turn's completed state-changing calls and list its Ungated_Actions."""
    autonomy = _text(_get(project, "autonomy", default="ASK"))
    autonomous = autonomy in _AUTONOMOUS
    diff_ignore = list(_get(project, "diff_ignore", default=[]) or [])
    critical = list(_get(project, "critical_scopes", default=[]) or [])

    allowed = [d for d in decisions if _text(_get(d, "decision")) == "ALLOWED"]
    approved_ids = {str(_get(d, "tool_call_id")) for d in allowed}
    approved_targets = {
        str(_get(d, "target")) for d in allowed if _text(_get(d, "action_kind")) in _FILE_ACTIONS
    }
    approved_command = any(_text(_get(d, "action_kind")) == "COMMAND_EXEC" for d in allowed)

    classes: list[CallClassification] = []
    ungated: list[UngatedRecord] = []
    policy_targets: set[str] = set()
    policy_command = False
    for call in tool_calls:
        kind = _text(call.get("kind"))
        if kind not in MUTATING_KINDS or _text(call.get("status")) != "completed":
            continue
        call_id = str(call["tool_call_id"])
        allow, hard = _policy_verdict(policy, call) if autonomous else (False, False)
        if call_id in approved_ids:
            label = Classification.BRIDGE_APPROVED
        elif allow:
            label = Classification.POLICY_ALLOWED
        else:
            label = Classification.UNGATED
        classes.append(CallClassification(call_id, label.value))
        if label is Classification.POLICY_ALLOWED:
            if kind == "execute":
                policy_command = True
            elif kind in _KIND_TO_ACTION:
                policy_targets.add(str(call.get("target", "")))
        if label is Classification.UNGATED:
            ungated.append(ToolCallUngated("tool_call", tool_call_id=call_id))
        elif hard:
            ungated.append(ToolCallUngated("tool_call", reason="HARD_STOP", tool_call_id=call_id))

    # A Policy_Allowed command explains changes, but never inside a critical scope (25.8).
    command_explains = approved_command or (autonomous and policy_command)
    for entry in work_diff:
        path = str(_get(entry, "path"))
        if _matches_any(path, diff_ignore):
            continue
        if path in approved_targets or (autonomous and path in policy_targets):
            continue
        in_critical = autonomous and _matches_any(path, critical)
        if in_critical:
            if not approved_command:
                ungated.append(WorkDiffUngated("work_diff", reason="CRITICAL_SCOPE", path=path))
            continue
        if not command_explains:
            ungated.append(WorkDiffUngated("work_diff", path=path))
    return DetectionResult(classes, ungated)


def should_suspend(project: Mapping[str, Any]) -> bool:
    """Req 10.4 and 10.5: `suspend` (default) blocks further prompts, `alert` continues."""
    return _text(_get(project, "on_ungated", default="suspend")) != "alert"


def prompts_blocked(unresolved_ungated_entries: int, project: Mapping[str, Any]) -> bool:
    return should_suspend(project) and unresolved_ungated_entries > 0


def ends_with_question(final_message: str) -> bool:
    lines = [line.strip() for line in final_message.splitlines() if line.strip()]
    return bool(lines) and lines[-1].endswith("?")


def turn_end_notice(
    *, autonomy: str, stop_reason: str, queue_empty: bool, final_message: str
) -> dict[str, str] | None:
    """Req 25.9 and 25.13: fixed RUN_FINISHED or RUN_NEEDS_YOU notice, never agent text."""
    if autonomy not in _AUTONOMOUS or not queue_empty:
        return None
    if stop_reason == "END_TURN" and ends_with_question(final_message):
        return {"code": RUN_NEEDS_YOU, "reason": AGENT_QUESTION}
    return {"code": RUN_FINISHED}


def turn_time_exceeded(
    *, autonomy: str, elapsed_s: float, waiting_on_user_s: float, max_turn_min: int
) -> bool:
    """Req 25.10: turn limit, not counting WAITING_ON_USER time."""
    if autonomy not in _AUTONOMOUS:
        return False
    return (elapsed_s - waiting_on_user_s) > max_turn_min * 60
