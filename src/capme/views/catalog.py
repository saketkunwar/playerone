"""Data_Catalog: the six session entries (design A26; Req 26.2; Property A36).

Pure functions of stored rows. Rows are ordered by ``(timestamp, seq)`` before use, so the
insertion order does not matter. No model call.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from typing import Any

from capme.views.spec import MAX_POINTS, MAX_ROWS

_STATUS_MAP = {"open": "warn", "resolved": "ok", "stale": "stale", "ok": "ok", "warn": "warn", "fail": "fail"}


def _ordered(rows: Sequence[Mapping[str, Any]] | None) -> list[Mapping[str, Any]]:
    def key(row: Mapping[str, Any]) -> tuple[str, int, str]:
        seq = row.get("seq", 0)
        return (
            str(row.get("timestamp", "")),
            seq if isinstance(seq, int) and not isinstance(seq, bool) else 0,
            json.dumps(row, sort_keys=True, default=str),
        )

    return sorted(rows or [], key=key)


def _entry(shape: str, value: dict[str, Any], truncated: bool = False) -> dict[str, Any]:
    return {"shape": shape, "truncated": truncated, "value": value}


def _cut(items: list[Any], limit: int) -> tuple[list[Any], bool]:
    return (items[:limit], True) if len(items) > limit else (items, False)


def _num(row: Mapping[str, Any], name: str) -> int | float:
    """A finite number from ``row``; anything else counts as 0. Fractions are kept (credits are 0.5, 1.25...)."""
    value = row.get(name, 0)
    if isinstance(value, bool) or not isinstance(value, int | float):
        return 0
    return value if math.isfinite(value) else 0


def facts_tiles(state: Mapping[str, Any]) -> dict[str, Any]:
    rows = _ordered(state.get("turn_facts"))
    spec = (
        ("Files changed", "files_changed", None),
        ("Commands", "commands", None),
        ("Approvals", "approvals", None),
        ("Declines", "declines", None),
        ("Ungated actions", "ungated_actions", None),
        ("Credits", "credits", "credits"),
    )
    tiles = []
    for label, field, unit in spec:
        tile: dict[str, Any] = {"label": label, "value": sum(_num(r, field) for r in rows)}
        if unit:
            tile["unit"] = unit
        if field == "ungated_actions" and tile["value"]:
            tile["status"] = "warn"
        tiles.append(tile)
    return _entry("metrics", {"tiles": tiles})


def files_changed(state: Mapping[str, Any]) -> dict[str, Any]:
    latest: dict[str, tuple[str, str | None]] = {}
    for row in _ordered(state.get("work_diffs")):
        ref_id = row.get("ref_id")
        latest[str(row.get("path", ""))] = (str(row.get("change", "MODIFIED")), str(ref_id) if ref_id else None)
    files = [
        {"path": p, "change": c, **({"ref": {"kind": "WORK_DIFF", "id": ref}} if ref else {})}
        for p, (c, ref) in sorted(latest.items())
    ]
    files, truncated = _cut(files, MAX_ROWS)
    return _entry("file_changes", {"files": files}, truncated)


def checks(state: Mapping[str, Any]) -> dict[str, Any]:
    latest: dict[str, tuple[str, str | None]] = {}
    for row in _ordered(state.get("check_runs")):
        ref_id = row.get("ref_id")
        latest[str(row.get("command", ""))] = (str(row.get("status", "none")), str(ref_id) if ref_id else None)
    rows = [
        {"cells": {"command": c, "status": st}, **({"ref": {"kind": "CHECK_RUN", "id": ref}} if ref else {})}
        for c, (st, ref) in sorted(latest.items())
    ]
    rows, truncated = _cut(rows, MAX_ROWS)
    columns = [
        {"key": "command", "label": "Check", "type": "text"},
        {"key": "status", "label": "Status", "type": "status"},
    ]
    return _entry("table", {"columns": columns, "rows": rows}, truncated)


def usage_per_turn(state: Mapping[str, Any]) -> dict[str, Any]:
    totals: dict[str, int | float] = {}
    for row in _ordered(state.get("usage")):
        turn = str(row.get("turn_id", ""))
        totals[turn] = totals.get(turn, 0) + _num(row, "credits")
    points = [{"x": t, "y": v} for t, v in totals.items()]
    points, truncated = _cut(points, MAX_POINTS)
    return _entry("series", {"x_kind": "category", "unit": "credits", "points": points}, truncated)


def timeline(state: Mapping[str, Any]) -> dict[str, Any]:
    items = [
        {"at": str(r.get("timestamp", "")), "kind": str(r.get("kind", "")), "text": str(r.get("text", "")),
         **({"ref": {"kind": "TURN", "id": str(r["ref_id"])}} if r.get("ref_id") else {})}
        for r in _ordered(state.get("timeline"))
    ]
    items, truncated = _cut(items, MAX_ROWS)
    return _entry("timeline", {"items": items}, truncated)


def ungated(state: Mapping[str, Any]) -> dict[str, Any]:
    items = [
        {"text": str(r.get("action", "")), "status": _STATUS_MAP.get(str(r.get("status")), "none")}
        for r in _ordered(state.get("ungated_actions"))
    ]
    items, truncated = _cut(items, MAX_ROWS)
    return _entry("list", {"items": items}, truncated)


# --- Session_Brief (design A28, Req 28.13) -----------------------------------------------------

_RUNNING = {"RUNNING": "The agent is working now.", "WAITING_ON_USER": "The agent is waiting for you."}


def _brief(state: Mapping[str, Any]) -> Mapping[str, Any]:
    brief = state.get("brief")
    return brief if isinstance(brief, Mapping) else {}


def brief_last(state: Mapping[str, Any]) -> dict[str, Any]:
    """Where the session stands: the last ask, how its turn ended and what the agent said last."""
    brief = _brief(state)
    items: list[dict[str, Any]] = []
    now = _RUNNING.get(str(brief.get("status", "")))
    if now:
        items.append({"text": now, "status": "warn"})
    last = brief.get("last_turn")
    if isinstance(last, Mapping):
        ref = {"kind": "TURN", "id": str(last.get("ref_id", ""))}
        if last.get("prompt"):
            items.append({"text": f"You last asked: \"{last['prompt']}\"", "ref": ref})
        stop = str(last.get("stop_reason") or "")
        items.append({
            "text": f"Turn {last.get('turn_index', '')} ended: {stop}" if stop else f"Turn {last.get('turn_index', '')} has no recorded end",
            "status": "ok" if stop == "END_TURN" else "warn", "ref": ref,
        })
        if last.get("message"):
            items.append({"text": f"Agent says (unverified): \"{last['message']}\"", "ref": ref})
    else:
        items.append({"text": "No turn has run in this session yet."})
    return _list_of(items)


def brief_open(state: Mapping[str, Any]) -> dict[str, Any]:
    """What is waiting: approvals, failing checks and actions that ran without approval."""
    brief = _brief(state)
    items: list[dict[str, Any]] = []
    for r in brief.get("pending_approvals") or []:
        if isinstance(r, Mapping):
            items.append({"text": f"Waiting for your approval: {r.get('text', '')}", "status": "warn",
                          "ref": {"kind": "LEDGER", "id": str(r.get("request_key", ""))}})
    for r in brief.get("failing_checks") or []:
        if isinstance(r, Mapping):
            items.append({"text": f"Check failing: {r.get('command', '')}", "status": "fail",
                          **({"ref": {"kind": "CHECK_RUN", "id": str(r["ref_id"])}} if r.get("ref_id") else {})})
    for r in brief.get("open_ungated") or []:
        if isinstance(r, Mapping):
            items.append({"text": f"Ran without approval: {r.get('text', '')}", "status": "warn",
                          **({"ref": {"kind": "LEDGER", "id": str(r["ref_id"])}} if r.get("ref_id") else {})})
    if not items:
        items.append({"text": "Nothing is waiting for you.", "status": "ok"})
    return _list_of(items)


def brief_files(state: Mapping[str, Any]) -> dict[str, Any]:
    """The files the last turn changed."""
    files = [
        {"path": str(f.get("path", "")), "change": str(f.get("change", "MODIFIED")),
         **({"ref": {"kind": "WORK_DIFF", "id": str(f["ref_id"])}} if f.get("ref_id") else {})}
        for f in _brief(state).get("files") or []
        if isinstance(f, Mapping)
    ]
    files, truncated = _cut(files, MAX_ROWS)
    return _entry("file_changes", {"files": files}, truncated)


def _list_of(items: list[dict[str, Any]]) -> dict[str, Any]:
    items, truncated = _cut(items, MAX_ROWS)
    return _entry("list", {"items": items}, truncated)


ENTRIES = {
    "session.facts_tiles": facts_tiles,
    "session.files_changed": files_changed,
    "session.checks": checks,
    "session.usage_per_turn": usage_per_turn,
    "session.timeline": timeline,
    "session.ungated": ungated,
    "session.brief_last": brief_last,
    "session.brief_open": brief_open,
    "session.brief_files": brief_files,
}


def build_session_catalog(state: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Compute the session entries from stored rows."""
    return {name: fn(state) for name, fn in ENTRIES.items()}
