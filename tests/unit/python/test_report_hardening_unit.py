"""Report hardening: no agent-stack gate, a bounded model call, titles kept."""
from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import capme.views.arranger as arranger
from capme.views.project_records import LazyReportStore, build_report_source
from capme.views.report import build_reports_router

from test_report_real_schema_unit import CLIENT, PROJECT, _add_project, _migrate  # noqa: F401


class SlowProvider:
    async def complete_text(self, request: Any) -> str:
        await asyncio.sleep(5)
        return "{}"


class BrokenBudget:
    def exhausted(self, project: Any, backend: str) -> bool:
        raise RuntimeError("budget store is down")


def _client(path: Path, **kwargs: Any) -> TestClient:
    app = FastAPI()
    app.include_router(
        build_reports_router(build_report_source(path), store=LazyReportStore(path), **kwargs)
    )
    return TestClient(app, raise_server_exceptions=False)


def _body(template: str = "catch_up") -> dict[str, str]:
    return {"client_id": CLIENT, "window": "since_marker", "template_id": template}


@pytest.fixture()
def db(tmp_path: Path) -> Path:
    path = tmp_path / "capme_l3.db"
    _migrate(path)
    _add_project(path, int(time.time() * 1000) - 60_000)
    return path


def test_reports_need_no_agent_stack(db: Path) -> None:
    client = _client(db)
    assert client.get(f"/api/projects/{PROJECT}/reports").status_code == 200
    assert client.get(f"/api/projects/{PROJECT}/unseen", params={"client_id": CLIENT}).status_code == 200


def test_missing_database_is_an_unknown_project(tmp_path: Path) -> None:
    client = _client(tmp_path / "absent.db")
    assert client.get(f"/api/projects/{PROJECT}/reports").status_code == 404


def test_a_slow_model_falls_back_to_the_default_layout(db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(arranger, "ARRANGE_TIMEOUT_S", 0.05)
    started = time.monotonic()
    res = _client(db, provider=SlowProvider()).post(f"/api/projects/{PROJECT}/reports", json=_body())
    assert res.status_code == 200
    assert res.json()["layout"] == "DEFAULT"
    assert time.monotonic() - started < 3


def test_a_broken_budget_check_does_not_fail_the_report(db: Path) -> None:
    res = _client(db, provider=SlowProvider(), budget=BrokenBudget()).post(
        f"/api/projects/{PROJECT}/reports", json=_body()
    )
    assert res.status_code == 200 and res.json()["layout"] == "DEFAULT"


def _nodes(node: dict[str, Any]) -> list[dict[str, Any]]:
    out = [node]
    for child in node.get("children", []):
        out.extend(_nodes(child))
    return out


def test_node_titles_and_props_are_kept(db: Path) -> None:
    # An empty window hides every section, so use a project record to make the sections visible.
    from test_report_real_schema_unit import _seed_activity

    base = int(time.time() * 1000) - 30_000
    _seed_activity(db, base)
    spec = _client(db).post(f"/api/projects/{PROJECT}/reports", json=_body()).json()["spec"]
    nodes = {n["key"]: n for n in _nodes(spec["root"])}
    assert nodes["turns_by_session"]["title"] == "Turns"
    assert nodes["turns_by_session"]["props"] == {"max_rows": 200}
    assert nodes["summary_tiles"]["props"] == {"max_tiles": 12}


def test_an_entry_this_build_does_not_produce_leaves_out_only_its_block(db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A template on disk can be newer than the running code: the report is still made, without that block."""
    import capme.views.project_catalog as pc
    from test_report_real_schema_unit import _seed_activity

    _seed_activity(db, int(time.time() * 1000) - 30_000)
    monkeypatch.setattr(pc, "ENTRIES", {k: v for k, v in pc.ENTRIES.items() if k != "project.session_cards"})
    res = _client(db).post(f"/api/projects/{PROJECT}/reports", json=_body())
    assert res.status_code == 200, res.text
    keys = {n["key"] for n in _nodes(res.json()["spec"]["root"])}
    assert "session_cards" not in keys and "turns_by_session" in keys and "activity_log" in keys


def test_prune_unknown_binds_drops_empty_sections_and_keeps_the_rest() -> None:
    from capme.views.report import prune_unknown_binds

    template = {"template_id": "t", "root": {"kind": "stack", "key": "root", "children": [
        {"kind": "section", "key": "a", "children": [{"kind": "table", "key": "x", "bind": "gone.entry"}]},
        {"kind": "section", "key": "b", "children": [
            {"kind": "table", "key": "y", "bind": "kept.entry"}, {"kind": "table", "key": "z", "bind": "gone.entry"}]},
    ]}}
    pruned, missing = prune_unknown_binds(template, ["kept.entry"])
    assert [s["key"] for s in pruned["root"]["children"]] == ["b"]
    assert [n["key"] for n in pruned["root"]["children"][0]["children"]] == ["y"]
    assert missing == ["gone.entry", "gone.entry"]
    assert template["root"]["children"][0]["children"]  # the input is not changed
    assert prune_unknown_binds(template, ["kept.entry", "gone.entry"])[1] == []
