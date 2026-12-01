"""Notebook views, expressed with the engine's view system.

The engine separates *what to show* from *the data*. A ``ViewSpec`` (a tree of components such as
timeline, table and graph, each bound to a name) is checked by the engine's ``validate_view_spec``
against the catalog of binds that exist and the data shape each one has. The data is typed
``ViewData`` (timeline, table, graph, metrics), wrapped in a ``ViewDocument`` with a SHA-256 of the
data. The Android app and the audit web page render from this document instead of building their
own layout.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from capme.csp.models import ComparativeMatrix, MatrixAttribute, MatrixCell, MatrixEntity
from capme.views.spec import (
    GraphEdge,
    GraphNode,
    GraphValue,
    MetricsValue,
    MetricTile,
    TableColumn,
    TableRow,
    TableValue,
    TimelineItem,
    TimelineValue,
    ViewData,
    ViewDocument,
    ViewRef,
    ViewSpec,
    canonical_data_sha256,
)
from capme.views.validate import validate_view_spec

from . import clock
from .profiles import DEFAULT_PROFILE_ID, Profile, registry
from .notes import LABELS
from .parse import NOTE_PREFIX
from .state import entity_of, span_kind
from .storage import StoredRun

TEMPLATE_DIR = Path(__file__).resolve().parent / "view_templates"

# The binds each template uses and the data shape behind each. The engine's validator checks every
# component's bind against this and rejects a component that cannot show that shape.
TIMELINE_SCOPE = {
    "notebook.summary": {"shape": "metrics"},
    "notebook.timeline": {"shape": "timeline"},
    "notebook.graph": {"shape": "graph"},
    "notebook.runs": {"shape": "table"},
}
DIFF_SCOPE = {
    "notebook.diff_summary": {"shape": "metrics"},
    "notebook.diff": {"shape": "table"},
}


class ViewError(ValueError):
    """A view spec the engine's validator rejected."""


def load_spec(template_id: str, scope: dict[str, dict[str, str]]) -> ViewSpec:
    """Load a notebook template and check it with the engine's view validator."""
    document = json.loads((TEMPLATE_DIR / f"{template_id}.json").read_text(encoding="utf-8"))
    result = validate_view_spec(document, scope)
    if not result.accepted:
        raise ViewError(f"view template {template_id!r} rejected: {result.reason}")
    return ViewSpec.model_validate(document)


def _document(spec: ViewSpec, data: dict[str, ViewData | None]) -> ViewDocument:
    return ViewDocument(
        spec=spec, data=data, data_sha256=canonical_data_sha256(data), computed_at=clock.now()
    )


def _status(run: StoredRun) -> str:
    return "warn" if run.csp.epistemic_summary.has_unresolved_conflict else "ok"


def _ref(run: StoredRun) -> ViewRef:
    return ViewRef(kind="CSP", id=str(run.csp.message_id))


def _changes_text(run: StoredRun, profile: Profile) -> str:
    parts = []
    for span in run.csp.provenance_ledger:
        if span_kind(span) == "change":
            variable = profile.variable(span.claim_predicate or "")
            unit = f" {variable.unit}" if variable and variable.unit else ""
            parts.append(f"{entity_of(span)} {_num(span.value)}{unit}".strip())
    return ", ".join(parts)


def _measured_text(run: StoredRun, profile: Profile) -> str:
    parts = []
    for span in run.csp.provenance_ledger:
        if span_kind(span) == "meas":
            variable = profile.variable(span.claim_predicate or "")
            unit = f" {variable.unit}" if variable and variable.unit else ""
            label = variable.label if variable else (span.claim_predicate or "")
            parts.append(f"{label} {_num(span.value)}{unit}".strip())
    return ", ".join(parts)


def _notes_text(run: StoredRun) -> str:
    parts = []
    for span in run.csp.provenance_ledger:
        if span_kind(span) == "note":
            category = (span.claim_predicate or "").removeprefix(NOTE_PREFIX)
            parts.append(f"{LABELS.get(category, 'Noted')}: {span.value or ''}")
    return "; ".join(parts)


def _latest_goal(runs: list[StoredRun]) -> tuple[str, str] | None:
    for run in reversed(runs):
        for span in reversed(run.csp.provenance_ledger):
            if span_kind(span) == "note" and span.claim_predicate == f"{NOTE_PREFIX}goal" and span.value:
                return span.value, span.span_id
    return None


def _num(value: str | None) -> str:
    try:
        return f"{float(value):g}" if value is not None else "?"
    except ValueError:
        return value or "?"


def timeline_document(runs: list[StoredRun], profile: Profile | None = None) -> ViewDocument:
    """The run timeline: summary tiles, a timeline, the chain of runs as a graph, and a table."""
    profile = profile or registry.get(DEFAULT_PROFILE_ID)
    spec = load_spec("notebook_timeline", TIMELINE_SCOPE)
    ordered = sorted(runs, key=lambda r: r.run_number)
    conflicts = sum(1 for r in ordered if r.csp.epistemic_summary.has_unresolved_conflict)

    tiles = [
        MetricTile(label="Runs", value=len(ordered)),
        MetricTile(label="Conflicts", value=conflicts, status="warn" if conflicts else "ok"),
    ]
    goal = _latest_goal(ordered)
    if goal is not None:
        tiles.insert(0, MetricTile(label="Goal", value=goal[0], ref=ViewRef(kind="SPAN", id=goal[1])))
    metric = profile.metric
    if metric and ordered:
        latest = next(
            (s for r in reversed(ordered) for s in r.csp.provenance_ledger
             if span_kind(s) == "meas" and s.claim_predicate == metric),
            None,
        )
        variable = profile.variable(metric)
        if latest is not None and variable is not None:
            tiles.append(MetricTile(
                label=f"Latest {variable.label.lower()}",
                value=_num(latest.value),
                unit=variable.unit or None,
                ref=ViewRef(kind="SPAN", id=latest.span_id),
            ))

    timeline = [
        TimelineItem(
            at=r.captured_at,
            kind="conflict" if r.csp.epistemic_summary.has_unresolved_conflict else "run",
            text=f"Run {r.run_number}: {r.csp.spoken_projection.bluf_headline}",
            ref=_ref(r),
        )
        for r in ordered
    ]
    graph = GraphValue(
        nodes=[GraphNode(id=f"run:{r.run_number}", label=f"Run {r.run_number}", status=_status(r), ref=_ref(r))  # type: ignore[arg-type]
               for r in ordered],
        edges=[GraphEdge(**{"from": f"run:{a.run_number}", "to": f"run:{b.run_number}", "label": "precedes"})
               for a, b in zip(ordered, ordered[1:], strict=False)],
    )
    table = TableValue(
        columns=[
            TableColumn(key="run", label="Run", type="number"),
            TableColumn(key="status", label="Status", type="status"),
            TableColumn(key="changed", label="Changed", type="text"),
            TableColumn(key="measured", label="Measured", type="text"),
            TableColumn(key="notes", label="Notes", type="text"),
            TableColumn(key="said", label="Spoken", type="text"),
        ],
        rows=[
            TableRow(
                cells={
                    "run": r.run_number,
                    "status": _status(r),
                    "changed": _changes_text(r, profile),
                    "measured": _measured_text(r, profile),
                    "notes": _notes_text(r),
                    "said": r.csp.spoken_projection.bluf_headline,
                },
                ref=_ref(r),
            )
            for r in ordered
        ],
    )
    return _document(spec, {
        "notebook.summary": ViewData(shape="metrics", value=MetricsValue(tiles=tiles)),  # type: ignore[arg-type]
        "notebook.timeline": ViewData(shape="timeline", value=TimelineValue(items=timeline)),  # type: ignore[arg-type]
        "notebook.graph": ViewData(shape="graph", value=graph),  # type: ignore[arg-type]
        "notebook.runs": ViewData(shape="table", value=table),  # type: ignore[arg-type]
    })


def diff_document(
    first: StoredRun, second: StoredRun, rows: list[dict[str, Any]], profile: Profile | None = None
) -> ViewDocument:
    """A side-by-side comparison of two runs, from the rows the service computed."""
    profile = profile or registry.get(DEFAULT_PROFILE_ID)
    spec = load_spec("notebook_diff", DIFF_SCOPE)
    changed = sum(1 for r in rows if r["differs"])
    tiles = [
        MetricTile(label=f"Run {first.run_number} vs run {second.run_number}", value=f"{changed} differ"),
        MetricTile(label="Compared", value=len(rows)),
    ]
    table = TableValue(
        columns=[
            TableColumn(key="attribute", label="What", type="text"),
            TableColumn(key="a", label=f"Run {first.run_number}", type="text"),
            TableColumn(key="b", label=f"Run {second.run_number}", type="text"),
            TableColumn(key="delta", label="Change", type="number"),
            TableColumn(key="status", label="Status", type="status"),
        ],
        rows=[
            TableRow(cells={
                "attribute": _label(profile, r["attribute"]),
                "a": _num(r["a"]) if r["a"] is not None else "",
                "b": _num(r["b"]) if r["b"] is not None else "",
                "delta": r["delta"],
                "status": "warn" if r["differs"] else "ok",
            })
            for r in rows
        ],
    )
    return _document(spec, {
        "notebook.diff_summary": ViewData(shape="metrics", value=MetricsValue(tiles=tiles)),  # type: ignore[arg-type]
        "notebook.diff": ViewData(shape="table", value=table),  # type: ignore[arg-type]
    })


def _label(profile: Profile, attribute: str) -> str:
    """"voltage_v" becomes "Output voltage". A component such as "R1" stays as it is."""
    variable = profile.variable(attribute)
    return variable.label if variable else attribute


def comparison_matrix(first: StoredRun, second: StoredRun, profile: Profile | None = None) -> ComparativeMatrix | None:
    """Two runs as entities, every parameter and measurement as an attribute, each cell citing its span."""
    profile = profile or registry.get(DEFAULT_PROFILE_ID)
    attributes: dict[str, MatrixAttribute] = {}
    cells: list[MatrixCell] = []
    for run in (first, second):
        for span in run.csp.provenance_ledger:
            if span_kind(span) not in ("change", "meas") or not span.claim_predicate:
                continue
            attribute_id = (
                span.claim_predicate if span_kind(span) == "meas" else f"{entity_of(span)}_{span.claim_predicate}"
            )[:64]  # the engine's Id type allows 64 characters
            if attribute_id not in attributes:
                variable = profile.variable(span.claim_predicate)
                label = variable.label if variable else span.claim_predicate
                attributes[attribute_id] = MatrixAttribute(
                    attribute_id=attribute_id,
                    label=label if span_kind(span) == "meas" else f"{entity_of(span)} {label.lower()}",
                    priority_rank=len(attributes) + 1,
                    unit=variable.unit if variable and variable.unit else None,
                    concept_key=span.claim_predicate,
                )
            value: float | str | None
            try:
                value = float(span.value) if span.value is not None else None
            except ValueError:
                value = span.value  # a choice: the word
            cells.append(MatrixCell(
                entity_id=f"run:{run.run_number}", attribute_id=attribute_id, value=value,
                provenance_span_ids=[span.span_id],
            ))
    if not cells:
        return None
    return ComparativeMatrix(
        entities=[MatrixEntity(entity_id=f"run:{r.run_number}", label=f"Run {r.run_number}") for r in (first, second)],
        attributes=list(attributes.values()),
        cells=cells,
    )
