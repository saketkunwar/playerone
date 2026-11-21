"""Task 30.5: Project_Report backend and Report_Arranger unit tests."""
from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from capme.views.arranger import (
    ArrangementError,
    arrange_report,
    narrative_has_digit,
    validate_arrangement,
)
from capme.views.project_catalog import build_project_catalog
from capme.views.report import (
    ProjectSource,
    ReportStore,
    build_reports_router,
    generate_project_report,
    mark_report_seen,
    reopen_report,
)
from capme.views.validate import load_template

P = "p1"


def rec(i: str, kind: str, ts: str, **kw: Any) -> dict[str, Any]:
    return {"id": i, "project_id": P, "session_id": "s1", "kind": kind, "timestamp": ts, **kw}


RECORDS = [
    rec("t1", "turn", "2026-01-01T01:00:00Z"),
    rec("c1", "check_run", "2026-01-01T02:00:00Z", command="pytest", status="fail"),
    rec("t2", "turn", "2026-01-01T03:00:00Z"),
    rec("c2", "check_run", "2026-01-01T04:00:00Z", command="pytest", status="pass"),
    rec("c3", "check_run", "2026-01-02T04:00:00Z", command="lint", status="fail"),
    rec("u1", "usage", "2026-01-01T05:00:00Z", credits=3),
    rec("a1", "approval", "2026-01-01T06:00:00Z", outcome="APPROVED", wait_seconds=10),
    rec("a2", "approval", "2026-01-01T07:00:00Z", outcome="APPROVED", wait_seconds=30),
    {**rec("x1", "turn", "2026-01-01T01:00:00Z"), "project_id": "other"},
]
W = {"window_start": "2026-01-01T00:00:00Z", "window_end": "2026-01-03T00:00:00Z"}


def test_fail_fix_chain_and_open_items() -> None:
    cat = build_project_catalog(P, W["window_start"], W["window_end"], RECORDS)
    graph = cat["project.fail_fix_chains"]["value"]
    ids = {n["id"] for n in graph["nodes"]}
    assert {"pytest:c1", "pytest:t2", "pytest:c2", "lint:still_failing"} <= ids
    assert "x1" not in json.dumps(cat)
    items = cat["project.open_items"]["value"]["items"]
    assert [i["text"] for i in items] == ["Check failing: lint"]
    approvals = cat["project.approvals"]["value"]["rows"][0]["cells"]
    assert approvals["median_wait_s"] == 20.0 and approvals["longest_wait_s"] == 30.0


@pytest.mark.parametrize("name", ["catch_up", "failures_and_fixes", "what_changed", "cost"])
def test_shipped_templates_generate_a_valid_default_report(name: str) -> None:
    store = ReportStore()
    rep = generate_project_report(P, "c", template_id=name, records=RECORDS, store=store, **W)
    assert rep["layout"] == "DEFAULT" and rep["label"] == "default layout"
    assert load_template(name) is not None


class _Provider:
    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.prompts: list[str] = []

    async def complete_text(self, req: Any) -> str:
        self.prompts.append(req.messages[0].content)
        return self.reply


def test_arranged_report_and_prompt_has_no_record_text() -> None:
    reply = json.dumps({"template_id": "catch_up", "order": ["failures"], "hidden": ["cost"],
                        "choices": {"usage_per_day": "line_chart"},
                        "narratives": {"failures": "Checks failed then passed."}})
    prov = _Provider(reply)
    store = ReportStore()
    arranged = generate_project_report(P, "c", records=RECORDS, provider=prov, store=store, **W)
    default = generate_project_report(P, "c", records=RECORDS, store=store, **W)
    assert arranged["layout"] == "ARRANGED"
    assert "pytest" not in prov.prompts[0] and "Check failing" not in prov.prompts[0]
    keep = {k: v for k, v in arranged["data"].items() if not k.startswith("narrative.")}
    assert keep == {k: v for k, v in default["data"].items() if k in keep}
    assert "narrative.failures" in arranged["data"]


def test_bad_reply_and_exhausted_budget_use_default() -> None:
    tpl = load_template("catch_up")
    assert tpl is not None
    out = arrange_report(tpl, {}, provider=_Provider("not json"))
    assert out.layout == "DEFAULT"

    class Budget:
        def allow(self) -> bool:
            return False

    prov = _Provider("{}")
    assert arrange_report(tpl, {}, provider=prov, budget=Budget()).layout == "DEFAULT"
    assert prov.prompts == []


def test_digit_rule_and_validation() -> None:
    assert narrative_has_digit("run 2") and not narrative_has_digit("run `2`")
    tpl = load_template("catch_up")
    assert tpl is not None
    base = {"template_id": "catch_up", "order": ["failures", "failures"]}
    for bad in (base, {"template_id": "catch_up", "hidden": ["nope"]},
                {"template_id": "catch_up", "choices": {"usage_per_day": "table"}},
                {"template_id": "cost"}, {"template_id": "catch_up", "narratives": {"cost": "x" * 601}}):
        with pytest.raises(ArrangementError):
            validate_arrangement(tpl, bad)


def test_reopen_and_marker_forward_only() -> None:
    store = ReportStore()
    first = generate_project_report(P, "c", records=RECORDS, store=store, **W)
    assert reopen_report(first["report_id"], store) == first
    assert mark_report_seen(first["report_id"], store)["last_viewed_at"] == "2026-01-03T00:00:00.000Z"
    older = generate_project_report(P, "c", records=RECORDS, store=store,
                                    window_start="2025-12-01T00:00:00Z", window_end="2026-01-02T00:00:00Z")
    assert mark_report_seen(older["report_id"], store)["last_viewed_at"] == "2026-01-03T00:00:00.000Z"


def test_routes() -> None:
    store = ReportStore()
    app = FastAPI()
    app.include_router(build_reports_router(
        lambda pid: ProjectSource(RECORDS, "2025-12-01T00:00:00Z") if pid == P else None, store))
    client = TestClient(app)
    assert client.get("/api/projects/nope/unseen", params={"client_id": "c"}).status_code == 404
    unseen = client.get(f"/api/projects/{P}/unseen", params={"client_id": "c"}).json()
    assert unseen["counts"]["turn"] == 2 and unseen["open_items"] >= 1
    body = {"client_id": "c", "window": "range", "start": W["window_start"], "end": W["window_end"]}
    made = client.post(f"/api/projects/{P}/reports", json=body).json()
    assert client.get(f"/api/reports/{made['report_id']}").json() == made
    assert len(client.get(f"/api/projects/{P}/reports").json()) == 1
    assert client.post(f"/api/reports/{made['report_id']}/seen").status_code == 200
    assert client.post(f"/api/projects/{P}/reports", json={**body, "template_id": "x"}).status_code == 404
    assert client.post(f"/api/projects/{P}/reports", json={"client_id": "c", "window": "range"}).status_code == 422


# ---------- the brief at the top of the report (design A28) ----------------------------------

def _brief_rows() -> list[dict[str, Any]]:
    return [
        {"kind": "turn_detail", "id": "s1:1", "project_id": P, "session_id": "s1", "session_title": "Fix build",
         "timestamp": "2026-01-02T10:00:00.000Z", "prompt": "make the tests pass", "stop_reason": "END_TURN",
         "decisions": [{"outcome": "approved", "action_kind": "COMMAND_EXEC", "summary": "pytest -q"},
                       {"outcome": "declined", "action_kind": "FILE_DELETE", "summary": "rm -rf build"},
                       {"outcome": "approved", "action_kind": "FILE_WRITE", "summary": "a.py"}]},
        {"kind": "turn", "id": "s1:1", "project_id": P, "session_id": "s1", "session_title": "Fix build",
         "timestamp": "2026-01-02T10:00:00.000Z"},
        {"kind": "work_diff", "id": "s1:1:a.py", "project_id": P, "session_id": "s1", "path": "a.py",
         "change": "MODIFIED", "timestamp": "2026-01-02T10:00:00.000Z"},
        {"kind": "check_run", "id": "s1:c1", "project_id": P, "session_id": "s1", "command": "pytest -q",
         "status": "fail", "timestamp": "2026-01-02T10:05:00.000Z"},
        {"kind": "approval", "id": "s1:2:7", "project_id": P, "session_id": "s1", "session_title": "Fix build",
         "outcome": "pending", "auto": False, "what": "shell git push --force",
         "timestamp": "2026-01-02T10:06:00.000Z"},
        {"kind": "approval", "id": "s1:2:8", "project_id": P, "session_id": "s1", "outcome": "APPROVED", "auto": True,
         "what": "", "timestamp": "2026-01-02T10:06:00.000Z"},
    ]


def test_the_brief_leads_with_counts_then_what_blocks_the_user() -> None:
    from capme.views.project_catalog import brief

    entry = brief(_brief_rows())
    assert entry["shape"] == "list"
    items = entry["value"]["items"]
    assert items[0]["text"] == (
        "In this window: 1 turn in 1 session; 1 file changed; 1 check failing; 1 approval waiting for you."
    )
    assert items[0]["status"] == "fail"
    texts = [i["text"] for i in items]
    blocked = next(t for t in texts if t.startswith("BLOCKED"))
    assert 'in "Fix build": shell git push --force' in blocked
    assert texts.index(blocked) < texts.index("Check failing: pytest -q")  # approvals come before failing checks
    assert 'Decision: declined FILE_DELETE rm -rf build' in texts
    assert "Decision: approved COMMAND_EXEC pytest -q" in texts
    assert not any("FILE_WRITE" in t for t in texts)  # routine approved writes are not a critical decision
    assert '"Fix build" last asked "make the tests pass", ended END_TURN' in texts
    assert next(i for i in items if i["text"] == blocked)["ref"] == {"kind": "LEDGER", "id": "s1"}


def test_an_automatic_approval_is_not_a_blocker() -> None:
    from capme.views.project_catalog import brief

    rows = [r for r in _brief_rows() if r.get("id") != "s1:2:7"]
    rows.append({"kind": "approval", "id": "s1:3:1", "project_id": P, "session_id": "s1", "outcome": "pending",
                 "auto": True, "timestamp": "2026-01-02T10:07:00.000Z"})
    assert not any(i["text"].startswith("BLOCKED") for i in brief(rows)["value"]["items"])


def test_an_empty_window_has_no_brief_and_a_long_one_is_cut() -> None:
    from capme.views.project_catalog import brief

    assert brief([])["value"]["items"] == []
    many = [{"kind": "ungated", "id": f"s:{i}:u", "project_id": P, "session_id": "s", "action": f"act {i}",
             "timestamp": "2026-01-02T10:00:00.000Z"} for i in range(40)]
    items = brief(many)["value"]["items"]
    assert len(items) == 14 and items[-1]["text"].startswith("and ") and "more" in items[-1]["text"]


def test_the_brief_section_is_first_in_the_default_layout_and_the_model_cannot_move_it() -> None:
    from capme.views.arranger import Arrangement, apply_arrangement, default_arrangement
    from capme.views.validate import load_template

    template = load_template("catch_up")
    assert template is not None
    cat = build_project_catalog(P, "2026-01-01T00:00:00Z", "2026-01-03T00:00:00Z", _brief_rows())
    data = {k: v for k, v in cat.items()}
    shapes = {k: v["shape"] for k, v in data.items()}
    order = default_arrangement(template, data, shapes).order
    assert order[0] == "brief"
    moved = Arrangement(template_id="catch_up", order=["cost", "failures", "needs_you", "brief", "changes", "activity"])
    keys = [c["key"] for c in apply_arrangement(template, data, moved, shapes)["spec"]["root"]["children"]]
    assert keys[0] == "brief" and keys.count("brief") == 1
