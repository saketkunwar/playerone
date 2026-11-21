"""Read an Agent_Session from L3 for audit, export it, and delete it (Req 17.1, 17.4, 17.5, 17.7).

* ``load_session_bundle_input`` builds the dict ``export_session`` takes: Turn_Records, CSPs (with the
  spans and claims in the shape ``verify`` reads), cited snapshots, Work_Diffs, Check_Runs and ledger
  entries.
* ``export_agent_session`` writes the Audit_Bundle under ``data/exports``.
* ``purge_session_rows`` removes the session's L3 rows; the SourceStore then drops the snapshots that
  nothing cites any more (``LocalFileSourceStore.forget_session``).
* ``turn_detail`` and ``audit_index`` are the stored data the desktop audit view navigates.

Nothing here calls a model or the network.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from capme.audit.export import export_session
from capme.memory.l3 import L3Store
from capme.security.redact import secret_values_in_use
from capme.sources.store import LocalFileSourceStore

_LEDGER_COLS = (
    "entry_id, message_id, proposal_id, agent_session_id, bluf_headline, csp_ref, status,"
    " defer_reason, voice_note_transcript, created_at, resolved_at"
)
_LEDGER_KEYS = _LEDGER_COLS.replace(" ", "").split(",")
_CHECK_COLS = "check_run_id, agent_session_id, project_id, name, argv_json, started_at, ended_at, result, exit_code, source_id"
_CHECK_KEYS = _CHECK_COLS.replace(" ", "").split(",")


class UnknownSession(LookupError):
    """No stored session has this id."""


def entry_sha256(entry: Any) -> str:
    """SHA-256 of one Work_Diff entry in canonical JSON, the hash the audit view shows."""
    text = json.dumps(entry, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


async def session_exists(l3: L3Store, sid: str) -> bool:
    return await l3.fetchone("SELECT 1 FROM agent_sessions WHERE agent_session_id = ?", (sid,)) is not None


async def _turn_rows(l3: L3Store, sid: str) -> list[Any]:
    return await l3.fetchall(
        "SELECT turn_index, record_sha256, prev_record_sha256, source_id, presenter_status,"
        " presenter_message_id, created_at FROM turn_records WHERE agent_session_id = ?"
        " ORDER BY turn_index",
        (sid,),
    )


async def _record_lines(l3: L3Store, sid: str, turn: int) -> list[dict[str, Any]]:
    rows = await l3.fetchall(
        "SELECT line FROM turn_record_lines WHERE agent_session_id = ? AND turn_index = ?"
        " ORDER BY line_no",
        (sid, turn),
    )
    out: list[dict[str, Any]] = []
    for (line,) in rows:
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict):
            out.append(value)
    return out


async def _work_diff_row(l3: L3Store, sid: str, turn: int) -> dict[str, Any] | None:
    row = await l3.fetchone(
        "SELECT available, entries_json, source_id FROM work_diffs"
        " WHERE agent_session_id = ? AND turn_index = ?",
        (sid, turn),
    )
    if row is None:
        return None
    data = json.loads(row[1])
    entries = data.get("entries", []) if isinstance(data, dict) else list(data)
    decisions = data.get("decisions", []) if isinstance(data, dict) else []
    return {
        "available": bool(row[0]),
        "entries": [{**e, "entry_sha256": entry_sha256(e)} for e in entries if isinstance(e, dict)],
        "decisions": [d for d in decisions if isinstance(d, dict)],
        "source_id": row[2],
    }


async def stored_csp(l3: L3Store, message_id: str) -> dict[str, Any] | None:
    row = await l3.fetchone("SELECT csp_json FROM csp_history WHERE message_id = ?", (message_id,))
    if row is None:
        return None
    value = json.loads(row[0])
    return value if isinstance(value, dict) else None


async def cited_source_ids(l3: L3Store, message_id: str) -> set[str]:
    rows = await l3.fetchall("SELECT source_id FROM csp_citations WHERE message_id = ?", (message_id,))
    return {str(r[0]) for r in rows}


async def csp_with_spans(
    csp: dict[str, Any], cited: set[str], store: LocalFileSourceStore | None
) -> dict[str, Any]:
    """The stored CSP plus ``spans`` and ``claims`` in the shape the bundle and ``verify`` use.

    A provenance span names its source by title. The title is mapped to the snapshot id that the
    CSP cited (``csp_citations``), falling back to the title's current snapshot.
    """
    spans: list[dict[str, Any]] = []
    for span in csp.get("provenance_ledger", []) or []:
        title = str(span.get("source_title", ""))
        source_id: str | None = None
        if store is not None:
            for record in reversed(await store.history(title)):
                if record.source_id in cited:
                    source_id = record.source_id
                    break
            if source_id is None:
                current = await store.resolve(title)
                source_id = None if current is None else current.source_id
        text = span.get("text")
        if text is None and store is not None and source_id is not None:
            try:
                text = (await store.read_bytes(source_id, int(span["byte_start"]), int(span["byte_end"]))).decode(
                    "utf-8", errors="replace"
                )
            except (OSError, ValueError):
                text = None
        spans.append(
            {
                "span_id": span.get("span_id"),
                "source_id": source_id,
                "source_title": title,
                "start": span.get("byte_start"),
                "end": span.get("byte_end"),
                "text": text,
            }
        )
    claims = [
        {"statement": c.get("statement"), "cited_span_ids": list(c.get("cited_span_ids", []))}
        for c in csp.get("audit_claims", []) or []
        if isinstance(c, dict)
    ]
    return {**csp, "spans": spans, "claims": claims}


async def session_source_ids(l3: L3Store, sid: str) -> set[str]:
    """Snapshots the session's records name: Turn_Records, Work_Diffs, Check_Runs and cited CSP sources."""
    ids: set[str] = set()
    for sql in (
        "SELECT source_id FROM turn_records WHERE agent_session_id = ?",
        "SELECT source_id FROM work_diffs WHERE agent_session_id = ? AND source_id IS NOT NULL",
        "SELECT source_id FROM check_runs WHERE agent_session_id = ? AND source_id IS NOT NULL",
        "SELECT c.source_id FROM csp_citations c JOIN turn_records t ON t.presenter_message_id = c.message_id"
        " WHERE t.agent_session_id = ?",
    ):
        ids.update(str(r[0]) for r in await l3.fetchall(sql, (sid,)))
    return ids


async def load_session_bundle_input(
    l3: L3Store, store: LocalFileSourceStore | None, sid: str
) -> dict[str, Any]:
    if not await session_exists(l3, sid):
        raise UnknownSession(sid)
    turn_records: list[dict[str, Any]] = []
    csps: list[dict[str, Any]] = []
    workdiffs: list[dict[str, Any]] = []
    source_ids = await session_source_ids(l3, sid)
    message_ids: list[str] = []
    for index, record_sha, _prev, _src, _status, message_id, _created in await _turn_rows(l3, sid):
        lines = await _record_lines(l3, sid, int(index))
        footer = lines[-1] if lines and lines[-1].get("type") == "footer" else {}
        header = lines[0] if lines and lines[0].get("type") == "header" else {}
        events = [line for line in lines[1:-1]] if footer else lines[1:]
        turn_records.append(
            {
                "agent_session_id": sid,
                "turn_index": int(index),
                "events": events,
                "header": {k: v for k, v in header.items() if k not in ("type", "prev_record_sha256")},
                "footer": {k: v for k, v in footer.items() if k != "type"},
                "stored_record_sha256": record_sha,
            }
        )
        diff = await _work_diff_row(l3, sid, int(index))
        if diff is not None:
            workdiffs.append(
                {"diff_id": f"{sid}-{index}", "agent_session_id": sid, "turn_index": int(index), **diff}
            )
        if message_id:
            message_ids.append(str(message_id))
            csp = await stored_csp(l3, str(message_id))
            if csp is not None:
                cited = await cited_source_ids(l3, str(message_id))
                converted = await csp_with_spans(csp, cited, store)
                csps.append({**converted, "message_id": str(message_id)})
                source_ids.update(cited)
                source_ids.update(str(s["source_id"]) for s in converted["spans"] if s.get("source_id"))
    sources: list[dict[str, Any]] = []
    for source_id in sorted(source_ids):
        if store is None:
            break
        path = store.snapshot_dir / source_id
        if path.is_file():
            sources.append({"source_id": source_id, "bytes": await asyncio.to_thread(path.read_bytes)})
    checks = [
        {"check_id": r[0], **dict(zip(_CHECK_KEYS[1:], r[1:], strict=True))}
        for r in await l3.fetchall(
            f"SELECT {_CHECK_COLS} FROM check_runs WHERE agent_session_id = ? ORDER BY started_at", (sid,)
        )
    ]
    marks = ",".join("?" for _ in message_ids)
    ledger_rows = await l3.fetchall(
        f"SELECT {_LEDGER_COLS} FROM ledger_entries WHERE agent_session_id = ?"
        + (f" OR message_id IN ({marks})" if message_ids else "")
        + " ORDER BY created_at, entry_id",
        (sid, *message_ids),
    )
    ledger = [dict(zip(_LEDGER_KEYS, r, strict=True)) for r in ledger_rows]
    return {
        "agent_session_id": sid,
        "turn_records": turn_records,
        "csps": csps,
        "sources": sources,
        "workdiffs": workdiffs,
        "checks": checks,
        "ledger": ledger,
    }


async def export_agent_session(
    l3: L3Store,
    store: LocalFileSourceStore | None,
    sid: str,
    exports_dir: Path,
    configured_secrets: Sequence[str] | None = None,
    *,
    now: datetime | None = None,
) -> Path:
    """Write the Audit_Bundle of one stored session; returns the bundle directory (Req 17.5)."""
    session = await load_session_bundle_input(l3, store, sid)
    secrets = tuple(secret_values_in_use()) if configured_secrets is None else tuple(configured_secrets)
    return await asyncio.to_thread(export_session, session, exports_dir, secrets, now=now)


# --- navigation data (Req 17.4) -----------------------------------------------------------


async def turn_detail(l3: L3Store, store: LocalFileSourceStore | None, sid: str, turn: int) -> dict[str, Any] | None:
    """One stored turn: record lines, hashes, Work_Diff with entry hashes, and the CSP id. No model call."""
    row = await l3.fetchone(
        "SELECT turn_index, record_sha256, prev_record_sha256, source_id, presenter_status,"
        " presenter_message_id, created_at FROM turn_records WHERE agent_session_id = ? AND turn_index = ?",
        (sid, turn),
    )
    if row is None:
        return None
    lines = await _record_lines(l3, sid, turn)
    diff = await _work_diff_row(l3, sid, turn)
    actions = _actions(lines, diff)
    requests = await l3.fetchall(
        "SELECT request_key, tool_call_id, proposal_id, state, option_sent, received_at, answered_at"
        " FROM permission_requests WHERE agent_session_id = ? AND turn_index = ? ORDER BY received_at, request_key",
        (sid, turn),
    )
    ungated = await l3.fetchall(
        "SELECT ungated_id, source, detail_json, ledger_entry_id, created_at FROM ungated_actions"
        " WHERE agent_session_id = ? AND turn_index = ? ORDER BY created_at, ungated_id",
        (sid, turn),
    )
    return {
        "agent_session_id": sid,
        "turn_index": int(row[0]),
        "record_sha256": row[1],
        "prev_record_sha256": row[2],
        "record_source_id": row[3],
        "presenter_status": row[4],
        "csp_message_id": row[5],
        "created_at": int(row[6]),
        "lines": lines,
        "work_diff": diff,
        "actions": actions,
        "permission_requests": [
            dict(zip(("request_key", "tool_call_id", "proposal_id", "state", "option_sent", "received_at",
                      "answered_at"), r, strict=True))
            for r in requests
        ],
        "ungated": [
            {"ungated_id": r[0], "source": r[1], "detail": _json_or_text(r[2]), "ledger_entry_id": r[3],
             "created_at": r[4]}
            for r in ungated
        ],
    }


def _json_or_text(raw: Any) -> Any:
    try:
        return json.loads(str(raw))
    except ValueError:
        return str(raw)


MAX_CHECK_OUTPUT_BYTES = 64 * 1024


async def check_run_detail(
    l3: L3Store, store: LocalFileSourceStore | None, sid: str, check_run_id: str
) -> dict[str, Any] | None:
    """One stored Check_Run with the (redacted) tail of its output. No model call."""
    row = await l3.fetchone(
        "SELECT check_run_id, agent_session_id, project_id, name, argv_json, started_at, ended_at, result,"
        " exit_code, source_id FROM check_runs WHERE agent_session_id = ? AND check_run_id = ?",
        (sid, check_run_id),
    )
    if row is None:
        return None
    keys = ("check_run_id", "agent_session_id", "project_id", "name", "argv", "started_at", "ended_at", "result",
            "exit_code", "source_id")
    out: dict[str, Any] = dict(zip(keys, row, strict=True))
    out["argv"] = _json_or_text(out["argv"])
    output: str | None = None
    source_id = out["source_id"]
    if store is not None and source_id:
        try:
            size = (store.snapshot_dir / str(source_id)).stat().st_size
            data = await store.read_bytes(str(source_id), max(0, size - MAX_CHECK_OUTPUT_BYTES), size)
            output = data.decode("utf-8", errors="replace")
        except (OSError, ValueError):
            output = None
    out["output"] = output
    return out


def _actions(lines: list[dict[str, Any]], diff: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Each decision of the turn with the Work_Diff entries it touched.

    A decision is linked to the permission request in the Turn_Record by ``request_id`` and to
    the tool call it asked about. An entry is linked when its path occurs in the decision text.
    """
    if diff is None:
        return []
    decisions = diff["decisions"]
    record_decisions = [line for line in lines if line.get("type") == "decision"]
    out: list[dict[str, Any]] = []
    for i, decision in enumerate(decisions):
        text = f"{decision.get('summary', '')} {decision.get('command', '')}"
        touched = [e for e in diff["entries"] if e.get("path") and str(e["path"]) in text]
        request = record_decisions[i] if i < len(record_decisions) else None
        out.append(
            {
                "action_kind": decision.get("action_kind", ""),
                "summary": decision.get("summary", ""),
                "command": decision.get("command", ""),
                "outcome": decision.get("outcome", ""),
                "permission": request,
                "diff_entries": touched,
            }
        )
    return out


async def audit_index(l3: L3Store, sid: str) -> dict[str, Any] | None:
    """The turns of a session and its ledger entries, each entry with its CSP id (Req 17.4)."""
    if not await session_exists(l3, sid):
        return None
    turns = [
        {"turn_index": int(r[0]), "csp_message_id": r[5], "presenter_status": r[4], "record_sha256": r[1]}
        for r in await _turn_rows(l3, sid)
    ]
    message_ids = [t["csp_message_id"] for t in turns if t["csp_message_id"]]
    marks = ",".join("?" for _ in message_ids)
    rows = await l3.fetchall(
        f"SELECT {_LEDGER_COLS} FROM ledger_entries WHERE agent_session_id = ?"
        + (f" OR message_id IN ({marks})" if message_ids else "")
        + " ORDER BY created_at, entry_id",
        (sid, *message_ids),
    )
    ledger = [dict(zip(_LEDGER_KEYS, r, strict=True)) for r in rows]
    return {"agent_session_id": sid, "turns": turns, "ledger": ledger}


async def csp_for_audit(
    l3: L3Store, message_id: str, find_store: Any
) -> dict[str, Any] | None:
    """A stored CSP with ``spans`` (source ids resolved) so the viewer can follow claim to span to bytes."""
    csp = await stored_csp(l3, message_id)
    if csp is None:
        return None
    cited = await cited_source_ids(l3, message_id)
    store = await find_store(message_id)
    return await csp_with_spans(csp, cited, store)


# --- deletion (Req 17.7) ------------------------------------------------------------------


async def purge_session_rows(l3: L3Store, sid: str) -> None:
    """Remove every L3 row of one session, and the CSPs it released, in one transaction.

    The immutability triggers allow the delete because the marker row is present.
    """
    async with l3.write() as conn:
        await conn.execute("INSERT OR IGNORE INTO deletion_marker (agent_session_id) VALUES (?)", (sid,))
        async with conn.execute(
            "SELECT presenter_message_id FROM turn_records WHERE agent_session_id = ?"
            " AND presenter_message_id IS NOT NULL",
            (sid,),
        ) as cur:
            messages = [str(r[0]) for r in await cur.fetchall()]
        await conn.execute(
            "DELETE FROM agent_actions WHERE proposal_id IN"
            " (SELECT proposal_id FROM permission_requests WHERE agent_session_id = ?"
            " AND proposal_id IS NOT NULL)",
            (sid,),
        )
        for table in (
            "permission_requests",
            "turn_record_lines",
            "turn_record_spans",
            "turn_records",
            "agent_events",
            "work_diffs",
            "check_runs",
            "ungated_actions",
            "turn_metrics",
            "agent_processes",
            "hitl_proposals",
            "ledger_entries",
        ):
            await conn.execute(f"DELETE FROM {table} WHERE agent_session_id = ?", (sid,))  # noqa: S608
        await conn.execute("DELETE FROM permission_waits WHERE request_key LIKE ?", (f"{sid}:%",))
        for message_id in messages:
            await conn.execute("DELETE FROM ledger_entries WHERE message_id = ?", (message_id,))
            await conn.execute("DELETE FROM csp_citations WHERE message_id = ?", (message_id,))
            await conn.execute("DELETE FROM csp_history WHERE message_id = ?", (message_id,))
        await conn.execute("DELETE FROM agent_sessions WHERE agent_session_id = ?", (sid,))
        await conn.execute("DELETE FROM deletion_marker WHERE agent_session_id = ?", (sid,))


async def delete_session_data(l3: L3Store, store: LocalFileSourceStore | None, sid: str) -> list[str]:
    """Delete a session's rows, then the snapshots no remaining record cites. Returns removed source ids."""
    if not await session_exists(l3, sid):
        raise UnknownSession(sid)
    candidates = await session_source_ids(l3, sid)
    await purge_session_rows(l3, sid)
    if store is None:
        return []
    return await store.forget_session(sid, candidates)
