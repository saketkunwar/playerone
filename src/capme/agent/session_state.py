"""Session records and per-turn state read from L3 (Wave 4 wiring; W2, W5, W6, W9).

* ``L3SessionStore`` is the ``SessionStore`` the gateway saves its records through.
* ``load_turn_facts`` recomputes the Turn_Facts of a stored turn with ``compute_facts`` (pure).
* ``load_session_state`` builds the dict ``capme.views.catalog.build_session_catalog`` reads.
* ``facts_payload`` is the ``facts`` object of the ``agent.facts`` event.

Nothing here calls a model.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from capme.agent.facts import TurnFacts, compute_facts
from capme.agent.models import AgentEvent, SessionStatus
from capme.agent.sessions import SessionRecord
from capme.memory.l3 import L3Store

#: ``agent_sessions.backend`` accepts only these two values.
_BACKENDS = ("KIRO_ACP", "DIRECT")
PRESENTER_PENDING = "PENDING"


def _backend_column(name: str) -> str:
    return "DIRECT" if "direct" in name.lower() else "KIRO_ACP"


class L3SessionStore:
    """Writes ``SessionRecord`` rows to ``agent_sessions`` (Req 4.1)."""

    def __init__(self, l3: L3Store) -> None:
        self._l3 = l3

    async def save_session(self, record: SessionRecord) -> None:
        await self._l3.execute(
            "INSERT INTO agent_sessions (agent_session_id, backend_session_id, project_id, backend,"
            " mode, title, status, created_at, last_activity_at) VALUES (?,?,?,?,?,?,?,?,?)"
            " ON CONFLICT(agent_session_id) DO UPDATE SET backend_session_id=excluded.backend_session_id,"
            " backend=excluded.backend, mode=excluded.mode, title=excluded.title,"
            " status=excluded.status, last_activity_at=excluded.last_activity_at",
            (
                record.agent_session_id,
                record.backend_session_id,
                record.project_id,
                _backend_column(record.backend),
                record.mode,
                record.title,
                record.status.value,
                record.created_at,
                record.last_activity_at,
            ),
        )

    async def delete_session(self, agent_session_id: str) -> None:
        await self._l3.execute(
            "DELETE FROM agent_sessions WHERE agent_session_id = ?", (agent_session_id,)
        )


async def store_event(l3: L3Store, event: AgentEvent) -> None:
    """Store one Agent_Event in ``agent_events`` (replay source for ``agent.subscribe``, Req 6.5)."""
    await l3.execute(
        "INSERT OR IGNORE INTO agent_events (agent_session_id, seq, turn_index, kind, received_at,"
        " payload_json) VALUES (?,?,?,?,?,?)",
        (
            str(event.agent_session_id),
            event.seq,
            event.turn_index,
            event.kind.value,
            event.received_at,
            json.dumps(event.payload, ensure_ascii=False),
        ),
    )


_SESSION_COLS = (
    "agent_session_id, backend_session_id, project_id, backend, mode, title, status,"
    " created_at, last_activity_at"
)


def _record(row: Any) -> SessionRecord:
    return SessionRecord(
        agent_session_id=str(row[0]),
        backend_session_id=str(row[1] or ""),
        project_id=str(row[2]),
        backend=str(row[3]),
        mode=None if row[4] is None else str(row[4]),
        title=str(row[5]),
        status=SessionStatus(str(row[6])),
        created_at=int(row[7]),
        last_activity_at=int(row[8]),
    )


async def stored_sessions(l3: L3Store, limit: int = 50) -> list[SessionRecord]:
    """The newest ``limit`` sessions, newest first."""
    rows = await l3.fetchall(
        f"SELECT {_SESSION_COLS} FROM agent_sessions ORDER BY last_activity_at DESC LIMIT ?",
        (limit,),
    )
    return [_record(r) for r in rows]


async def stored_session(l3: L3Store, sid: str) -> SessionRecord | None:
    row = await l3.fetchone(
        f"SELECT {_SESSION_COLS} FROM agent_sessions WHERE agent_session_id = ?", (sid,)
    )
    return None if row is None else _record(row)


def _iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, UTC).isoformat(timespec="milliseconds")


# --- Turn_Facts ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StoredTurn:
    turn_index: int
    created_at: int
    presenter_status: str | None
    presenter_message_id: str | None
    facts: TurnFacts


async def _ungated_rows(l3: L3Store, sid: str, turn: int) -> list[dict[str, Any]]:
    rows = await l3.fetchall(
        "SELECT detail_json FROM ungated_actions WHERE agent_session_id = ? AND turn_index = ?"
        " ORDER BY ungated_id",
        (sid, turn),
    )
    return [json.loads(r[0]) for r in rows]


async def _turn_decisions(l3: L3Store, sid: str, turn: int) -> list[dict[str, Any]]:
    """The turn's approval decisions, stored with its work diff at turn end."""
    row = await l3.fetchone(
        "SELECT entries_json FROM work_diffs WHERE agent_session_id = ? AND turn_index = ?",
        (sid, turn),
    )
    if row is None:
        return []
    data = json.loads(row[0])
    if isinstance(data, dict):
        return [d for d in data.get("decisions", []) if isinstance(d, dict)]
    return []


async def _work_diff(l3: L3Store, sid: str, turn: int) -> dict[str, Any] | None:
    row = await l3.fetchone(
        "SELECT available, entries_json FROM work_diffs WHERE agent_session_id = ? AND turn_index = ?",
        (sid, turn),
    )
    if row is None:
        return None
    entries = json.loads(row[1])
    if isinstance(entries, dict):
        entries = entries.get("entries", [])
    files = [
        {"path": e.get("path", ""), "change_type": e.get("change_type") or e.get("change", "")}
        for e in entries
    ]
    return {"available": bool(row[0]), "files": files}


async def _check_runs(l3: L3Store, sid: str) -> list[dict[str, Any]]:
    rows = await l3.fetchall(
        "SELECT name, exit_code, result FROM check_runs WHERE agent_session_id = ? ORDER BY started_at",
        (sid,),
    )
    return [{"name": r[0], "exit_code": r[1], "stale": False} for r in rows]


async def load_turn_facts(l3: L3Store, sid: str) -> list[StoredTurn]:
    """Turn_Facts of every stored turn of a session, oldest first (W6)."""
    turns = await l3.fetchall(
        "SELECT turn_index, created_at, presenter_status, presenter_message_id FROM turn_records"
        " WHERE agent_session_id = ? ORDER BY turn_index",
        (sid,),
    )
    checks = await _check_runs(l3, sid)
    out: list[StoredTurn] = []
    for index, created_at, status, message_id in turns:
        lines = [
            str(r[0])
            for r in await l3.fetchall(
                "SELECT line FROM turn_record_lines WHERE agent_session_id = ? AND turn_index = ?"
                " ORDER BY line_no",
                (sid, index),
            )
        ]
        facts = compute_facts(
            lines,
            await _work_diff(l3, sid, int(index)),
            checks,
            await _turn_decisions(l3, sid, int(index)),
            await _ungated_rows(l3, sid, int(index)),
        )
        out.append(StoredTurn(int(index), int(created_at), status, message_id, facts))
    return out


def facts_rows(facts: TurnFacts) -> list[dict[str, str]]:
    """The fixed-label rows shown beside a turn (Req 8.1, 8.2). Counts and codes only."""
    approved = sum(1 for a in facts.actions if a.outcome == "ALLOWED")
    declined = sum(1 for a in facts.actions if a.outcome == "REJECTED")
    deferred = sum(1 for a in facts.actions if a.outcome == "DEFERRED")
    rows = [
        {"label": "Stop reason", "value": facts.stop_reason or "unknown"},
        {"label": "Approved", "value": str(approved)},
        {"label": "Declined", "value": str(declined)},
        {"label": "Deferred", "value": str(deferred)},
        {
            "label": "Files changed",
            "value": str(len(facts.files)) if facts.work_diff_available else "unavailable",
        },
        {"label": "Commands", "value": str(len(facts.commands))},
        {"label": "Checks", "value": str(len(facts.checks))},
        {"label": "Ungated actions", "value": str(len(facts.ungated))},
        {"label": "Credits", "value": facts.credits if facts.credits is not None else "unreported"},
        {
            "label": "Tokens",
            "value": (
                f"{facts.input_tokens if facts.input_tokens is not None else '?'} in, "
                f"{facts.output_tokens if facts.output_tokens is not None else '?'} out"
            ),
        },
        {
            "label": "Duration",
            "value": f"{facts.duration_ms} ms" if facts.duration_ms is not None else "unreported",
        },
    ]
    return rows


def facts_payload(
    facts: TurnFacts, presenter_status: str | None, presenter_message_id: str | None
) -> dict[str, Any]:
    """``facts`` of ``agent.facts`` (W5). Keys of the clients' ``TurnFactsInput`` plus the Presenter fields."""
    return {
        "rows": facts_rows(facts),
        "files_changed": [f.path for f in facts.files],
        "ungated": [f"{u.action_kind} {u.detail}".strip() for u in facts.ungated],
        "stop_reason": facts.stop_reason,
        "presenter_status": presenter_status or PRESENTER_PENDING,
        "presenter_message_id": presenter_message_id,
    }


# --- View_Document state ------------------------------------------------------------------


async def load_session_state(l3: L3Store, sid: str) -> dict[str, Any] | None:
    """The state ``build_session_catalog`` reads; None for an unknown session."""
    session = await stored_session(l3, sid)
    if session is None:
        return None
    turns = await load_turn_facts(l3, sid)
    turn_facts: list[dict[str, Any]] = []
    work_diffs: list[dict[str, Any]] = []
    usage: list[dict[str, Any]] = []
    timeline: list[dict[str, Any]] = [
        {"timestamp": _iso(session.created_at), "seq": 0, "kind": "SESSION", "text": "Session started"}
    ]
    ungated_rows: list[dict[str, Any]] = []
    for t in turns:
        stamp = _iso(t.created_at)
        f = t.facts
        credits = 0
        if f.credits is not None:
            try:
                credits = int(float(f.credits))
            except ValueError:
                credits = 0
        turn_facts.append(
            {
                "timestamp": stamp,
                "seq": t.turn_index,
                "files_changed": len(f.files),
                "commands": len(f.commands),
                "approvals": sum(1 for a in f.actions if a.outcome == "ALLOWED"),
                "declines": sum(1 for a in f.actions if a.outcome == "REJECTED"),
                "ungated_actions": len(f.ungated),
                "credits": credits,
            }
        )
        work_diffs.extend(
            {"timestamp": stamp, "seq": t.turn_index, "path": x.path, "change": x.change_type}
            for x in f.files
        )
        usage.append({"timestamp": stamp, "seq": t.turn_index, "turn_id": str(t.turn_index), "credits": credits})
        timeline.append(
            {
                "timestamp": stamp,
                "seq": t.turn_index,
                "kind": "TURN",
                "text": f"Turn {t.turn_index} ended: {f.stop_reason or 'unknown'}",
            }
        )
        ungated_rows.extend(
            {"timestamp": stamp, "seq": t.turn_index, "action": f"{u.action_kind} {u.detail}".strip(),
             "status": "open" if u.status in ("", "PINNED_UNRESOLVED") else u.status.lower()}
            for u in f.ungated
        )
    check_rows = [
        {
            "timestamp": _iso(session.created_at),
            "seq": i,
            "command": str(c["name"]),
            "status": "PASS" if c["exit_code"] == 0 else "FAIL",
        }
        for i, c in enumerate(await _check_runs(l3, sid))
    ]
    return {
        "turn_facts": turn_facts,
        "work_diffs": work_diffs,
        "check_runs": check_rows,
        "usage": usage,
        "timeline": timeline,
        "ungated_actions": ungated_rows,
    }
