"""Project records for the catch-up report, read from L3 (design A27; Req 27.2, 27.3).

``load_project_records`` turns the stored rows of one Project into the flat records that
``capme.views.project_catalog`` reads. It only reads. It calls no model. Ids that a link follows
start with the agent session id and a colon, so the desk can open the session of a ref:

* turn ``<sid>:<turn_index>``, check run ``<sid>:<check_run_id>``, work diff ``<sid>:<turn_index>:<path>``.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from capme.agent.facts import compute_facts
from capme.agent.wrapup import extract_summary
from capme.views.project_catalog import format_instant
from capme.views.turn_text import clip as _clip
from capme.views.turn_text import dict_of as _dict
from capme.views.turn_text import final_message as _final_message
from capme.views.turn_text import parse_line as _parse
from capme.views.turn_text import permission_requests_of as _requests_of
from capme.views.report import ProjectSource, ReportStore

Record = dict[str, Any]
log = logging.getLogger("capme.views")

#: What the briefing reads of one turn. Every read is bounded: the header and footer line, a tail of
#: the record for the final message, and the tool-call and permission lines (never ``agent_events``,
#: which is not redacted, and never the ``raw`` lines).
DETAIL_TURNS = 200
PROMPT_CHARS = 300
MESSAGE_CHARS = 600
TAIL_LINES = 400
TOOL_LINES = 300
REQUEST_LINES = 50
_DECISION_WORDS = {"ALLOWED": "approved", "REJECTED": "declined", "DEFERRED": "deferred"}

_OUTCOMES = {"ALLOWED": "APPROVED", "REJECTED": "DECLINED", "EXPIRED": "EXPIRED", "CANCELLED": "CANCELLED"}
_PENDING = ("RECEIVED", "PROPOSED", "AWAITING", "HELD")
_BUDGET_LABELS = {"kiro_credits_per_day": "Kiro credits per day", "muse_tokens_per_day": "Muse tokens per day"}


def _iso(ms: int | float | None) -> str | None:
    if ms is None:
        return None
    return format_instant(datetime.fromtimestamp(float(ms) / 1000.0, UTC))


def _title_of(title: Any, sid: str) -> str:
    """A session's title for display; the first characters of its id when it has none."""
    text = " ".join(str(title or "").split())
    return text[:80] if text else sid[:8]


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
    sessions: dict[str, tuple[str, Any]] = {}
    titles: dict[str, str] = {}
    last_turn: dict[str, int] = {}
    for sid, status, activity, title in db.execute(
        "SELECT agent_session_id, status, last_activity_at, title FROM agent_sessions WHERE project_id = ?",
        (project_id,),
    ):
        sessions[str(sid)] = (str(status), activity)
        titles[str(sid)] = _title_of(title, str(sid))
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
        last_turn[str(sid)] = max(last_turn.get(str(sid), 0), int(idx))
        add({"kind": "turn", "id": f"{sid}:{idx}", "project_id": project_id, "session_id": str(sid),
             "session_title": titles.get(str(sid), str(sid)[:8]), "ended_at": _iso(created)})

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
                 "session_id": str(sid), "session_title": titles.get(str(sid), str(sid)[:8]),
                 "path": str(entry["path"]),
                 "change": change if change in ("ADDED", "MODIFIED", "DELETED", "RENAMED") else "MODIFIED",
                 "created_at": _iso(stamp)})

    for run_id, sid, name, ended, result, code in db.execute(
        "SELECT check_run_id, agent_session_id, name, ended_at, result, exit_code FROM check_runs"
        " WHERE project_id = ? AND ended_at IS NOT NULL",
        (project_id,),
    ):
        passed = result == "EXITED" and code == 0
        add({"kind": "check_run", "id": f"{sid}:{run_id}", "project_id": project_id, "session_id": str(sid),
             "session_title": titles.get(str(sid), str(sid)[:8]),
             "command": str(name), "status": "pass" if passed else "fail", "finished_at": _iso(ended)})

    for uid, sid, turn, source, detail, created in db.execute(
        "SELECT u.ungated_id, u.agent_session_id, u.turn_index, u.source, u.detail_json, u.created_at FROM ungated_actions u"
        " JOIN agent_sessions s ON s.agent_session_id = u.agent_session_id WHERE s.project_id = ?",
        (project_id,),
    ):
        # <session>:<turn>:<id>, the shape of an approval's request key, so a link opens the turn.
        add({"kind": "ungated", "id": f"{sid}:{turn}:{uid}", "project_id": project_id, "session_id": str(sid),
             "session_title": titles.get(str(sid), str(sid)[:8]),
             "action": f"{source}: {_detail_text(str(detail))}", "created_at": _iso(created)})

    for key, sid, state, received, answered, wait, proposal in db.execute(
        "SELECT p.request_key, p.agent_session_id, p.state, p.received_at, p.answered_at, w.wait_ms, p.proposal_id"
        " FROM permission_requests p JOIN agent_sessions s ON s.agent_session_id = p.agent_session_id"
        " LEFT JOIN permission_waits w ON w.request_key = p.request_key WHERE s.project_id = ?",
        (project_id,),
    ):
        pending = state in _PENDING
        what = _pending_what(db, str(key)) if pending and proposal is not None else ""
        row: Record = {"kind": "approval", "id": str(key), "project_id": project_id, "session_id": str(sid),
                       "session_title": titles.get(str(sid), str(sid)[:8]),
                       "outcome": "pending" if pending else _OUTCOMES.get(str(state), str(state)),
                       "action": str(key), "created_at": _iso(received if pending else answered),
                       # No proposal: CAPME answered by itself (policy, trusted tools, a read in the project).
                       "auto": proposal is None, "what": what}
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
             "message": f"{_BUDGET_LABELS.get(str(metric), str(metric))} budget reached 80% on {day}",
             "local_date": str(day),
             "created_at": f"{day}T23:59:59.000Z"})

    for sid, (status, activity) in sessions.items():
        if status == "FAILED":
            add({"kind": "session_failed", "id": sid, "project_id": project_id, "session_id": sid,
                 "session_title": titles.get(sid, sid[:8]), "reason": "failed", "created_at": _iso(activity)})
        add({"kind": "session", "id": sid, "project_id": project_id, "session_id": sid,
             "session_title": titles.get(sid, sid[:8]), "status": status,
             "last_turn": last_turn.get(sid, 0), "finished_at": _iso(activity)})
    return out


def _pending_what(db: sqlite3.Connection, request_key: str) -> str:
    """What a waiting approval asks for ("shell pytest -q"), read from its turn's permission request line.

    The turn is still running, so its record lines are the only place the request is written. The read is
    bounded to that turn's request lines. A failure gives an empty text and the report says "a request".
    """
    try:
        sid, turn, rpc = request_key.split(":", 2)
        lines = _turn_lines(db, sid, int(turn), " AND line LIKE '{\"kind\":\"PERMISSION_REQUEST\"%'", "ASC", REQUEST_LINES)
        found = next((r for r in _requests_of(lines) if r["request_id"] == rpc), None)
    except Exception:
        log.exception("could not read the request %s", request_key)
        return ""
    if found is None:
        return ""
    return " ".join(x for x in (found["capability"], found["resource"] or found["title"]) if x)


def _turn_lines(db: sqlite3.Connection, sid: str, idx: int, where: str, order: str, limit: int) -> list[str]:
    return [
        str(r[0])
        for r in db.execute(
            "SELECT line FROM turn_record_lines WHERE agent_session_id = ? AND turn_index = ?"
            f"{where} ORDER BY line_no {order} LIMIT ?",
            (sid, idx, limit),
        )
    ]


def _decisions_of(db: sqlite3.Connection, sid: str, idx: int) -> list[dict[str, str]]:
    row = db.execute(
        "SELECT entries_json FROM work_diffs WHERE agent_session_id = ? AND turn_index = ?", (sid, idx)
    ).fetchone()
    if row is None:
        return []
    try:
        data = json.loads(row[0])
    except ValueError:
        return []
    items = data.get("decisions", []) if isinstance(data, dict) else []
    return [
        {
            "outcome": _DECISION_WORDS.get(str(d.get("outcome", "")), str(d.get("outcome", "")).lower()),
            "action_kind": _clip(d.get("action_kind"), 40),
            "summary": _clip(d.get("summary") or d.get("command"), 160),
        }
        for d in items
        if isinstance(d, dict)
    ]


def _headline_of(db: sqlite3.Connection, message_id: Any) -> str:
    """The Presenter's headline for a turn, when it released one."""
    if not message_id:
        return ""
    row = db.execute("SELECT csp_json FROM csp_history WHERE message_id = ?", (str(message_id),)).fetchone()
    if row is None:
        return ""
    csp = _parse(row[0]) or {}
    spoken = csp.get("spoken_projection")
    return _clip(spoken.get("bluf_headline"), 200) if isinstance(spoken, dict) else ""


def load_turn_details(db: sqlite3.Connection, project_id: str, start: datetime, end: datetime) -> list[Record]:
    """One ``turn_detail`` record per turn of the Project that ended in ``(start, end]``, newest first, bounded.

    A turn that cannot be read is skipped and logged; the rest of the briefing is unaffected.
    """
    turns = db.execute(
        "SELECT t.agent_session_id, t.turn_index, t.created_at, t.presenter_message_id, s.title, s.backend"
        " FROM turn_records t JOIN agent_sessions s ON s.agent_session_id = t.agent_session_id"
        " WHERE s.project_id = ? AND t.created_at > ? AND t.created_at <= ?"
        " ORDER BY t.created_at DESC LIMIT ?",
        (project_id, int(start.timestamp() * 1000), int(end.timestamp() * 1000), DETAIL_TURNS),
    ).fetchall()
    out: list[Record] = []
    for sid, idx, created, message_id, title, backend in turns:
        sid, idx = str(sid), int(idx)
        try:
            header = _parse(next(iter(_turn_lines(db, sid, idx, " AND line_no = 1", "ASC", 1)), "")) or {}
            footer = _parse(next(iter(_turn_lines(db, sid, idx, "", "DESC", 1)), "")) or {}
            tail = _turn_lines(db, sid, idx, "", "DESC", TAIL_LINES)
            tools = _turn_lines(db, sid, idx, " AND line LIKE '{\"kind\":\"TOOL_CALL%'", "ASC", TOOL_LINES)
            asks = _turn_lines(db, sid, idx, " AND line LIKE '{\"kind\":\"PERMISSION_REQUEST\"%'", "ASC", REQUEST_LINES)
            facts = compute_facts(tools, None, [], [], [])
            message = _final_message(tail)
            usage = _dict(footer.get("usage"))
            out.append({
                "kind": "turn_detail", "id": f"{sid}:{idx}", "project_id": project_id, "session_id": sid,
                "session_title": _title_of(title, sid), "backend": str(backend or ""),
                "ended_at": _iso(created),
                "prompt": _clip(header.get("prompt"), PROMPT_CHARS),
                "stop_reason": str(footer.get("stop_reason", "")),
                "message": _clip(message, MESSAGE_CHARS),
                "summary": extract_summary(message),
                "headline": _headline_of(db, message_id),
                "commands": [{"command": c.command, "exit_code": c.exit_code} for c in facts.commands],
                "requests": _requests_of(asks),
                "decisions": _decisions_of(db, sid, idx),
                "credits": usage.get("credits"),
                "input_tokens": usage.get("input_tokens"),
                "output_tokens": usage.get("output_tokens"),
            })
        except Exception:
            log.exception("could not read the record of turn %s of %s", idx, sid)
    return out


def build_report_source(
    l3_path: str | Path, ready: Callable[[], bool] | None = None
) -> Callable[[str], ProjectSource | None]:
    """The ``source`` of ``build_reports_router``: opens L3 read-only for each request.

    Reports only read stored rows, so they do not need the agent stack. ``ready`` is optional and
    kept for callers that want a gate; the app passes none.
    """

    def source(project_id: str) -> ProjectSource | None:
        if ready is not None and not ready():
            raise HTTPException(status_code=503, detail="AGENT_DISABLED")
        path = Path(l3_path).resolve()
        if not path.is_file():
            return None  # no database yet: no project can exist
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
        try:
            row = db.execute(
                "SELECT created_at FROM projects WHERE project_id = ?", (project_id,)
            ).fetchone()
            if row is None:
                return None
            return ProjectSource(
                records=list[Mapping[str, Any]](load_project_records(db, project_id)),
                created_at=_iso(row[0]),
                enrich=lambda start, end: read_details(path, project_id, start, end),
            )
        finally:
            db.close()

    return source


def read_details(path: Path, project_id: str, start: datetime, end: datetime) -> list[Mapping[str, Any]]:
    """The ``turn_detail`` records of a window, read on a connection of their own (read-only)."""
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
    try:
        return list[Mapping[str, Any]](load_turn_details(db, project_id, start, end))
    finally:
        db.close()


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
