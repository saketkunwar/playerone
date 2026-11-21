"""Catch-up report against the REAL L3 schema (real migrations, real routes).

The older wiring test builds untyped tables by hand and the Playwright test seeds a populated
window, so neither covers an empty window or an unexpected failure. These tests do.
"""
from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from capme.memory.l3 import L3Store
from capme.views.project_records import LazyReportStore, build_report_source
from capme.views.report import build_reports_router

PROJECT = "11111111-1111-4111-8111-111111111111"
SID = "22222222-2222-4222-8222-222222222222"
CLIENT = "desk-1"


def _migrate(path: Path) -> None:
    async def go() -> None:
        store = await L3Store.open(path)
        await store.close()

    asyncio.run(go())


def _add_project(path: Path, created_ms: int) -> None:
    con = sqlite3.connect(path)
    try:
        con.execute(
            "INSERT INTO projects (project_id, name, root, config_json, archived, created_at, updated_at)"
            " VALUES (?,?,?,?,0,?,?)",
            (PROJECT, "demo", "/tmp/demo", "{}", created_ms, created_ms),
        )
        con.commit()
    finally:
        con.close()


def _seed_activity(path: Path, base_ms: int) -> None:
    con = sqlite3.connect(path)
    try:
        con.execute(
            "INSERT INTO agent_sessions (agent_session_id, project_id, backend, mode, title, status,"
            " created_at, last_activity_at) VALUES (?,?,?,?,?,?,?,?)",
            (SID, PROJECT, "KIRO_ACP", None, "Seeded", "IDLE", base_ms, base_ms + 100),
        )
        for idx, off in ((1, 20), (2, 60)):
            con.execute(
                "INSERT INTO turn_records (agent_session_id, turn_index, record_sha256, prev_record_sha256,"
                " byte_length, source_id, created_at) VALUES (?,?,?,?,?,?,?)",
                (SID, idx, f"h{idx}", "" if idx == 1 else "h1", 1, f"turn/{SID}/{idx}", base_ms + off),
            )
            con.execute(
                "INSERT INTO turn_metrics (agent_session_id, turn_index, backend, credits) VALUES (?,?,?,?)",
                (SID, idx, "KIRO_ACP", 0.5),
            )
        con.execute(
            "INSERT INTO work_diffs (agent_session_id, turn_index, available, entries_json) VALUES (?,?,?,?)",
            (SID, 2, 1, json.dumps({"entries": [{"path": "src/app.py", "change_type": "MODIFIED"}], "decisions": []})),
        )
        con.execute(
            "INSERT INTO check_runs (check_run_id, agent_session_id, project_id, name, argv_json, started_at,"
            " ended_at, result, exit_code) VALUES (?,?,?,?,?,?,?,?,?)",
            ("c1", SID, PROJECT, "pytest", "[]", base_ms + 9, base_ms + 10, "EXITED", 1),
        )
        con.commit()
    finally:
        con.close()


def _client(path: Path) -> TestClient:
    app = FastAPI()
    app.include_router(
        build_reports_router(
            build_report_source(path, lambda: True),
            store=LazyReportStore(path),
            provider=None,
        )
    )
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture()
def db(tmp_path: Path) -> Iterator[Path]:
    path = tmp_path / "capme_l3.db"
    _migrate(path)
    yield path


def _generate(client: TestClient, template: str = "catch_up") -> Any:
    return client.post(
        f"/api/projects/{PROJECT}/reports",
        json={"client_id": CLIENT, "window": "since_marker", "template_id": template},
    )


@pytest.mark.parametrize("template", ["catch_up", "failures_and_fixes", "what_changed", "cost"])
def test_empty_window_generates_a_report(db: Path, template: str) -> None:
    _add_project(db, int(time.time() * 1000) - 60_000)
    res = _generate(_client(db), template)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["layout"] == "DEFAULT"
    assert body["spec"]["root"]["kind"] == "stack"


def test_populated_window_generates_every_template(db: Path) -> None:
    base = int(time.time() * 1000) - 60_000
    _add_project(db, base - 1000)
    _seed_activity(db, base)
    client = _client(db)
    for template in ("catch_up", "failures_and_fixes", "what_changed", "cost"):
        res = _generate(client, template)
        assert res.status_code == 200, (template, res.text)
    listing = client.get(f"/api/projects/{PROJECT}/reports")
    assert listing.status_code == 200 and len(listing.json()) == 4


def test_fractional_credits_are_kept(db: Path) -> None:
    base = int(time.time() * 1000) - 60_000
    _add_project(db, base - 1000)
    _seed_activity(db, base)
    body = _generate(_client(db), "cost").json()
    series = body["data"]["project.usage_per_day"]["value"]["points"]
    assert sum(p["y"] for p in series) == pytest.approx(1.0)


def test_unknown_project_is_404(db: Path) -> None:
    res = _client(db).post(
        "/api/projects/nope/reports", json={"client_id": CLIENT, "window": "since_marker"}
    )
    assert res.status_code == 404


def test_report_survives_a_concurrent_writer(db: Path) -> None:
    base = int(time.time() * 1000) - 60_000
    _add_project(db, base - 1000)
    _seed_activity(db, base)
    stop = threading.Event()

    def writer() -> None:
        con = sqlite3.connect(db, timeout=5)
        n = 0
        while not stop.is_set():
            con.execute(
                "INSERT INTO agent_events (agent_session_id, seq, turn_index, kind, received_at, payload_json)"
                " VALUES (?,?,?,?,?,?)",
                (SID, n, 1, "RAW", base, "{}"),
            )
            con.commit()
            n += 1
            time.sleep(0.001)
        con.close()

    thread = threading.Thread(target=writer)
    thread.start()
    try:
        client = _client(db)
        for _ in range(5):
            assert _generate(client).status_code == 200
    finally:
        stop.set()
        thread.join()


def test_unexpected_failure_is_named_not_anonymous(db: Path) -> None:
    _add_project(db, int(time.time() * 1000) - 60_000)

    def boom(project_id: str) -> Any:
        raise RuntimeError("secret detail must not leak")

    app = FastAPI()
    app.include_router(build_reports_router(boom, store=LazyReportStore(db), provider=None))
    client = TestClient(app, raise_server_exceptions=False)
    res = client.post(
        f"/api/projects/{PROJECT}/reports", json={"client_id": CLIENT, "window": "since_marker"}
    )
    assert res.status_code == 500
    detail = res.json()["detail"]
    assert detail == "REPORT_FAILED: RuntimeError"
    assert "secret" not in res.text


def test_a_busy_database_is_reported_as_busy(db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import capme.views.report as report

    monkeypatch.setattr(report, "BUSY_TIMEOUT_S", 0.2)
    _add_project(db, int(time.time() * 1000) - 60_000)
    client = _client(db)
    assert _generate(client).status_code == 200  # opens the store
    holder = sqlite3.connect(db, timeout=5, isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")  # another writer holds the lock
    try:
        res = _generate(client)
    finally:
        holder.execute("ROLLBACK")
        holder.close()
    assert res.status_code == 503
    assert res.json()["detail"].startswith("REPORT_BUSY")
