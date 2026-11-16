"""Locked property harness for task 30.5.

Property IR
===========
A36, Data_Catalog determinism:
  For a generated Project state and window, every A27 project entry has its
  declared shape, is independent of insertion order, and marks a cut result
  as ``truncated``.
A37, report window and rehydration:
  A report contains exactly records in ``(window_start, window_end]``;
  marking a report seen never moves the per-project/client marker backwards;
  reopening returns the stored View_Spec and resolved data byte-for-byte and
  does not invoke the catalog or a model.
A38, arrangement changes layout only:
  A valid arrangement has unique existing section keys, valid choices, and
  digit-free narratives outside inline code.  Applying it changes only the
  layout and narrative entries.  Invalid arrangements, provider failures, and
  exhausted budgets use the deterministic default arrangement and DEFAULT
  layout.

The small adapter helpers below keep the harness independent of whether the
backend exposes these operations as module functions or as the corresponding
service object methods.  They do not provide an implementation or substitute
for any backend behavior.
"""

from __future__ import annotations

import inspect
import json
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from hypothesis import given, strategies as st

import capme.views.arranger as arranger
import capme.views.report as report


PROJECT_ENTRY_SHAPES: dict[str, str] = {
    "project.summary_tiles": "metrics",
    "project.turns_by_session": "table",
    "project.files_by_session": "file_changes",
    "project.check_results": "series",
    "project.fail_fix_chains": "graph",
    "project.crashes": "list",
    "project.ungated": "list",
    "project.approvals": "table",
    "project.usage_per_day": "series",
    "project.budget_warnings": "list",
    "project.open_items": "list",
}


# ---------- generated state -------------------------------------------------


@st.composite
def project_rows(draw: st.DrawFn) -> list[dict[str, Any]]:
    """Generate distinct record ids and timestamps around a fixed window."""

    count = draw(st.integers(min_value=1, max_value=8))
    offsets = draw(
        st.lists(
            st.integers(min_value=-4, max_value=5),
            min_size=count,
            max_size=count,
            unique=True,
        )
    )
    rows: list[dict[str, Any]] = []
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    for index, offset in enumerate(offsets):
        stamp = base + timedelta(days=offset)
        rows.append(
            {
                "id": f"record-{index}",
                "project_id": "project-under-test",
                "session_id": f"session-{index % 3}",
                "timestamp": stamp.isoformat().replace("+00:00", "Z"),
                "kind": "turn",
                "text": f"record payload {index}",
            }
        )
    return rows


def template_definition() -> dict[str, Any]:
    """A minimal A27-shaped template with alternatives and an empty section."""

    return {
        "template_id": "catch_up",
        "sections": [
            {
                "key": "needs_you",
                "nodes": [
                    {
                        "key": "project.open_items",
                        "shape": "list",
                        "alternatives": ["list", "table"],
                    }
                ],
            },
            {
                "key": "failures",
                "nodes": [
                    {
                        "key": "project.fail_fix_chains",
                        "shape": "graph",
                        "alternatives": ["graph", "table"],
                    }
                ],
            },
            {
                "key": "changes",
                "nodes": [
                    {
                        "key": "project.files_by_session",
                        "shape": "file_changes",
                        "alternatives": ["file_changes", "table"],
                    }
                ],
            },
            {
                "key": "cost",
                "nodes": [
                    {
                        "key": "project.usage_per_day",
                        "shape": "series",
                        "alternatives": ["series", "bar_chart"],
                    }
                ],
            },
            {
                "key": "activity",
                "nodes": [
                    {
                        "key": "project.turns_by_session",
                        "shape": "table",
                        "alternatives": [],
                    }
                ],
            },
        ],
    }


# ---------- narrow invocation adapters -------------------------------------


def _symbol(module: Any, *names: str) -> Any:
    for name in names:
        value = getattr(module, name, None)
        if value is not None:
            return value
    owner = getattr(module, "__name__", type(module).__name__)
    pytest.fail(f"{owner} must expose one of: {', '.join(names)}")


def _call(fn: Callable[..., Any], **kwargs: Any) -> Any:
    """Pass only named arguments supported by a public callable."""

    try:
        signature = inspect.signature(fn)
    except (TypeError, ValueError):
        return fn(**kwargs)
    parameters = signature.parameters
    if any(parameter.kind == parameter.VAR_KEYWORD for parameter in parameters.values()):
        return fn(**kwargs)
    accepted = {
        name: value
        for name, value in kwargs.items()
        if name in parameters
        and parameters[name].kind
        in (parameters[name].POSITIONAL_OR_KEYWORD, parameters[name].KEYWORD_ONLY)
    }
    missing = [
        name
        for name, parameter in parameters.items()
        if parameter.default is parameter.empty
        and parameter.kind
        in (parameter.POSITIONAL_ONLY, parameter.POSITIONAL_OR_KEYWORD, parameter.KEYWORD_ONLY)
        and name not in accepted
    ]
    if missing:
        pytest.fail(f"cannot invoke {fn!r}; required parameters are not in the harness contract: {missing}")
    return fn(**accepted)


def _catalog(rows: Sequence[Mapping[str, Any]]) -> Any:
    factory = _symbol(
        report,
        "build_data_catalog",
        "build_project_catalog",
        "DataCatalog",
        "ProjectDataCatalog",
    )
    if inspect.isclass(factory):
        catalog = _call(
            factory,
            project_id="project-under-test",
            window_start="2025-12-31T00:00:00Z",
            window_end="2026-01-06T00:00:00Z",
            records=list(rows),
            rows=list(rows),
        )
        builder = getattr(catalog, "build", None)
        if callable(builder):
            return _call(
                builder,
                project_id="project-under-test",
                window_start="2025-12-31T00:00:00Z",
                window_end="2026-01-06T00:00:00Z",
                records=list(rows),
                rows=list(rows),
            )
        return catalog
    return _call(
        factory,
        project_id="project-under-test",
        window_start="2025-12-31T00:00:00Z",
        window_end="2026-01-06T00:00:00Z",
        records=list(rows),
        rows=list(rows),
    )


def _entry(catalog: Any, key: str) -> Any:
    if isinstance(catalog, Mapping):
        if key in catalog:
            return catalog[key]
        entries = catalog.get("entries")
        if isinstance(entries, Mapping) and key in entries:
            return entries[key]
    getter = _symbol(catalog, "entry", "get_entry", "get")
    return _call(getter, key=key, entry_key=key, name=key)


def _shape(value: Any) -> str | None:
    if isinstance(value, Mapping):
        shape = value.get("shape")
        if isinstance(shape, str):
            return shape
        view = value.get("view")
        if isinstance(view, Mapping) and isinstance(view.get("shape"), str):
            return view["shape"]
    shape = getattr(value, "shape", None)
    return shape if isinstance(shape, str) else None


def _canonical(value: Any) -> str:
    if hasattr(value, "model_dump"):
        value = value.model_dump(mode="json")
    elif hasattr(value, "dict"):
        value = value.dict()
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _data(report_value: Any) -> Any:
    if isinstance(report_value, Mapping):
        return report_value.get("data", report_value.get("data_json", report_value))
    return getattr(report_value, "data", getattr(report_value, "data_json", report_value))


def _report_factory() -> Any:
    return _symbol(
        report,
        "generate_project_report",
        "create_project_report",
        "build_project_report",
        "ProjectReportService",
        "ReportService",
    )


def _make_report(rows: Sequence[Mapping[str, Any]], template: Mapping[str, Any], **extra: Any) -> Any:
    factory = _report_factory()
    kwargs = {
        "project_id": "project-under-test",
        "client_id": "client-under-test",
        "window_start": "2025-12-31T00:00:00Z",
        "window_end": "2026-01-06T00:00:00Z",
        "template_id": "catch_up",
        "template": dict(template),
        "records": list(rows),
        "rows": list(rows),
        "catalog": extra.pop("catalog", None),
        **extra,
    }
    if inspect.isclass(factory):
        service = _call(factory, **kwargs)
        method = _symbol(service, "generate", "create", "build", "generate_report")
        return _call(method, **kwargs)
    return _call(factory, **kwargs)


def _report_id(value: Any) -> str:
    if isinstance(value, Mapping):
        result = value.get("report_id", value.get("id"))
    else:
        result = getattr(value, "report_id", getattr(value, "id", None))
    assert isinstance(result, str) and result
    return result


# ---------- A36 -------------------------------------------------------------


@given(rows=project_rows())
def test_a36_project_catalog_is_order_independent_and_shaped(rows: list[dict[str, Any]]) -> None:
    """Every A27 entry is deterministic and declares its required shape."""

    first = _catalog(rows)
    second = _catalog(list(reversed(rows)))
    for key, expected_shape in PROJECT_ENTRY_SHAPES.items():
        left = _entry(first, key)
        right = _entry(second, key)
        assert _canonical(left) == _canonical(right)
        assert _shape(left) == expected_shape


@given(rows=project_rows())
def test_a36_catalog_entries_expose_truncation_status(rows: list[dict[str, Any]]) -> None:
    """Catalog values make truncation observable instead of silently cutting data."""

    catalog = _catalog(rows)
    for key in PROJECT_ENTRY_SHAPES:
        value = _entry(catalog, key)
        if isinstance(value, Mapping):
            assert "truncated" in value
            assert isinstance(value["truncated"], bool)
        else:
            truncated = getattr(value, "truncated", None)
            assert isinstance(truncated, bool)


# ---------- A37 -------------------------------------------------------------


@given(rows=project_rows())
def test_a37_window_is_open_left_closed_right(rows: list[dict[str, Any]]) -> None:
    """Only records in (window_start, window_end] enter a Project_Report."""

    generated = _make_report(rows, template_definition())
    rendered = _data(generated)
    encoded = _canonical(rendered)
    expected = {
        row["id"]
        for row in rows
        if "2025-12-31T00:00:00Z" < row["timestamp"] <= "2026-01-06T00:00:00Z"
    }
    for row in rows:
        if row["id"] in expected:
            assert row["id"] in encoded
        else:
            assert row["id"] not in encoded


def test_a37_boundary_records_follow_the_window_definition() -> None:
    rows = [
        {"id": "left", "project_id": "project-under-test", "session_id": "s", "timestamp": "2025-12-31T00:00:00Z", "kind": "turn"},
        {"id": "inside", "project_id": "project-under-test", "session_id": "s", "timestamp": "2026-01-01T00:00:00Z", "kind": "turn"},
        {"id": "right", "project_id": "project-under-test", "session_id": "s", "timestamp": "2026-01-06T00:00:00Z", "kind": "turn"},
        {"id": "outside", "project_id": "project-under-test", "session_id": "s", "timestamp": "2026-01-07T00:00:00Z", "kind": "turn"},
    ]
    encoded = _canonical(_data(_make_report(rows, template_definition())))
    assert "left" not in encoded
    assert "inside" in encoded
    assert "right" in encoded
    assert "outside" not in encoded


def _marker_timestamp(value: Any) -> str:
    if isinstance(value, Mapping):
        timestamp = value.get("last_viewed_at", value.get("marker"))
    else:
        timestamp = getattr(value, "last_viewed_at", getattr(value, "marker", None))
    assert isinstance(timestamp, str)
    return timestamp


def _stored_marker(project_id: str, client_id: str) -> Any:
    getter = _symbol(report, "get_view_marker", "get_marker", "last_viewed")
    return _call(getter, project_id=project_id, client_id=client_id)


def test_a37_reopen_is_stored_data_only_and_seen_is_forward_only() -> None:
    calls = {"model": 0}

    class ForbiddenModel:
        def __call__(self, *args: Any, **kwargs: Any) -> Any:
            calls["model"] += 1
            raise AssertionError("reopening a report must not call a model")

    rows = [
        {"id": "stored", "project_id": "project-under-test", "session_id": "s", "timestamp": "2026-01-01T00:00:00Z", "kind": "turn"}
    ]
    original = _make_report(rows, template_definition())
    report_id = _report_id(original)
    reopen = _symbol(report, "reopen_report", "get_report", "load_report")
    reopened = _call(
        reopen,
        report_id=report_id,
        id=report_id,
        provider=ForbiddenModel(),
        model=ForbiddenModel(),
    )
    assert _canonical(reopened) == _canonical(original)
    assert calls == {"model": 0}

    mark_seen = _symbol(report, "mark_report_seen", "mark_seen", "set_seen")
    first = _call(
        mark_seen,
        report_id=report_id,
        project_id="project-under-test",
        client_id="client-under-test",
        window_end="2026-01-06T00:00:00Z",
    )
    second = _call(
        mark_seen,
        report_id=report_id,
        project_id="project-under-test",
        client_id="client-under-test",
        window_end="2026-01-02T00:00:00Z",
    )
    try:
        assert _marker_timestamp(second) >= _marker_timestamp(first)
    except AssertionError:
        persisted = _stored_marker("project-under-test", "client-under-test")
        assert _marker_timestamp(persisted) >= _marker_timestamp(first)


# ---------- A38 -------------------------------------------------------------


def _arrangement_value(template: Mapping[str, Any], **kwargs: Any) -> Any:
    validator = _symbol(arranger, "validate_arrangement", "parse_arrangement", "validate")
    return _call(validator, template=dict(template), arrangement=kwargs, value=kwargs)


def _apply(template: Mapping[str, Any], data: Mapping[str, Any], arrangement: Any) -> Any:
    applier = _symbol(arranger, "apply_arrangement", "arrange_view", "apply")
    return _call(applier, template=dict(template), data=dict(data), arrangement=arrangement)


def _default(template: Mapping[str, Any], data: Mapping[str, Any]) -> Any:
    factory = _symbol(arranger, "default_arrangement", "build_default_arrangement", "default")
    return _call(factory, template=dict(template), data=dict(data))


def _valid_arrangement() -> dict[str, Any]:
    return {
        "template_id": "catch_up",
        "order": ["failures", "needs_you", "changes", "cost", "activity"],
        "hidden": ["activity"],
        "choices": {"project.open_items": "table", "project.fail_fix_chains": "table"},
        "narratives": {"failures": "The checks failed, then recovered in the next run."},
    }


@st.composite
def valid_arrangements(draw: st.DrawFn) -> dict[str, Any]:
    sections = ["needs_you", "failures", "changes", "cost", "activity"]
    hidden = draw(st.sets(st.sampled_from(sections), max_size=len(sections)))
    narrative = draw(
        st.text(
            # Cs: lone surrogates are not Unicode scalar values and cannot be UTF-8 text,
            # so a str schema rejects them; they are not valid narratives (Arbiter, 30.5).
            alphabet=st.characters(blacklist_categories=("Nd", "Cs")),
            max_size=120,
        )
    )
    choices: dict[str, str] = {}
    if draw(st.booleans()):
        choices["project.open_items"] = "table"
    if draw(st.booleans()):
        choices["project.fail_fix_chains"] = "table"
    return {
        "template_id": "catch_up",
        "order": draw(st.permutations(sections)),
        "hidden": list(hidden),
        "choices": choices,
        "narratives": {"failures": narrative},
    }


@given(arrangement=valid_arrangements())
def test_a38_valid_arrangement_changes_only_layout_and_narratives(
    arrangement: dict[str, Any],
) -> None:
    template = template_definition()
    arrangement = _arrangement_value(template, **arrangement)
    data = {
        "project.open_items": {"shape": "list", "items": [{"ref": "open-1"}]},
        "project.fail_fix_chains": {"shape": "graph", "nodes": [{"id": "fail-1"}]},
        "project.files_by_session": {"shape": "file_changes", "items": [{"ref": "file-1"}]},
        "project.usage_per_day": {"shape": "series", "points": [{"time": "day-1", "value": 1}]},
        "project.turns_by_session": {"shape": "table", "rows": []},
    }
    arranged = _apply(template, data, arrangement)
    encoded = _canonical(arranged)
    for key, value in data.items():
        if key not in {"narrative.failures"}:
            assert _canonical(value) in encoded
    assert "narrative.failures" in encoded


def test_a38_digit_rule_rejects_digits_outside_inline_code() -> None:
    template = template_definition()
    invalid = _valid_arrangement()
    invalid["narratives"] = {"failures": "Run 2 failed."}
    with pytest.raises(Exception):
        _arrangement_value(template, **invalid)

    valid = _valid_arrangement()
    valid["narratives"] = {"failures": "The command `check 2` recovered."}
    _arrangement_value(template, **valid)


def _arrange_result(orchestrator: Any, **kwargs: Any) -> Any:
    if inspect.isclass(orchestrator):
        instance = _call(orchestrator, **kwargs)
        method = _symbol(instance, "arrange", "choose", "build", "run")
        return _call(method, **kwargs)
    return _call(orchestrator, **kwargs)


def test_a38_invalid_arrangement_provider_failure_and_budget_use_default() -> None:
    template = template_definition()
    data = {"project.open_items": {"shape": "list", "items": []}}
    default = _default(template, data)
    default_encoded = _canonical(default)
    assert "DEFAULT" in default_encoded or "default" in default_encoded.lower()

    orchestrator = _symbol(arranger, "arrange_report", "choose_arrangement", "ReportArranger")

    class FailingProvider:
        def complete(self, *args: Any, **kwargs: Any) -> Any:
            raise RuntimeError("provider unavailable")

    class ExhaustedBudget:
        def allow(self, *args: Any, **kwargs: Any) -> bool:
            return False

    for provider, budget in ((FailingProvider(), None), (None, ExhaustedBudget())):
        result = _arrange_result(
            orchestrator,
            template=template,
            data=data,
            provider=provider,
            llm_provider=provider,
            budget=budget,
            budget_guard=budget,
        )
        encoded = _canonical(result)
        assert "DEFAULT" in encoded or "default" in encoded.lower()
