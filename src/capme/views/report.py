"""Project_Report: window, store, reopen, mark seen, routes (design A27; Req 27.1, 27.8, 27.11).

A report holds the records of one Project inside ``(window_start, window_end]``. It is stored with
its View_Spec, Arrangement, resolved data and the SHA-256 of that data. Reopening reads the stored
row: no catalog call and no model call. The marker only moves forward.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from capme.views.arranger import (
    apply_arrangement,
    arrange_report_async,
    default_arrangement,
    run_sync,
    template_sections,
)
from capme.views.project_catalog import (
    build_project_catalog,
    format_instant,
    parse_instant,
    records_in_window,
)
from capme.views.narrative import NarrateFn, NarrativeResult, narrative_entries
from capme.views.spec import ViewData, canonical_data_sha256
from capme.views.validate import load_template, validate_view_spec

log = logging.getLogger("capme.views")

BUSY_TIMEOUT_S = 15.0

DEFAULT_TEMPLATE_ID = "catch_up"
REPORT_TEMPLATE_IDS = ("catch_up", "failures_and_fixes", "what_changed", "cost")
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_MIGRATION = Path(__file__).resolve().parents[1] / "memory" / "migrations" / "l3" / "0003_reports.sql"


class ReportError(ValueError):
    """A report cannot be generated (unknown template, bad window, invalid layout)."""


@contextmanager
def named_failures(what: str) -> Iterator[None]:
    """Turn an unexpected exception into ``500 REPORT_FAILED: <ExceptionType>``.

    The traceback goes to the log. The response carries only the exception type, never its text,
    so a path or a value from the database cannot leak. HTTP errors pass through unchanged.
    """
    try:
        yield
    except HTTPException:
        raise
    except sqlite3.OperationalError as exc:
        log.exception("report %s failed", what)
        if "locked" in str(exc) or "busy" in str(exc):
            # The agent is writing to the same L3 file. The wait already ran out; ask the user to retry.
            raise HTTPException(status_code=503, detail="REPORT_BUSY: the database is busy, try again") from exc
        raise HTTPException(status_code=500, detail=f"REPORT_FAILED: {type(exc).__name__}") from exc
    except Exception as exc:
        log.exception("report %s failed", what)
        raise HTTPException(status_code=500, detail=f"REPORT_FAILED: {type(exc).__name__}") from exc


def build_data_catalog(
    project_id: str | None,
    window_start: Any,
    window_end: Any,
    records: Iterable[Mapping[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    """The project Data_Catalog entries for the window (Req 27.3)."""
    return build_project_catalog(project_id, window_start, window_end, records)


# ---------- store -----------------------------------------------------------


class ReportStore:
    """Reports and Last_Viewed_Markers in the L3 tables of migration 0003."""

    def __init__(self, path: str | Path = ":memory:") -> None:
        self._lock = threading.Lock()
        # The agent writes to the same L3 file; wait for it instead of failing at once.
        self._db = sqlite3.connect(str(path), timeout=BUSY_TIMEOUT_S, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        if str(path) != ":memory:":
            self._db.execute("PRAGMA journal_mode=WAL")
        has = self._db.execute("SELECT 1 FROM sqlite_master WHERE name='project_reports'").fetchone()
        if not has:
            self._db.executescript(_MIGRATION.read_text(encoding="utf-8"))
            self._db.commit()

    def close(self) -> None:
        self._db.close()

    def insert(self, row: Mapping[str, Any]) -> None:
        with self._lock:
            self._db.execute(
                "INSERT INTO project_reports (report_id, project_id, client_id, window_start, window_end,"
                " template_id, spec_json, arrangement_json, data_json, data_sha256, layout, created_at)"
                " VALUES (:report_id,:project_id,:client_id,:window_start,:window_end,:template_id,"
                ":spec_json,:arrangement_json,:data_json,:data_sha256,:layout,:created_at)",
                dict(row),
            )
            self._db.commit()

    def get(self, report_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM project_reports WHERE report_id=?", (report_id,)).fetchone()
        return None if row is None else _report_of(row)

    def list(self, project_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM project_reports WHERE project_id=? ORDER BY created_at DESC, report_id",
                (project_id,),
            ).fetchall()
        keep = ("report_id", "project_id", "client_id", "window_start", "window_end",
                "template_id", "layout", "created_at")
        return [{k: r[k] for k in keep} for r in rows]

    def get_marker(self, project_id: str, client_id: str) -> dict[str, str] | None:
        with self._lock:
            row = self._db.execute(
                "SELECT last_viewed_at FROM view_markers WHERE project_id=? AND client_id=?",
                (project_id, client_id),
            ).fetchone()
        if row is None:
            return None
        return {"project_id": project_id, "client_id": client_id, "last_viewed_at": row["last_viewed_at"]}

    def advance_marker(self, project_id: str, client_id: str, instant: datetime) -> dict[str, str]:
        """Set the marker to ``max(current, instant)``. It never moves backwards."""
        with self._lock:
            row = self._db.execute(
                "SELECT last_viewed_at FROM view_markers WHERE project_id=? AND client_id=?",
                (project_id, client_id),
            ).fetchone()
            current = parse_instant(row["last_viewed_at"]) if row else None
            newest = max(instant, current) if current else instant
            self._db.execute(
                "INSERT INTO view_markers (project_id, client_id, last_viewed_at) VALUES (?,?,?)"
                " ON CONFLICT(project_id, client_id) DO UPDATE SET last_viewed_at=excluded.last_viewed_at",
                (project_id, client_id, format_instant(newest)),
            )
            self._db.commit()
        return {"project_id": project_id, "client_id": client_id, "last_viewed_at": format_instant(newest)}


def _report_of(row: sqlite3.Row) -> dict[str, Any]:
    arrangement = row["arrangement_json"]
    return {
        "report_id": row["report_id"], "project_id": row["project_id"], "client_id": row["client_id"],
        "window_start": row["window_start"], "window_end": row["window_end"],
        "template_id": row["template_id"], "spec": json.loads(row["spec_json"]),
        "arrangement": None if arrangement is None else json.loads(arrangement),
        "data": json.loads(row["data_json"]), "data_sha256": row["data_sha256"],
        "layout": row["layout"], "label": "default layout" if row["layout"] == "DEFAULT" else None,
        "created_at": row["created_at"],
    }


_DEFAULT_STORE = ReportStore()


def _store(store: ReportStore | None) -> ReportStore:
    return store if store is not None else _DEFAULT_STORE


# ---------- generation ------------------------------------------------------


def prune_unknown_binds(template: Mapping[str, Any], known: Iterable[str]) -> tuple[dict[str, Any], list[str]]:
    """The template without the data nodes whose entry this build does not produce, and the entries left out.

    A template file is read from disk on each request, so it can be newer than the code that is running. One
    unknown entry must not fail the whole report: only that block is left out, and the rest is generated. A
    section left with no block is dropped too. A template in the ``sections`` form is returned unchanged.
    """
    names = set(known)
    missing: list[str] = []

    def prune(node: Mapping[str, Any]) -> dict[str, Any] | None:
        bind = node.get("bind")
        if isinstance(bind, str) and bind not in names:
            missing.append(bind)
            return None
        out = dict(node)
        children = node.get("children")
        if isinstance(children, list):
            kept = [c for c in (prune(ch) for ch in children if isinstance(ch, Mapping)) if c is not None]
            if node.get("kind") == "section" and not kept:
                return None
            out["children"] = kept
        return out

    root = template.get("root")
    if not isinstance(root, Mapping):
        return dict(template), missing
    pruned = prune(root)
    result = dict(template)
    result["root"] = pruned if pruned is not None else {**root, "children": []}
    return result, missing



def _dump(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


async def generate_project_report_async(
    project_id: str,
    client_id: str,
    window_start: Any = None,
    window_end: Any = None,
    template_id: str = DEFAULT_TEMPLATE_ID,
    template: Mapping[str, Any] | None = None,
    records: Iterable[Mapping[str, Any]] | None = None,
    catalog: Mapping[str, Any] | None = None,
    provider: Any = None,
    budget: Any = None,
    project: Any = None,
    store: ReportStore | None = None,
    project_created_at: Any = None,
    now: datetime | None = None,
    llm_provider: Any = None,
    budget_guard: Any = None,
    enrich: Callable[[datetime, datetime], list[Mapping[str, Any]]] | None = None,
    narrate: NarrateFn | None = None,
) -> dict[str, Any]:
    """Build, arrange, validate and store one report. ``window_end`` is fixed on entry."""
    target = _store(store)
    started = now or datetime.now(UTC)
    end = parse_instant(window_end) if window_end is not None else started
    if end is None:
        raise ReportError("window_end is not an ISO-8601 instant")
    if window_start is not None:
        start = parse_instant(window_start)
    else:
        marker = target.get_marker(project_id, client_id)
        start = parse_instant(marker["last_viewed_at"]) if marker else parse_instant(project_created_at)
        start = start or _EPOCH
    if start is None or start >= end:
        raise ReportError("window_start must be before window_end")
    chosen = dict(template) if template is not None else load_template(template_id)
    if chosen is None:
        raise ReportError(f"unknown template {template_id!r}")
    chosen.setdefault("template_id", template_id)

    if catalog is None and enrich is not None:
        try:
            records = [*(records or []), *await asyncio.to_thread(enrich, start, end)]
        except Exception:
            log.exception("the details of the window could not be read; the report has the counts only")
    entries = dict(catalog) if catalog is not None else build_project_catalog(
        project_id, start, end, records)
    # The narrative entries are always present, so a template that binds them validates; a window the
    # narrative was not asked for says so. Entries a caller supplied are kept as they are.
    shows_narrative = any(
        node.bind.startswith("narrative.")
        for section in template_sections(chosen, {})[1]
        for node in section.nodes
    )
    if catalog is None and narrate is not None and shows_narrative:
        result = await narrate(project_id, start, end, list(records or []), project=project)
    else:
        result = NarrativeResult(reason="it was not requested")
    entries = {**narrative_entries(result), **entries}
    chosen, left_out = prune_unknown_binds(chosen, entries)
    if left_out:
        log.warning("report template %s binds entries this build does not produce: %s", template_id, sorted(set(left_out)))
    shapes = {k: str(v["shape"]) for k, v in entries.items() if isinstance(v, Mapping) and "shape" in v}
    _, sections = template_sections(chosen, shapes)
    data: dict[str, Any] = {}
    for section in sections:
        for node in section.nodes:
            if node.bind in entries:
                data[node.bind] = ViewData.model_validate(entries[node.bind]).model_dump(
                    mode="json", by_alias=True)

    outcome = await arrange_report_async(
        chosen, data, provider=provider if provider is not None else llm_provider,
        budget=budget if budget is not None else budget_guard,
        project=project, project_id=project_id, shapes=shapes)
    arrangement, layout = outcome.arrangement, outcome.layout
    built = apply_arrangement(chosen, data, arrangement, shapes)
    if layout == "ARRANGED" and not validate_view_spec(built["spec"], built["data"]).accepted:
        arrangement, layout = default_arrangement(chosen, data, shapes), "DEFAULT"
        built = apply_arrangement(chosen, data, arrangement, shapes)
    verdict = validate_view_spec(built["spec"], built["data"])
    if not verdict.accepted:
        raise ReportError(f"report layout rejected: {verdict.reason}")
    parsed = {k: ViewData.model_validate(v) for k, v in built["data"].items()}
    digest = canonical_data_sha256(parsed)  # type: ignore[arg-type]
    plain = {k: v.model_dump(mode="json", by_alias=True) for k, v in sorted(parsed.items())}

    report_id = str(uuid4())
    await asyncio.to_thread(target.insert, {
        "report_id": report_id, "project_id": project_id, "client_id": client_id,
        "window_start": format_instant(start), "window_end": format_instant(end),
        "template_id": str(chosen["template_id"]), "spec_json": _dump(built["spec"]),
        "arrangement_json": _dump(arrangement.model_dump(mode="json")), "data_json": _dump(plain),
        "data_sha256": digest, "layout": layout, "created_at": format_instant(started),
    })
    stored = await asyncio.to_thread(target.get, report_id)
    if stored is None:
        raise ReportError("the stored report could not be read back")
    return stored


def generate_project_report(
    project_id: str,
    client_id: str,
    window_start: Any = None,
    window_end: Any = None,
    template_id: str = DEFAULT_TEMPLATE_ID,
    template: Mapping[str, Any] | None = None,
    records: Iterable[Mapping[str, Any]] | None = None,
    catalog: Mapping[str, Any] | None = None,
    provider: Any = None,
    budget: Any = None,
    project: Any = None,
    store: ReportStore | None = None,
    project_created_at: Any = None,
    now: datetime | None = None,
    llm_provider: Any = None,
    budget_guard: Any = None,
) -> dict[str, Any]:
    """Synchronous form of ``generate_project_report_async``."""
    return run_sync(generate_project_report_async(
        project_id, client_id, window_start, window_end, template_id, template, records, catalog,
        provider, budget, project, store, project_created_at, now, llm_provider, budget_guard))


def reopen_report(report_id: str, store: ReportStore | None = None) -> dict[str, Any]:
    """Return the stored report. Reads one row; it calls neither the catalog nor a model."""
    found = _store(store).get(report_id)
    if found is None:
        raise KeyError(report_id)
    return found


def mark_report_seen(report_id: str, store: ReportStore | None = None) -> dict[str, str]:
    """Move the marker to ``max(last_viewed_at, window_end)`` of the report (Req 27.1)."""
    target = _store(store)
    found = target.get(report_id)
    if found is None:
        raise KeyError(report_id)
    end = parse_instant(found["window_end"])
    assert end is not None
    return target.advance_marker(found["project_id"], found["client_id"], end)


def get_view_marker(project_id: str, client_id: str, store: ReportStore | None = None) -> dict[str, str] | None:
    return _store(store).get_marker(project_id, client_id)


def unseen_counts(
    project_id: str,
    client_id: str,
    records: Iterable[Mapping[str, Any]],
    project_created_at: Any = None,
    store: ReportStore | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Counts of records since the marker, by kind, and the open items (Req 27.2)."""
    end = now or datetime.now(UTC)
    marker = _store(store).get_marker(project_id, client_id)
    start = (parse_instant(marker["last_viewed_at"]) if marker else parse_instant(project_created_at)) or _EPOCH
    rows = records_in_window(records, project_id, start, end) if start < end else []
    counts: dict[str, int] = {}
    for row in rows:
        kind = str(row.get("kind", ""))
        counts[kind] = counts.get(kind, 0) + 1
    entries = build_project_catalog(project_id, start, end, rows) if rows else {}
    open_items = entries.get("project.open_items", {}).get("value", {}).get("items", [])
    return {
        "project_id": project_id, "client_id": client_id,
        "since": format_instant(start), "until": format_instant(end),
        "counts": dict(sorted(counts.items())), "open_items": len(open_items),
    }


# ---------- routes ----------------------------------------------------------


@dataclass(frozen=True)
class ProjectSource:
    records: list[Mapping[str, Any]]
    created_at: Any = None
    project: Any = None
    #: Reads the bulky records (what was asked, said and decided) of one window. Called by report
    #: generation only, with the window it fixed, so the unseen counts stay cheap.
    enrich: Callable[[datetime, datetime], list[Mapping[str, Any]]] | None = None


class ReportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: str = Field(min_length=1, max_length=128)
    window: Literal["since_marker", "range"] = "since_marker"
    start: str | None = None
    end: str | None = None
    template_id: str = DEFAULT_TEMPLATE_ID


def build_reports_router(
    source: Callable[[str], ProjectSource | None],
    store: ReportStore | None = None,
    provider: Any = None,
    budget: Any = None,
    narrate: NarrateFn | None = None,
) -> APIRouter:
    """Routes of design A27. ``source`` returns the Project's records, or None when unknown."""
    router = APIRouter()
    target = _store(store)

    def project_or_404(project_id: str) -> ProjectSource:
        with named_failures("source"):
            found = source(project_id)
        if found is None:
            raise HTTPException(status_code=404, detail="unknown project")
        return found

    @router.get("/api/projects/{project_id}/unseen")
    def unseen(project_id: str, client_id: str) -> dict[str, Any]:
        found = project_or_404(project_id)
        with named_failures("unseen"):
            return unseen_counts(project_id, client_id, found.records, found.created_at, target)

    @router.post("/api/projects/{project_id}/reports")
    async def create(project_id: str, body: ReportRequest) -> dict[str, Any]:
        found = project_or_404(project_id)
        if load_template(body.template_id) is None or body.template_id not in REPORT_TEMPLATE_IDS:
            raise HTTPException(status_code=404, detail="unknown report template")
        start: str | None = None
        end: str | None = None
        if body.window == "range":
            if body.start is None or body.end is None:
                raise HTTPException(status_code=422, detail="range needs start and end")
            start, end = body.start, body.end
        with named_failures("generate"):
            try:
                return await generate_project_report_async(
                    project_id, body.client_id, window_start=start, window_end=end,
                    template_id=body.template_id, records=found.records, provider=provider,
                    budget=budget, project=found.project, store=target,
                    project_created_at=found.created_at, enrich=found.enrich, narrate=narrate)
            except ReportError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/api/projects/{project_id}/reports")
    def listing(project_id: str) -> list[dict[str, Any]]:
        project_or_404(project_id)
        with named_failures("list"):
            return target.list(project_id)

    @router.get("/api/reports/{report_id}")
    def reopen(report_id: str) -> dict[str, Any]:
        with named_failures("reopen"):
            try:
                return reopen_report(report_id, target)
            except KeyError:
                raise HTTPException(status_code=404, detail="unknown report") from None

    @router.post("/api/reports/{report_id}/seen")
    def seen(report_id: str) -> dict[str, str]:
        with named_failures("seen"):
            try:
                return mark_report_seen(report_id, target)
            except KeyError:
                raise HTTPException(status_code=404, detail="unknown report") from None

    return router
