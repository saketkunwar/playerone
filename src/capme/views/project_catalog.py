"""Project Data_Catalog entries (design A27; Req 27.3, 27.11; Property A36, A37).

Pure functions of stored records. A record belongs to a window ``(start, end]`` by its own
timestamp and by its Project. Records are sorted before use, so insertion order does not matter.
No model call.
"""

from __future__ import annotations

import json
import statistics
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from capme.views.catalog import _cut, _entry, _num
from capme.views.spec import MAX_GRAPH_EDGES, MAX_GRAPH_NODES, MAX_POINTS, MAX_ROWS

_STAMP_FIELDS = ("timestamp", "ended_at", "finished_at", "created_at", "sent_at")
_FAIL = frozenset({"fail", "failed", "failing", "error"})
_PASS = frozenset({"pass", "passed", "ok", "success"})
_CRASH_KINDS = frozenset({"session_crash", "session_failed"})
_PENDING = frozenset({"pending", "waiting"})


def parse_instant(value: Any) -> datetime | None:
    """Parse an ISO-8601 instant. Naive values are taken as UTC. None when unparseable."""
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def format_instant(value: datetime) -> str:
    """Fixed-width UTC form with milliseconds, so strings compare like instants."""
    utc = value.astimezone(UTC)
    return utc.strftime("%Y-%m-%dT%H:%M:%S.") + f"{utc.microsecond // 1000:03d}Z"


def record_time(row: Mapping[str, Any]) -> datetime | None:
    for name in _STAMP_FIELDS:
        stamp = parse_instant(row.get(name))
        if stamp is not None:
            return stamp
    return None


def records_in_window(
    records: Iterable[Mapping[str, Any]] | None,
    project_id: str | None,
    window_start: Any,
    window_end: Any,
) -> list[Mapping[str, Any]]:
    """Records of the Project with a timestamp in ``(window_start, window_end]``, sorted."""
    start = parse_instant(window_start)
    end = parse_instant(window_end)
    if start is None or end is None:
        raise ValueError("window_start and window_end must be ISO-8601 instants")
    kept: list[tuple[datetime, str, str, Mapping[str, Any]]] = []
    for row in records or []:
        if project_id is not None and row.get("project_id") != project_id:
            continue
        stamp = record_time(row)
        if stamp is None or not (start < stamp <= end):
            continue
        kept.append((stamp, str(row.get("id", "")), json.dumps(row, sort_keys=True, default=str), row))
    kept.sort(key=lambda item: item[:3])
    return [item[3] for item in kept]


def _of(rows: Sequence[Mapping[str, Any]], *kinds: str) -> list[Mapping[str, Any]]:
    return [r for r in rows if r.get("kind") in kinds]


def _ref(kind: str, row: Mapping[str, Any]) -> dict[str, str]:
    return {"kind": kind, "id": str(row.get("id", ""))}


def _day(row: Mapping[str, Any]) -> str:
    local = row.get("local_date")
    if isinstance(local, str) and local:
        return local
    stamp = record_time(row)
    return stamp.date().isoformat() if stamp else ""


def _status(row: Mapping[str, Any]) -> str:
    return str(row.get("status", "")).lower()


def _latest_by_command(runs: Sequence[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    latest: dict[str, Mapping[str, Any]] = {}
    for run in runs:  # already in time order
        latest[str(run.get("command", ""))] = run
    return latest


def summary_tiles(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    failing = [r for r in _latest_by_command(_of(rows, "check_run")).values() if _status(r) in _FAIL]
    ungated = len(_of(rows, "ungated"))
    credits = sum(_num(r, "credits") for r in _of(rows, "usage"))
    files = {(str(r.get("session_id", "")), str(r.get("path", ""))) for r in _of(rows, "work_diff")}
    sessions = {str(r.get("session_id")) for r in rows if r.get("session_id") is not None}
    tiles: list[dict[str, Any]] = [
        {"label": "Sessions", "value": len(sessions)},
        {"label": "Turns", "value": len(_of(rows, "turn"))},
        {"label": "Files changed", "value": len(files)},
        {"label": "Check commands failing now", "value": len(failing)},
        {"label": "Ungated actions", "value": ungated},
        {"label": "Credits", "value": credits, "unit": "credits"},
    ]
    if failing:
        tiles[3]["status"] = "fail"
    if ungated:
        tiles[4]["status"] = "warn"
    return _entry("metrics", {"tiles": tiles})


def turns_by_session(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    turns = sorted(_of(rows, "turn"), key=lambda r: str(r.get("session_id", "")))  # stable: time order kept
    table = []
    for r in turns:
        when = record_time(r)
        table.append({
            "cells": {"session": str(r.get("session_id", "")), "turn": str(r.get("id", "")),
                      "ended_at": format_instant(when) if when else ""},
            "ref": _ref("TURN", r),
        })
    table, truncated = _cut(table, MAX_ROWS)
    columns = [
        {"key": "session", "label": "Session", "type": "text"},
        {"key": "turn", "label": "Turn", "type": "text"},
        {"key": "ended_at", "label": "Ended", "type": "time"},
    ]
    return _entry("table", {"columns": columns, "rows": table}, truncated)


def files_by_session(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    last: dict[tuple[str, str], Mapping[str, Any]] = {}
    for row in _of(rows, "work_diff"):
        last[(str(row.get("session_id", "")), str(row.get("path", "")))] = row
    files = [
        {"path": f"{session}/{path}" if session else path,
         "change": str(row.get("change", "MODIFIED")), "ref": _ref("WORK_DIFF", row)}
        for (session, path), row in sorted(last.items())
    ]
    files, truncated = _cut(files, MAX_ROWS)
    return _entry("file_changes", {"files": files}, truncated)


def check_results(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    per_day: dict[str, int] = {}
    for run in _of(rows, "check_run"):
        day = _day(run)
        per_day[day] = per_day.get(day, 0) + (1 if _status(run) in _FAIL else 0)
    points = [{"x": d, "y": n} for d, n in sorted(per_day.items())]
    points, truncated = _cut(points, MAX_POINTS)
    return _entry("series", {"x_kind": "time", "unit": "failing runs", "points": points}, truncated)


def _chain(
    command: str,
    failed: Mapping[str, Any],
    passed: Mapping[str, Any] | None,
    turns: Sequence[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    start = record_time(failed)
    stop = record_time(passed) if passed is not None else None
    between = [
        t for t in turns
        if (when := record_time(t)) is not None and start is not None and when > start
        and (stop is None or when <= stop)
    ]
    nodes: list[dict[str, Any]] = [
        {"id": f"{command}:{failed.get('id', '')}", "label": f"{command} failed",
         "status": "fail", "ref": _ref("CHECK_RUN", failed)}
    ]
    nodes += [
        {"id": f"{command}:{t.get('id', '')}", "label": f"turn {t.get('id', '')}", "status": "none",
         "ref": _ref("TURN", t)}
        for t in between
    ]
    if passed is not None:
        nodes.append({"id": f"{command}:{passed.get('id', '')}", "label": f"{command} passed",
                      "status": "ok", "ref": _ref("CHECK_RUN", passed)})
    else:
        nodes.append({"id": f"{command}:still_failing", "label": f"{command} still failing", "status": "fail"})
    edges = [{"from": a["id"], "to": b["id"]} for a, b in zip(nodes, nodes[1:], strict=False)]
    return nodes, edges


def fail_fix_chains(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    turns = _of(rows, "turn")
    by_command: dict[str, list[Mapping[str, Any]]] = {}
    for run in _of(rows, "check_run"):
        by_command.setdefault(str(run.get("command", "")), []).append(run)
    nodes: dict[str, dict[str, Any]] = {}
    edges: list[dict[str, str]] = []
    truncated = False
    for command in sorted(by_command):
        open_run: Mapping[str, Any] | None = None
        chains: list[tuple[Mapping[str, Any], Mapping[str, Any] | None]] = []
        for run in by_command[command]:
            if _status(run) in _FAIL and open_run is None:
                open_run = run
            elif _status(run) in _PASS and open_run is not None:
                chains.append((open_run, run))
                open_run = None
        if open_run is not None:
            chains.append((open_run, None))
        for failed, passed in chains:
            chain_nodes, chain_edges = _chain(command, failed, passed, turns)
            fresh = [n for n in chain_nodes if n["id"] not in nodes]
            if len(nodes) + len(fresh) > MAX_GRAPH_NODES or len(edges) + len(chain_edges) > MAX_GRAPH_EDGES:
                truncated = True
                continue
            for node in fresh:
                nodes[node["id"]] = node
            edges.extend(chain_edges)
    return _entry("graph", {"nodes": list(nodes.values()), "edges": edges}, truncated)


def _list_entry(items: list[dict[str, Any]]) -> dict[str, Any]:
    items, truncated = _cut(items, MAX_ROWS)
    return _entry("list", {"items": items}, truncated)


def crashes(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    return _list_entry([
        {"text": f"Session {r.get('session_id', '')} {r.get('reason', r.get('kind'))}", "status": "fail"}
        for r in _of(rows, *_CRASH_KINDS)
    ])


def ungated(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    return _list_entry([
        {"text": str(r.get("action", "")), "status": "warn", "ref": _ref("LEDGER", r)}
        for r in _of(rows, "ungated")
    ])


def approvals(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    waits: dict[str, list[float]] = {}
    counts: dict[str, int] = {}
    for row in _of(rows, "approval"):
        outcome = str(row.get("outcome", "UNKNOWN")).upper()
        counts[outcome] = counts.get(outcome, 0) + 1
        wait = row.get("wait_seconds")
        if isinstance(wait, (int, float)) and not isinstance(wait, bool):
            waits.setdefault(outcome, []).append(float(wait))
    table = [
        {"cells": {
            "outcome": outcome, "count": counts[outcome],
            "median_wait_s": round(statistics.median(waits[outcome]), 3) if outcome in waits else None,
            "longest_wait_s": max(waits[outcome]) if outcome in waits else None,
        }}
        for outcome in sorted(counts)
    ]
    columns = [
        {"key": "outcome", "label": "Outcome", "type": "text"},
        {"key": "count", "label": "Count", "type": "number"},
        {"key": "median_wait_s", "label": "Median wait (s)", "type": "number"},
        {"key": "longest_wait_s", "label": "Longest wait (s)", "type": "number"},
    ]
    table, truncated = _cut(table, MAX_ROWS)
    return _entry("table", {"columns": columns, "rows": table}, truncated)


def usage_per_day(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    totals: dict[str, int] = {}
    for row in _of(rows, "usage"):
        day = _day(row)
        totals[day] = totals.get(day, 0) + _num(row, "credits")
    points = [{"x": d, "y": v} for d, v in sorted(totals.items())]
    points, truncated = _cut(points, MAX_POINTS)
    return _entry("series", {"x_kind": "time", "unit": "credits", "points": points}, truncated)


def budget_warnings(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    return _list_entry([
        {"text": str(r.get("message", r.get("budget_key", "Budget warning"))), "status": "warn"}
        for r in _of(rows, "budget_warning")
    ])


def open_items(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    for command, run in sorted(_latest_by_command(_of(rows, "check_run")).items()):
        if _status(run) in _FAIL:
            items.append({"text": f"Check failing: {command}", "status": "fail", "ref": _ref("CHECK_RUN", run)})
    for row in _of(rows, "approval"):
        if str(row.get("outcome", "")).lower() in _PENDING:
            items.append({"text": f"Approval pending: {row.get('action', '')}", "status": "warn",
                          "ref": _ref("LEDGER", row)})
    turns = _of(rows, "turn")
    for row in _of(rows, "notice"):
        if row.get("code") != "RUN_NEEDS_YOU":
            continue
        when = record_time(row)
        later = any(
            t.get("session_id") == row.get("session_id") and (tw := record_time(t)) is not None
            and when is not None and tw > when
            for t in turns
        )
        if not later:
            items.append({"text": f"Session {row.get('session_id', '')} needs you", "status": "warn"})
    return _list_entry(items)


ENTRIES: dict[str, Callable[[Sequence[Mapping[str, Any]]], dict[str, Any]]] = {
    "project.summary_tiles": summary_tiles,
    "project.turns_by_session": turns_by_session,
    "project.files_by_session": files_by_session,
    "project.check_results": check_results,
    "project.fail_fix_chains": fail_fix_chains,
    "project.crashes": crashes,
    "project.ungated": ungated,
    "project.approvals": approvals,
    "project.usage_per_day": usage_per_day,
    "project.budget_warnings": budget_warnings,
    "project.open_items": open_items,
}


def build_project_catalog(
    project_id: str | None,
    window_start: Any,
    window_end: Any,
    records: Iterable[Mapping[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Compute the eleven project entries from the records inside the window."""
    rows = records_in_window(records, project_id, window_start, window_end)
    return {name: fn(rows) for name, fn in ENTRIES.items()}
