"""A real ``session/request_permission`` carries only the tool call id and title (task 23 finding).

``kind``, ``rawInput`` and ``locations`` arrive with the earlier ``tool_call`` event, so the
orchestrator fills them in before it builds the Agent_Action. Without them every request would be
an OTHER action at HIGH_CRITICAL.
"""
from __future__ import annotations

from pathlib import Path

from capme.agent.orchestrator import OsFs, TurnGuard
from capme.agent.orchestrator import AgentOrchestrator as Orch
from capme.agent.permission import ActionKind, build_action
from capme.agent.projects import Project


def _guard(calls: dict[str, dict[str, object]]) -> TurnGuard:
    project = Project(
        project_id="00000000-0000-4000-8000-000000000001",  # type: ignore[arg-type]
        name="p", root="/tmp/r", created_at=1, updated_at=1,
    )
    return TurnGuard(
        project=project, policy=None, profile_sha256="", backend="kiro",
        started=0.0, last_tick=0.0, tool_calls=calls,
    )


REQUEST = {"toolCallId": "t1", "title": "Write File", "kind": None, "rawInput": None, "locations": None}
KNOWN = {
    "t1": {
        "tool_call_id": "t1", "kind": "edit", "title": "old", "status": "pending",
        "raw_input": {"path": "/tmp/r/a.txt", "text": "hi"}, "locations": [{"path": "/tmp/r/a.txt"}],
    }
}


def test_empty_fields_are_filled_from_the_earlier_tool_call() -> None:
    merged = Orch._with_known_call(_guard(KNOWN), REQUEST)
    assert merged["kind"] == "edit" and merged["rawInput"] == {"path": "/tmp/r/a.txt", "text": "hi"}
    assert merged["locations"] == [{"path": "/tmp/r/a.txt"}]
    assert merged["title"] == "Write File"  # a field the request carries is kept
    action = build_action({"tool_call": merged}, Path("/tmp/r"), OsFs())
    assert action.action_kind is ActionKind.FILE_WRITE


def test_request_alone_is_an_other_action() -> None:
    action = build_action({"tool_call": REQUEST}, Path("/tmp/r"), OsFs())
    assert action.action_kind is ActionKind.OTHER


def test_unknown_call_or_no_guard_leaves_the_request_unchanged() -> None:
    assert Orch._with_known_call(_guard({}), REQUEST) == REQUEST
    assert Orch._with_known_call(None, REQUEST) == REQUEST
