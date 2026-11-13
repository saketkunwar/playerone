"""Conventional tests for the View_Spec validator, Component_Registry and Data_Catalog (task 25.6)."""

from __future__ import annotations

import copy
import random

from capme.views.catalog import build_session_catalog
from capme.views.registry import REGISTRY, registry_document
from capme.views.spec import MAX_ROWS, canonical_data_sha256
from capme.views.validate import (
    DEFAULT_TEMPLATE_ID,
    load_template,
    spec_or_default,
    validate_view_spec,
)

SCOPE = build_session_catalog({})


def node(kind, key, **kw):
    d = {"kind": kind, "key": key}
    d.update(kw)
    return d


def spec(root):
    return {"schema_version": "1", "template_id": "t1", "root": root}


def ok(root, scope=SCOPE):
    return validate_view_spec(spec(root), scope)


# ---- validator ----

def test_shipped_template_accepted():
    tpl = load_template(DEFAULT_TEMPLATE_ID)
    assert tpl is not None
    res = validate_view_spec(tpl, SCOPE)
    assert res.accepted, res.reason


def test_simple_valid_spec():
    r = ok(node("stack", "root", children=[node("metric_tiles", "m", bind="session.facts_tiles")]))
    assert r.accepted


def test_non_dict_documents_rejected_without_raising():
    for doc in (None, 1, "x", [], [1], {}, {"root": 1}, float("nan")):
        r = validate_view_spec(doc, SCOPE)
        assert not r.accepted and r.reason


def test_extra_field_rejected():
    d = spec(node("stack", "r"))
    d["extra"] = 1
    assert not validate_view_spec(d, SCOPE).accepted


def test_bad_schema_version():
    d = spec(node("stack", "r"))
    d["schema_version"] = "2"
    assert not validate_view_spec(d, SCOPE).accepted


def test_unknown_kind():
    assert not ok(node("nope", "r")).accepted


def test_fallback_kind_not_allowed():
    assert not ok(node("stack", "r", children=[node("fallback", "f", bind="session.timeline")])).accepted


def test_container_with_bind_rejected():
    assert not ok(node("stack", "r", bind="session.timeline")).accepted


def test_data_kind_without_bind_rejected():
    assert not ok(node("stack", "r", children=[node("table", "t")])).accepted


def test_data_kind_with_children_rejected():
    n = node("table", "t", bind="session.checks", children=[node("stack", "c")])
    assert not ok(node("stack", "r", children=[n])).accepted


def test_unknown_bind_rejected():
    assert not ok(node("stack", "r", children=[node("table", "t", bind="session.nothing")])).accepted


def test_shape_mismatch_rejected():
    assert not ok(node("stack", "r", children=[node("table", "t", bind="session.timeline")])).accepted


def test_bind_pattern_rejected():
    assert not ok(node("stack", "r", children=[node("table", "t", bind="Session")])).accepted


def test_duplicate_keys_rejected():
    kids = [node("table", "same", bind="session.checks"), node("timeline", "same", bind="session.timeline")]
    assert not ok(node("stack", "r", children=kids)).accepted


def test_prop_not_allowed():
    n = node("table", "t", bind="session.checks", props={"horizontal": True})
    assert not ok(node("stack", "r", children=[n])).accepted


def test_prop_out_of_range():
    n = node("table", "t", bind="session.checks", props={"max_rows": 201})
    assert not ok(node("stack", "r", children=[n])).accepted
    n = node("table", "t", bind="session.checks", props={"max_rows": 0})
    assert not ok(node("stack", "r", children=[n])).accepted


def test_prop_in_range_and_choices():
    n = node("table", "t", bind="session.checks", props={"max_rows": 200, "sort_key": "status"})
    assert ok(node("stack", "r", children=[n])).accepted
    assert ok(node("grid", "g", props={"columns": 4})).accepted
    assert not ok(node("grid", "g", props={"columns": 5})).accepted


def test_bool_not_accepted_as_int():
    assert not ok(node("grid", "g", props={"columns": True})).accepted


def test_alternatives_must_accept_same_shape():
    good = node("table", "t", bind="session.usage_per_turn", kind_alt=None) if False else None
    n = node("bar_chart", "b", bind="session.usage_per_turn", alternatives=["line_chart", "sparkline"])
    assert ok(node("stack", "r", children=[n])).accepted
    n = node("bar_chart", "b", bind="session.usage_per_turn", alternatives=["table"])
    assert not ok(node("stack", "r", children=[n])).accepted
    n = node("bar_chart", "b", bind="session.usage_per_turn", alternatives=["fallback"])
    assert not ok(node("stack", "r", children=[n])).accepted
    n = node("bar_chart", "b", bind="session.usage_per_turn", alternatives=["stack"])
    assert not ok(node("stack", "r", children=[n])).accepted


def _chain(depth):
    n = node("stack", f"k{depth}")
    for i in range(depth - 1, 0, -1):
        n = node("stack", f"k{i}", children=[n])
    return n


def test_depth_limit():
    assert ok(_chain(8)).accepted
    assert not ok(_chain(9)).accepted


def test_very_deep_does_not_raise():
    r = ok(_chain(3000))
    assert not r.accepted


def test_node_count_limit():
    def tree(n):
        return node("stack", "r", children=[node("stack", f"c{i}") for i in range(n - 1)])

    assert ok(tree(200)).accepted
    assert not ok(tree(201)).accepted


def test_random_garbage_never_raises():
    rng = random.Random(1)
    base = load_template(DEFAULT_TEMPLATE_ID)

    def mutate(v):
        if isinstance(v, dict) and v:
            k = rng.choice(list(v))
            v = dict(v)
            v[k] = mutate(v[k])
            return v
        if isinstance(v, list) and v:
            i = rng.randrange(len(v))
            v = list(v)
            v[i] = mutate(v[i])
            return v
        return rng.choice([None, 0, -1, "", "x" * 100, [], {}, True, 1.5])

    for _ in range(300):
        doc = copy.deepcopy(base)
        for _ in range(rng.randint(1, 3)):
            doc = mutate(doc)
        r = validate_view_spec(doc, SCOPE)
        assert isinstance(r.accepted, bool)
        if not r.accepted:
            assert r.reason


def test_scope_accepts_object_entries_and_junk():
    class E:
        shape = "table"

    root = node("stack", "r", children=[node("table", "t", bind="session.checks")])
    assert ok(root, {"session.checks": E()}).accepted
    assert not ok(root, {"session.checks": object()}).accepted
    assert not ok(root, {}).accepted


def test_spec_or_default_falls_back():
    s, reason = spec_or_default({"bad": 1}, SCOPE)
    assert reason
    assert s.template_id == DEFAULT_TEMPLATE_ID
    s2, reason2 = spec_or_default(load_template(DEFAULT_TEMPLATE_ID), SCOPE)
    assert reason2 is None and s2.template_id == DEFAULT_TEMPLATE_ID


def test_load_template_rejects_traversal_and_unknown():
    assert load_template("../x") is None
    assert load_template("does_not_exist") is None


# ---- registry ----

def test_registry_contents():
    for k in ("stack", "section", "grid", "metric", "metric_tiles", "table", "file_list", "timeline",
              "bar_chart", "line_chart", "sparkline", "graph", "text", "fallback"):
        assert k in REGISTRY
    assert REGISTRY["fallback"].internal
    assert REGISTRY["stack"].container and not REGISTRY["table"].container
    assert REGISTRY["metric"].accepts == ("scalar",)
    assert REGISTRY["graph"].props["direction"].choices == ("LR", "TB")
    assert REGISTRY["metric_tiles"].props["max_tiles"].max == 12


def test_registry_document_shape():
    doc = registry_document()
    assert doc["version"] == "1"
    assert set(doc["kinds"]) == set(REGISTRY)
    assert doc["kinds"]["fallback"]["internal"] is True


# ---- catalog ----

STATE = {
    "turn_facts": [
        {"timestamp": "2026-01-01T00:00:01Z", "seq": 1, "files_changed": 2, "commands": 3,
         "approvals": 1, "declines": 0, "ungated_actions": 1, "credits": 5},
        {"timestamp": "2026-01-01T00:00:02Z", "seq": 2, "files_changed": 1, "commands": 1,
         "approvals": 0, "declines": 1, "ungated_actions": 0, "credits": 2},
    ],
    "work_diffs": [
        {"timestamp": "2026-01-01T00:00:01Z", "path": "a.py", "change": "ADDED"},
        {"timestamp": "2026-01-01T00:00:03Z", "path": "a.py", "change": "MODIFIED"},
        {"timestamp": "2026-01-01T00:00:02Z", "path": "b.py", "change": "DELETED"},
    ],
    "check_runs": [
        {"timestamp": "2026-01-01T00:00:01Z", "command": "pytest", "status": "fail"},
        {"timestamp": "2026-01-01T00:00:02Z", "command": "pytest", "status": "ok"},
    ],
    "usage": [
        {"timestamp": "2026-01-01T00:00:01Z", "turn_id": "t1", "credits": 3},
        {"timestamp": "2026-01-01T00:00:02Z", "turn_id": "t2", "credits": 4},
        {"timestamp": "2026-01-01T00:00:03Z", "turn_id": "t1", "credits": 1},
    ],
    "timeline": [
        {"timestamp": "2026-01-01T00:00:02Z", "kind": "decision", "text": "b"},
        {"timestamp": "2026-01-01T00:00:01Z", "kind": "prompt", "text": "a"},
    ],
    "ungated_actions": [
        {"timestamp": "2026-01-01T00:00:01Z", "action": "rm x", "status": "open"},
        {"timestamp": "2026-01-01T00:00:02Z", "action": "ls", "status": "resolved"},
    ],
}

EXPECTED_SHAPES = {
    "session.facts_tiles": "metrics",
    "session.files_changed": "file_changes",
    "session.checks": "table",
    "session.usage_per_turn": "series",
    "session.timeline": "timeline",
    "session.ungated": "list",
}


def test_catalog_has_six_entries_with_shapes_even_when_empty():
    for state in ({}, STATE):
        cat = build_session_catalog(state)
        assert {k: v["shape"] for k, v in cat.items()} == EXPECTED_SHAPES


def test_facts_tiles_sums():
    tiles = {t["label"]: t for t in build_session_catalog(STATE)["session.facts_tiles"]["value"]["tiles"]}
    assert tiles["Files changed"]["value"] == 3
    assert tiles["Commands"]["value"] == 4
    assert tiles["Declines"]["value"] == 1
    assert tiles["Credits"]["value"] == 7
    assert tiles["Ungated actions"]["status"] == "warn"


def test_files_latest_change_per_path():
    files = build_session_catalog(STATE)["session.files_changed"]["value"]["files"]
    assert files == [{"path": "a.py", "change": "MODIFIED"}, {"path": "b.py", "change": "DELETED"}]


def test_checks_latest_per_command():
    rows = build_session_catalog(STATE)["session.checks"]["value"]["rows"]
    assert rows == [{"cells": {"command": "pytest", "status": "ok"}}]


def test_usage_per_turn_sums():
    v = build_session_catalog(STATE)["session.usage_per_turn"]["value"]
    assert v["x_kind"] == "category"
    assert {p["x"]: p["y"] for p in v["points"]} == {"t1": 4, "t2": 4}


def test_timeline_ordered_by_time():
    items = build_session_catalog(STATE)["session.timeline"]["value"]["items"]
    assert [i["text"] for i in items] == ["a", "b"]


def test_ungated_status_mapping():
    items = build_session_catalog(STATE)["session.ungated"]["value"]["items"]
    assert items == [{"text": "rm x", "status": "warn"}, {"text": "ls", "status": "ok"}]


def test_deterministic_and_order_independent():
    first = build_session_catalog(STATE)
    assert build_session_catalog(STATE) == first
    rng = random.Random(7)
    for _ in range(10):
        shuffled = {k: rng.sample(v, len(v)) for k, v in STATE.items()}
        assert build_session_catalog(shuffled) == first


def test_does_not_mutate_input():
    before = copy.deepcopy(STATE)
    build_session_catalog(STATE)
    assert STATE == before


def test_truncation_marks_flag():
    n = MAX_ROWS + 5
    state = {
        "timeline": [{"timestamp": f"2026-01-01T00:{i // 60:02d}:{i % 60:02d}Z", "seq": i, "kind": "k", "text": str(i)}
                     for i in range(n)],
        "work_diffs": [{"timestamp": "2026-01-01T00:00:00Z", "path": f"f{i:04d}", "change": "ADDED"}
                       for i in range(n)],
    }
    cat = build_session_catalog(state)
    assert cat["session.timeline"]["truncated"] is True
    assert len(cat["session.timeline"]["value"]["items"]) == MAX_ROWS
    assert cat["session.files_changed"]["truncated"] is True
    assert cat["session.checks"]["truncated"] is False


def test_catalog_values_are_valid_view_data_and_hash_stable():
    from capme.views.spec import ViewData

    cat = build_session_catalog(STATE)
    data = {k: ViewData.model_validate(v) for k, v in cat.items()}
    h = canonical_data_sha256(data)
    assert len(h) == 64
    assert canonical_data_sha256(dict(reversed(list(data.items())))) == h
