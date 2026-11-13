"""Locked Hypothesis properties for the A26 view validator and session catalog.

This harness deliberately exercises only the public Python modules named by task
25.6.  The generated values are JSON-compatible records so that the catalog is
checked as a deterministic boundary over stored data, rather than through any
backend model or persistence implementation.
"""

from __future__ import annotations

import copy
import dataclasses
import enum
import json
from collections.abc import Mapping
from typing import Any

from hypothesis import given, settings, strategies as st

from capme.views import catalog, validate


_REQUIRED_KINDS = (
    "stack",
    "grid",
    "section",
    "metric",
    "metric_tiles",
    "table",
    "file_list",
    "timeline",
    "bar_chart",
    "line_chart",
    "sparkline",
    "graph",
    "text",
)

_CONTAINER_KINDS = {"stack", "grid", "section"}
_DATA_KINDS = set(_REQUIRED_KINDS) - _CONTAINER_KINDS
_KIND_SHAPES = {
    "metric": "scalar",
    "metric_tiles": "metrics",
    "table": "table",
    "file_list": "file_changes",
    "timeline": "timeline",
    "bar_chart": "series",
    "line_chart": "series",
    "sparkline": "series",
    "graph": "graph",
    "text": "text",
}
_ENTRY_SHAPES = {
    "session.facts_tiles": "metrics",
    "session.files_changed": "file_changes",
    "session.checks": "table",
    "session.usage_per_turn": "series",
    "session.timeline": "timeline",
    "session.ungated": "list",
}


def _plain(value: Any) -> Any:
    """Convert Pydantic/dataclass/enum values to comparable JSON data."""
    if isinstance(value, enum.Enum):
        return _plain(value.value)
    if hasattr(value, "model_dump"):
        return _plain(value.model_dump(mode="json"))
    if dataclasses.is_dataclass(value):
        return _plain(dataclasses.asdict(value))
    if isinstance(value, Mapping):
        return {str(_plain(key)): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    if hasattr(value, "isoformat") and not isinstance(value, (str, bytes)):
        try:
            return value.isoformat()
        except (AttributeError, TypeError, ValueError):
            pass
    return value


def _field(value: Any, name: str, default: Any = None) -> Any:
    value = _plain(value)
    if isinstance(value, Mapping):
        return value.get(name, default)
    return getattr(value, name, default)


def _json_key(value: Any) -> str:
    return json.dumps(_plain(value), sort_keys=True, separators=(",", ":"))


def _validate(document: Any, scope: Mapping[str, Any]) -> Any:
    """Call the task contract without catching implementation validation errors."""
    function = getattr(validate, "validate_view_spec", None)
    assert callable(function), "capme.views.validate.validate_view_spec is required"
    # Keep the call positional: the scope is the Data_Catalog for the requested
    # session and this is the stable contract described by design A26.
    return function(document, scope)


def _accepted(result: Any) -> bool:
    if isinstance(result, bool):
        return result
    if isinstance(result, tuple):
        assert result, "validator returned an empty result tuple"
        return bool(result[0])
    value = _field(result, "accepted", None)
    if value is not None:
        return bool(value)
    if isinstance(result, Mapping) and "ok" in result:
        return bool(result["ok"])
    raise AssertionError(
        "validate_view_spec must return a boolean, an (accepted, reason) result, "
        "or an object with an accepted field"
    )


def _walk(node: Mapping[str, Any], depth: int = 1):
    yield node, depth
    for child in node.get("children", []) or []:
        yield from _walk(child, depth + 1)


def _assert_closed(document: Mapping[str, Any], scope: Mapping[str, Any]) -> None:
    root = document["root"]
    nodes = list(_walk(root))
    assert len(nodes) <= 200
    assert max(depth for _, depth in nodes) <= 8

    keys = [node["key"] for node, _ in nodes]
    assert len(keys) == len(set(keys))
    for node, _ in nodes:
        kind = node["kind"]
        assert kind in _REQUIRED_KINDS
        assert kind != "fallback"
        alternatives = node.get("alternatives", []) or []
        assert all(
            alternative in _REQUIRED_KINDS and alternative != "fallback"
            for alternative in alternatives
        )

        if kind in _CONTAINER_KINDS:
            assert node.get("bind") is None
        else:
            assert node.get("bind") in scope
            assert not node.get("children", [])
            assert scope[node["bind"]]["shape"] == _KIND_SHAPES[kind]

        props = node.get("props", {}) or {}
        allowed = {
            "stack": {"gap"},
            "section": {"gap"},
            "grid": {"columns"},
            "metric": set(),
            "metric_tiles": {"max_tiles"},
            "table": {"max_rows", "sort_key"},
            "file_list": {"group_by_dir"},
            "timeline": {"max_items"},
            "bar_chart": {"horizontal"},
            "line_chart": set(),
            "sparkline": set(),
            "graph": {"direction"},
            "text": set(),
        }[kind]
        assert set(props).issubset(allowed)
        if "columns" in props:
            assert isinstance(props["columns"], int) and 1 <= props["columns"] <= 4
        for bounded in ("max_tiles", "max_rows", "max_items"):
            if bounded in props:
                limit = 12 if bounded == "max_tiles" else 200
                assert isinstance(props[bounded], int) and props[bounded] <= limit
        if "direction" in props:
            assert props["direction"] in {"LR", "TB"}


def _value_for_shape(shape: str, *, series_kind: str = "category") -> dict[str, Any]:
    if shape == "scalar":
        return {"value": 1}
    if shape == "metrics":
        return {"tiles": []}
    if shape == "series":
        return {"x_kind": series_kind, "points": []}
    if shape == "table":
        return {"columns": [], "rows": []}
    if shape == "file_changes":
        return {"files": []}
    if shape == "timeline":
        return {"items": []}
    if shape == "graph":
        return {"nodes": [], "edges": []}
    if shape == "text":
        return {"markdown": "", "author": "CAPME"}
    if shape == "list":
        return {"items": []}
    raise AssertionError(f"unhandled View_Data shape: {shape}")


def _scope_for(shape: str, *, series_kind: str = "category") -> dict[str, Any]:
    return {
        "session.value": {
            "shape": shape,
            "value": _value_for_shape(shape, series_kind=series_kind),
        }
    }


@st.composite
def _valid_leaf(draw: st.DrawFn) -> tuple[dict[str, Any], dict[str, Any]]:
    kind = draw(st.sampled_from(tuple(_DATA_KINDS)))
    shape = _KIND_SHAPES[kind]
    series_kind = "category"
    if kind in {"line_chart", "sparkline"}:
        series_kind = "time"
    props: dict[str, Any] = {}
    if kind == "metric_tiles":
        props = {"max_tiles": draw(st.integers(min_value=1, max_value=12))}
    elif kind == "table":
        props = {
            "max_rows": draw(st.integers(min_value=1, max_value=200)),
            "sort_key": "label",
        }
    elif kind == "file_list":
        props = {"group_by_dir": draw(st.booleans())}
    elif kind == "timeline":
        props = {"max_items": draw(st.integers(min_value=1, max_value=200))}
    elif kind == "bar_chart":
        props = {"horizontal": draw(st.booleans())}
    elif kind == "graph":
        props = {"direction": draw(st.sampled_from(("LR", "TB")))}

    node = {
        "kind": kind,
        "key": "value",
        "bind": "session.value",
        "density": draw(st.sampled_from(("compact", "full"))),
        "props": props,
        "alternatives": [],
        "children": [],
    }
    return (
        {
            "schema_version": "1",
            "template_id": "session_summary",
            "root": node,
        },
        _scope_for(shape, series_kind=series_kind),
    )


@st.composite
def _raw_node(draw: st.DrawFn) -> dict[str, Any]:
    base = {
        "kind": draw(
            st.one_of(
                st.sampled_from(_REQUIRED_KINDS),
                st.sampled_from(("fallback", "unknown", "", "BAD_KIND")),
                st.text(max_size=12),
            )
        ),
        "key": draw(st.one_of(st.text(max_size=12), st.integers(-2, 5))),
    }
    if draw(st.booleans()):
        base["title"] = draw(st.one_of(st.none(), st.text(max_size=90)))
    if draw(st.booleans()):
        base["bind"] = draw(st.one_of(st.none(), st.text(max_size=20)))
    if draw(st.booleans()):
        base["density"] = draw(st.one_of(st.sampled_from(("compact", "full")), st.integers()))
    if draw(st.booleans()):
        base["props"] = draw(
            st.dictionaries(
                st.text(max_size=8),
                st.one_of(st.booleans(), st.integers(-10, 250), st.text(max_size=8)),
                max_size=4,
            )
        )
    if draw(st.booleans()):
        base["alternatives"] = draw(st.lists(st.text(max_size=10), max_size=3))
    return base


@st.composite
def _arbitrary_document(draw: st.DrawFn) -> tuple[dict[str, Any], dict[str, Any]]:
    node = draw(
        st.recursive(
            _raw_node(),
            lambda children: _raw_node().flatmap(
                lambda value: st.lists(children, max_size=3).map(
                    lambda child_nodes: {**value, "children": child_nodes}
                )
            ),
            max_leaves=12,
        )
    )
    document: dict[str, Any] = {
        "schema_version": draw(st.one_of(st.just("1"), st.integers(), st.text(max_size=5))),
        "template_id": draw(st.one_of(st.text(max_size=16), st.integers(-2, 5))),
        "root": node,
    }
    if draw(st.booleans()):
        document["extra"] = draw(st.integers())
    scope: dict[str, Any] = {}
    for name, shape in draw(
        st.lists(
            st.tuples(
                st.sampled_from(tuple(_ENTRY_SHAPES)),
                st.sampled_from(tuple(_ENTRY_SHAPES.values()) + ("scalar", "series")),
            ),
            max_size=6,
            unique_by=lambda pair: pair[0],
        )
    ):
        scope[name] = {
            "shape": shape,
            "value": _value_for_shape(shape, series_kind="time" if shape == "series" else "category"),
        }
    return document, scope


@given(_valid_leaf())
@settings(max_examples=80)
def test_valid_view_specs_are_accepted_and_closed(example: tuple[dict[str, Any], dict[str, Any]]) -> None:
    document, scope = example
    result = _validate(document, scope)
    assert _accepted(result), f"valid View_Spec was rejected: {_plain(result)!r}"
    _assert_closed(document, scope)


@given(_arbitrary_document())
@settings(max_examples=120)
def test_view_spec_validation_is_total_and_closed(
    example: tuple[dict[str, Any], dict[str, Any]]
) -> None:
    document, scope = example
    try:
        result = _validate(document, scope)
    except Exception as exc:  # the total-function guarantee includes parse failures
        raise AssertionError("validate_view_spec raised instead of returning a reason") from exc

    accepted = _accepted(result)
    if accepted:
        _assert_closed(document, scope)
    else:
        # A rejected result must carry a useful reason when the API exposes one.
        reason = _field(result, "reason", None)
        if isinstance(result, tuple) and len(result) > 1:
            reason = result[1]
        if reason is not None:
            assert str(reason).strip()


@st.composite
def _stored_state_with_permutation(
    draw: st.DrawFn,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, list[dict[str, Any]]]]:
    def ordered(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [dict(row, seq=index) for index, row in enumerate(rows)]

    facts = ordered(
        draw(
            st.lists(
                st.fixed_dictionaries(
                    {
                        "turn_id": st.text(min_size=1, max_size=8),
                        "files_changed": st.integers(0, 8),
                        "commands": st.integers(0, 8),
                        "approvals": st.integers(0, 8),
                        "declines": st.integers(0, 8),
                        "ungated_actions": st.integers(0, 8),
                        "credits": st.integers(0, 1000),
                        "timestamp": st.text(min_size=1, max_size=20),
                    }
                ),
                max_size=8,
            )
        )
    )
    diffs = ordered(
        draw(
            st.lists(
                st.fixed_dictionaries(
                    {
                        "path": st.text(min_size=1, max_size=12),
                        "change": st.sampled_from(("ADDED", "MODIFIED", "DELETED", "RENAMED")),
                        "timestamp": st.text(min_size=1, max_size=20),
                    }
                ),
                max_size=8,
            )
        )
    )
    checks = ordered(
        draw(
            st.lists(
                st.fixed_dictionaries(
                    {
                        "command": st.text(min_size=1, max_size=12),
                        "status": st.sampled_from(("ok", "warn", "fail", "stale")),
                        "timestamp": st.text(min_size=1, max_size=20),
                    }
                ),
                max_size=8,
            )
        )
    )
    usage = ordered(
        draw(
            st.lists(
                st.fixed_dictionaries(
                    {
                        "turn_id": st.text(min_size=1, max_size=8),
                        "credits": st.integers(0, 1000),
                        "tokens": st.integers(0, 100000),
                        "timestamp": st.text(min_size=1, max_size=20),
                    }
                ),
                max_size=8,
            )
        )
    )
    timeline = ordered(
        draw(
            st.lists(
                st.fixed_dictionaries(
                    {
                        "kind": st.text(min_size=1, max_size=10),
                        "text": st.text(max_size=20),
                        "timestamp": st.text(min_size=1, max_size=20),
                    }
                ),
                max_size=8,
            )
        )
    )
    ungated = ordered(
        draw(
            st.lists(
                st.fixed_dictionaries(
                    {
                        "action": st.text(min_size=1, max_size=12),
                        "status": st.sampled_from(("open", "resolved", "stale")),
                        "timestamp": st.text(min_size=1, max_size=20),
                    }
                ),
                max_size=8,
            )
        )
    )
    state = {
        "turn_facts": facts,
        "work_diffs": diffs,
        "check_runs": checks,
        "usage": usage,
        "timeline": timeline,
        "ungated_actions": ungated,
    }
    permuted = copy.deepcopy(state)
    for name, rows in permuted.items():
        order = draw(st.permutations(tuple(range(len(rows)))))
        permuted[name] = [rows[index] for index in order]
    return state, permuted


def _catalog(state: Mapping[str, Any]) -> Any:
    candidates = (
        "build_session_catalog",
        "session_catalog",
        "build_catalog",
        "compute_session_catalog",
    )
    for name in candidates:
        function = getattr(catalog, name, None)
        if callable(function):
            return function(state)

    data_catalog = getattr(catalog, "DataCatalog", None)
    if data_catalog is not None:
        instance = data_catalog(state)
        for name in ("entries", "as_dict", "build"):
            value = getattr(instance, name, None)
            if callable(value):
                return value()
            if value is not None:
                return value
    raise AssertionError(
        "catalog.py must expose a session catalog builder or DataCatalog.entries()"
    )


def _catalog_entries(value: Any) -> Mapping[str, Any]:
    plain = _plain(value)
    if isinstance(plain, Mapping):
        if "entries" in plain and isinstance(plain["entries"], Mapping):
            return plain["entries"]
        if "data" in plain and isinstance(plain["data"], Mapping):
            return plain["data"]
        return plain
    raise AssertionError("session Data_Catalog must expose mapping-like entries")


def _assert_catalog_shapes(value: Any) -> None:
    entries = _catalog_entries(value)
    assert set(_ENTRY_SHAPES).issubset(entries)
    for name, expected_shape in _ENTRY_SHAPES.items():
        entry = entries[name]
        assert _field(entry, "shape") == expected_shape
        assert _field(entry, "value") is not None


@given(_stored_state_with_permutation())
@settings(max_examples=50)
def test_session_catalog_is_deterministic_and_order_independent(
    examples: tuple[dict[str, Any], dict[str, Any]]
) -> None:
    original, permuted = examples
    first = _catalog(original)
    second = _catalog(permuted)
    _assert_catalog_shapes(first)
    _assert_catalog_shapes(second)
    assert _json_key(first) == _json_key(second)
    assert _json_key(first) == _json_key(_catalog(copy.deepcopy(original)))


@given(
    st.integers(min_value=201, max_value=220),
    st.integers(min_value=501, max_value=520),
)
@settings(max_examples=8)
def test_catalog_marks_cut_entries_as_truncated(rows: int, points: int) -> None:
    timestamp = "2026-01-01T00:00:00Z"
    state = {
        "turn_facts": [
            {
                "turn_id": "turn-0",
                "files_changed": 0,
                "commands": 0,
                "approvals": 0,
                "declines": 0,
                "ungated_actions": 0,
                "credits": 0,
                "timestamp": timestamp,
                "seq": 0,
            }
        ],
        "work_diffs": [],
        "check_runs": [
            {"command": f"check-{i}", "status": "ok", "timestamp": timestamp, "seq": i}
            for i in range(rows)
        ],
        "usage": [
            {
                "turn_id": f"turn-{i}",
                "credits": i,
                "tokens": i,
                "timestamp": timestamp,
                "seq": i,
            }
            for i in range(points)
        ],
        "timeline": [],
        "ungated_actions": [
            {"action": f"action-{i}", "status": "open", "timestamp": timestamp, "seq": i}
            for i in range(rows)
        ],
    }
    entries = _catalog_entries(_catalog(state))

    checks = _plain(entries["session.checks"])
    usage = _plain(entries["session.usage_per_turn"])
    ungated = _plain(entries["session.ungated"])
    assert len(checks["value"]["rows"]) <= 200
    assert len(usage["value"]["points"]) <= 500
    assert len(ungated["value"]["items"]) <= 200
    assert checks["truncated"] is True
    assert usage["truncated"] is True
    assert ungated["truncated"] is True


# Keep an explicit registry/validator closure check separate from generated
# documents so a missing required kind cannot hide behind a generator that never
# selects it.
def test_required_component_kinds_are_not_accepted_as_fallbacks() -> None:
    for kind in _REQUIRED_KINDS:
        shape = _KIND_SHAPES.get(kind)
        if shape is None:
            document = {
                "schema_version": "1",
                "template_id": "test",
                "root": {"kind": kind, "key": kind, "children": []},
            }
            result = _validate(document, {})
        else:
            document = {
                "schema_version": "1",
                "template_id": "test",
                "root": {
                    "kind": kind,
                    "key": kind,
                    "bind": "session.value",
                    "children": [],
                },
            }
            result = _validate(document, _scope_for(shape))
        assert _accepted(result), f"registry kind {kind!r} was not declared usable"

    rejected = _validate(
        {
            "schema_version": "1",
            "template_id": "test",
            "root": {"kind": "fallback", "key": "fallback", "children": []},
        },
        {},
    )
    assert not _accepted(rejected)

