"""Catch-up report wiring: records read from L3 rows, and the routes exist in the real app."""
from __future__ import annotations

import sqlite3
from pathlib import Path

from capme.views.project_records import load_project_records, session_of_ref

P = "p1"


def _db() -> sqlite3.Connection:
    db = sqlite3.connect(":memory:")
    db.executescript(
        """
        CREATE TABLE agent_sessions (agent_session_id, project_id, status, last_activity_at, title);
        CREATE TABLE turn_records (agent_session_id, turn_index, created_at);
        CREATE TABLE work_diffs (agent_session_id, turn_index, available, entries_json);
        CREATE TABLE check_runs (check_run_id, agent_session_id, project_id, name, ended_at, result, exit_code);
        CREATE TABLE ungated_actions (ungated_id, agent_session_id, turn_index, source, detail_json, created_at);
        CREATE TABLE permission_requests (request_key, agent_session_id, state, received_at, answered_at, proposal_id);
        CREATE TABLE permission_waits (request_key, wait_ms);
        CREATE TABLE turn_metrics (agent_session_id, turn_index, credits);
        CREATE TABLE budget_warnings (project_id, local_date, metric);
        INSERT INTO agent_sessions VALUES ('s1','p1','FAILED',1700000000000,'Alpha run'),('s2','other','IDLE',1,'');
        INSERT INTO turn_records VALUES ('s1',1,1700000000000),('s2',1,1700000000000);
        INSERT INTO work_diffs VALUES ('s1',1,1,'{"entries":[{"path":"a.txt","change_type":"added"}],"decisions":[]}');
        INSERT INTO check_runs VALUES ('c1','s1','p1','pytest',1700000001000,'EXITED',1),
                                      ('c2','s1','p1','pytest',NULL,NULL,NULL);
        INSERT INTO ungated_actions VALUES ('u1','s1',1,'tool_call','{"title":"rm x"}',1700000002000);
        INSERT INTO permission_requests VALUES ('s1:1:1','s1','ALLOWED',1700000000000,1700000003000,NULL),
                                               ('s1:1:2','s1','AWAITING',1700000004000,NULL,'prop-2');
        INSERT INTO permission_waits VALUES ('s1:1:1',3000);
        INSERT INTO turn_metrics VALUES ('s1',1,0.5);
        """
    )
    return db


def test_records_of_one_project() -> None:
    rows = load_project_records(_db(), P)
    kinds = sorted(r["kind"] for r in rows)
    assert kinds == ["approval", "approval", "check_run", "session", "session_failed", "turn", "ungated", "usage", "work_diff"]
    assert all(r["project_id"] == P for r in rows)
    check = next(r for r in rows if r["kind"] == "check_run")
    assert check["status"] == "fail" and check["id"] == "s1:c1"
    diff = next(r for r in rows if r["kind"] == "work_diff")
    assert diff["change"] == "ADDED" and session_of_ref(diff["id"]) == "s1"
    outcomes = sorted(r["outcome"] for r in rows if r["kind"] == "approval")
    assert outcomes == ["APPROVED", "pending"]
    by_outcome = {r["outcome"]: r["auto"] for r in rows if r["kind"] == "approval"}
    assert by_outcome == {"APPROVED": True, "pending": False}  # no proposal: CAPME answered by itself
    ungated = next(r for r in rows if r["kind"] == "ungated")
    assert ungated["id"] == "s1:1:u1" and session_of_ref(ungated["id"]) == "s1"
    session = next(r for r in rows if r["kind"] == "session")
    assert session["session_title"] == "Alpha run" and session["last_turn"] == 1


def test_routes_are_mounted_in_the_app() -> None:
    from capme.app import build_app
    from capme.config import Settings
    from pydantic import SecretStr

    parts = build_app(Settings(bearer_token=SecretStr("t" * 40)), l3_path=Path("/tmp/none.db"), tick_interval_s=None)
    paths = set(parts.fastapi.openapi()["paths"])
    assert {"/api/projects/{project_id}/unseen", "/api/projects/{project_id}/reports",
            "/api/reports/{report_id}", "/api/reports/{report_id}/seen"} <= paths
