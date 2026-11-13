"""Data_Catalog: the six session entries (design A26; Req 26.2; Property A36).

Pure functions of stored rows. Rows are ordered by ``(timestamp, seq)`` before use, so the
insertion order does not matter. No model call.
"""

from __future__ import annotations

import json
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


def _num(row: Mapping[str, Any], name: str) -> int:
    value = row.get(name, 0)
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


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
    latest: dict[str, str] = {}
    for row in _ordered(state.get("work_diffs")):
        latest[str(row.get("path", ""))] = str(row.get("change", "MODIFIED"))
    files = [{"path": p, "change": c} for p, c in sorted(latest.items())]
    files, truncated = _cut(files, MAX_ROWS)
    return _entry("file_changes", {"files": files}, truncated)


def checks(state: Mapping[str, Any]) -> dict[str, Any]:
    latest: dict[str, str] = {}
    for row in _ordered(state.get("check_runs")):
        latest[str(row.get("command", ""))] = str(row.get("status", "none"))
    rows = [{"cells": {"command": c, "status": s}} for c, s in sorted(latest.items())]
    rows, truncated = _cut(rows, MAX_ROWS)
    columns = [
        {"key": "command", "label": "Check", "type": "text"},
        {"key": "status", "label": "Status", "type": "status"},
    ]
    return _entry("table", {"columns": columns, "rows": rows}, truncated)


def usage_per_turn(state: Mapping[str, Any]) -> dict[str, Any]:
    totals: dict[str, int] = {}
    for row in _ordered(state.get("usage")):
        turn = str(row.get("turn_id", ""))
        totals[turn] = totals.get(turn, 0) + _num(row, "credits")
    points = [{"x": t, "y": v} for t, v in totals.items()]
    points, truncated = _cut(points, MAX_POINTS)
    return _entry("series", {"x_kind": "category", "unit": "credits", "points": points}, truncated)


def timeline(state: Mapping[str, Any]) -> dict[str, Any]:
    items = [
        {"at": str(r.get("timestamp", "")), "kind": str(r.get("kind", "")), "text": str(r.get("text", ""))}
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


ENTRIES = {
    "session.facts_tiles": facts_tiles,
    "session.files_changed": files_changed,
    "session.checks": checks,
    "session.usage_per_turn": usage_per_turn,
    "session.timeline": timeline,
    "session.ungated": ungated,
}


def build_session_catalog(state: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Compute the six session entries from stored rows."""
    return {name: fn(state) for name, fn in ENTRIES.items()}
