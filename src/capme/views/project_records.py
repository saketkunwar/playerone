"""Project records for the catch-up report, read from L3 (design A27; Req 27.2, 27.3).

``load_project_records`` turns the stored rows of one Project into the flat records that
``capme.views.project_catalog`` reads. It only reads. It calls no model. Ids that a link follows
start with the agent session id and a colon, so the desk can open the session of a ref:

* turn ``<sid>:<turn_index>``, check run ``<sid>:<check_run_id>``, work diff ``<sid>:<turn_index>:<path>``.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from capme.views.project_catalog import format_instant
from capme.views.report import ProjectSource, ReportStore

Record = dict[str, Any]

_OUTCOMES = {"ALLOWED": "APPROVED", "REJECTED": "DECLINED", "EXPIRED": "EXPIRED", "CANCELLED": "CANCELLED"}
_PENDING = ("RECEIVED", "PROPOSED", "AWAITING", "HELD")


def _iso(ms: int | float | None) -> str | None:
    if ms is None:
        return None
    return format_instant(datetime.fromtimestamp(float(ms) / 1000.0, UTC))


def session_of_ref(ref_id: str) -> str:
    """The agent session id a report link points into (the part before the first colon)."""
    return ref_id.split(":", 1)[0]


def _detail_text(raw: str) -> str:
    try:
        detail = json.loads(raw)
    except ValueError:
        return raw
    if isinstance(detail, dict):
        for key in ("text", "action", "title", "command", "path", "summary"):
            value = detail.get(key)
            if isinstance(value, str) and value:
                return value
        return json.dumps(detail, sort_keys=True)[:200]
    return str(detail)


def load_project_records(db: sqlite3.Connection, project_id: str) -> list[Record]:
    sessions = {
        str(r[0]): (str(r[1]), r[2])
        for r in db.execute(
            "SELECT agent_session_id, status, last_activity_at FROM agent_sessions WHERE project_id = ?",
            (project_id,),
        )
    }
    out: list[Record] = []

    def add(row: Record) -> None:
        out.append(row)

    turn_time: dict[tuple[str, int], int] = {}
    for sid, idx, created in db.execute(
        "SELECT t.agent_session_id, t.turn_index, t.created_at FROM turn_records t"
        " JOIN agent_sessions s ON s.agent_session_id = t.agent_session_id WHERE s.project_id = ?",
        (project_id,),
    ):
        turn_time[(str(sid), int(idx))] = int(created)
        add({"kind": "turn", "id": f"{sid}:{idx}", "project_id": project_id, "session_id": str(sid),
             "ended_at": _iso(created)})

    for sid, idx, available, entries_json in db.execute(
        "SELECT w.agent_session_id, w.turn_index, w.available, w.entries_json FROM work_diffs w"
        " JOIN agent_sessions s ON s.agent_session_id = w.agent_session_id WHERE s.project_id = ?",
        (project_id,),
    ):
        stamp = turn_time.get((str(sid), int(idx)))
        if not available or stamp is None:
            continue
        try:
            data = json.loads(entries_json)
        except ValueError:
            continue
        entries = data.get("entries", []) if isinstance(data, dict) else data
        for entry in entries if isinstance(entries, list) else []:
            if not isinstance(entry, dict) or not entry.get("path"):
                continue
            change = str(entry.get("change_type") or entry.get("change") or "MODIFIED").upper()
            add({"kind": "work_diff", "id": f"{sid}:{idx}:{entry['path']}", "project_id": project_id,
                 "session_id": str(sid), "path": str(entry["path"]),
                 "change": change if change in ("ADDED", "MODIFIED", "DELETED", "RENAMED") else "MODIFIED",
                 "created_at": _iso(stamp)})

    for run_id, sid, name, ended, result, code in db.execute(
        "SELECT check_run_id, agent_session_id, name, ended_at, result, exit_code FROM check_runs"
        " WHERE project_id = ? AND ended_at IS NOT NULL",
        (project_id,),
    ):
        passed = result == "EXITED" and code == 0
        add({"kind": "check_run", "id": f"{sid}:{run_id}", "project_id": project_id, "session_id": str(sid),
             "command": str(name), "status": "pass" if passed else "fail", "finished_at": _iso(ended)})

    for uid, sid, source, detail, created in db.execute(
        "SELECT u.ungated_id, u.agent_session_id, u.source, u.detail_json, u.created_at FROM ungated_actions u"
        " JOIN agent_sessions s ON s.agent_session_id = u.agent_session_id WHERE s.project_id = ?",
        (project_id,),
    ):
        add({"kind": "ungated", "id": str(uid), "project_id": project_id, "session_id": str(sid),
             "action": f"{source}: {_detail_text(str(detail))}", "created_at": _iso(created)})

    for key, sid, state, received, answered, wait in db.execute(
        "SELECT p.request_key, p.agent_session_id, p.state, p.received_at, p.answered_at, w.wait_ms"
        " FROM permission_requests p JOIN agent_sessions s ON s.agent_session_id = p.agent_session_id"
        " LEFT JOIN permission_waits w ON w.request_key = p.request_key WHERE s.project_id = ?",
        (project_id,),
    ):
        pending = state in _PENDING
        row: Record = {"kind": "approval", "id": str(key), "project_id": project_id, "session_id": str(sid),
                       "outcome": "pending" if pending else _OUTCOMES.get(str(state), str(state)),
                       "action": str(key), "created_at": _iso(received if pending else answered)}
        if wait is not None:
            row["wait_seconds"] = float(wait) / 1000.0
        add(row)

    for sid, idx, credits in db.execute(
        "SELECT m.agent_session_id, m.turn_index, m.credits FROM turn_metrics m"
        " JOIN agent_sessions s ON s.agent_session_id = m.agent_session_id WHERE s.project_id = ?",
        (project_id,),
    ):
        stamp = turn_time.get((str(sid), int(idx)))
        if credits is None or stamp is None:
            continue
        add({"kind": "usage", "id": f"{sid}:{idx}", "project_id": project_id, "session_id": str(sid),
             "credits": credits, "created_at": _iso(stamp)})

    for day, metric in db.execute(
        "SELECT local_date, metric FROM budget_warnings WHERE project_id = ?", (project_id,)
    ):
        add({"kind": "budget_warning", "id": f"{day}:{metric}", "project_id": project_id,
             "message": f"Budget {metric} passed its warning level on {day}", "local_date": str(day),
             "created_at": f"{day}T23:59:59.000Z"})

    for sid, (status, activity) in sessions.items():
        if status == "FAILED":
            add({"kind": "session_failed", "id": sid, "project_id": project_id, "session_id": sid,
                 "reason": "failed", "created_at": _iso(activity)})
    return out


def build_report_source(
    l3_path: str | Path, ready: Callable[[], bool]
) -> Callable[[str], ProjectSource | None]:
    """The ``source`` of ``build_reports_router``: opens L3 read-only for each request."""

    def source(project_id: str) -> ProjectSource | None:
        if not ready():
            raise HTTPException(status_code=503, detail="AGENT_DISABLED")
        db = sqlite3.connect(f"file:{Path(l3_path).resolve()}?mode=ro", uri=True, timeout=5)
        try:
            row = db.execute(
                "SELECT created_at FROM projects WHERE project_id = ?", (project_id,)
            ).fetchone()
            if row is None:
                return None
            return ProjectSource(records=list[Mapping[str, Any]](load_project_records(db, project_id)), created_at=_iso(row[0]))
        finally:
            db.close()

    return source


class LazyReportStore(ReportStore):
    """A ReportStore on the L3 file that connects on first use, after the L3 migrations ran."""

    def __init__(self, path: str | Path) -> None:  # noqa: D107 - connects lazily
        self._path = path
        self._real: ReportStore | None = None

    def _get(self) -> ReportStore:
        if self._real is None:
            self._real = ReportStore(self._path)
        return self._real

    def close(self) -> None:
        if self._real is not None:
            self._real.close()

    def insert(self, row: Any) -> None:
        self._get().insert(row)

    def get(self, report_id: str) -> dict[str, Any] | None:
        return self._get().get(report_id)

    def list(self, project_id: str) -> list[dict[str, Any]]:
        return self._get().list(project_id)

    def get_marker(self, project_id: str, client_id: str) -> dict[str, str] | None:
        return self._get().get_marker(project_id, client_id)

    def advance_marker(self, project_id: str, client_id: str, instant: datetime) -> dict[str, str]:
        return self._get().advance_marker(project_id, client_id, instant)


class LazyBudget:
    """The agent stack's BudgetGuard, looked up at request time (the stack exists after startup)."""

    def __init__(self, get_stack: Callable[[], Any]) -> None:
        self._get_stack = get_stack

    def _guard(self) -> Any:
        stack = self._get_stack()
        return None if stack is None else stack.budget

    def exhausted(self, project: Any, backend: str) -> bool:
        guard = self._guard()
        return bool(guard.exhausted(project, backend)) if guard is not None else False

    async def record_muse_usage(self, project_id: Any, input_tokens: int, output_tokens: int) -> None:
        guard = self._guard()
        if guard is not None:
            await guard.record_muse_usage(project_id, input_tokens, output_tokens)
