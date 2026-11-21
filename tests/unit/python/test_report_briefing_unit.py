"""The deterministic briefing: what was asked, done and decided, read from stored turn records (Req 28.4)."""
from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from capme.agent.facts import compute_facts
from capme.agent.turn_record import TurnRecord
from capme.memory.l3 import L3Store
from capme.views.project_catalog import activity_log, build_project_catalog, session_cards
from capme.views.project_records import (
    LazyReportStore,
    build_report_source,
    load_project_records,
    load_turn_details,
)
from capme.views.report import build_reports_router

PROJECT = "11111111-1111-4111-8111-111111111111"
SID = "22222222-2222-4222-8222-222222222222"


def _tool_events(call_id: str = "t1", command: str = "pytest -q", code: int | None = 1) -> list[dict[str, Any]]:
    out = {"exit_code": code} if code is not None else {"stdout": "x"}
    return [
        {"kind": "TOOL_CALL", "payload": {"toolCallId": call_id, "kind": "execute", "status": "in_progress",
                                           "rawInput": {"command": command}}},
        {"kind": "TOOL_CALL_UPDATE", "payload": {"toolCallId": call_id, "status": "completed", "rawOutput": out}},
    ]


def _lines(events: list[dict[str, Any]], prompt: str = "fix the build", stop: str = "END_TURN") -> list[str]:
    record = TurnRecord(SID, 1, prompt, "DESKTOP_LANDSCAPE", "2026-01-01T00:00:00.000Z")
    for i, e in enumerate(events, 1):
        record.append_event(i, e["kind"], f"2026-01-01T00:00:{i:02d}.000Z", e["payload"])
    record.close(stop, "2026-01-01T00:01:00.000Z", {"credits": 0.5, "input_tokens": 10, "output_tokens": 20})
    return list(record.lines)


def _chunk(text: str) -> dict[str, Any]:
    return {"kind": "MESSAGE_CHUNK", "payload": {"text": text}}


def _ask() -> dict[str, Any]:
    return {"kind": "PERMISSION_REQUEST", "payload": {
        "request_id": 1, "tool_call": {"toolCallId": "t1", "title": "Run pytest", "kind": "execute"},
        "options": [], "_meta": {"kiro": {"consent": {"capability": "shell", "resource": "pytest -q"}}}}}


def _seed(path: Path, lines: list[str], *, created_ms: int, backend: str = "KIRO_ACP", message_id: str | None = None) -> None:
    async def migrate() -> None:
        await (await L3Store.open(path)).close()

    if not path.exists():
        asyncio.run(migrate())
    con = sqlite3.connect(path)
    try:
        if con.execute("SELECT 1 FROM projects").fetchone() is None:
            con.execute("INSERT INTO projects VALUES (?,?,?,?,0,?,?)", (PROJECT, "demo", "/tmp/demo", "{}", 1, 1))
            con.execute(
                "INSERT INTO agent_sessions (agent_session_id, project_id, backend, mode, title, status, created_at,"
                " last_activity_at) VALUES (?,?,?,?,?,?,?,?)",
                (SID, PROJECT, backend, None, "Build fixing", "IDLE", created_ms - 1000, created_ms),
            )
        con.execute(
            "INSERT INTO turn_records (agent_session_id, turn_index, record_sha256, prev_record_sha256, byte_length,"
            " source_id, created_at, presenter_message_id) VALUES (?,?,?,?,?,?,?,?)",
            (SID, 1, "h", "", 1, f"turn/{SID}/1", created_ms, message_id),
        )
        for n, line in enumerate(lines, 1):
            con.execute(
                "INSERT INTO turn_record_lines (agent_session_id, turn_index, line_no, line, final) VALUES (?,?,?,?,1)",
                (SID, 1, n, line),
            )
        con.commit()
    finally:
        con.close()


def _window(created_ms: int) -> tuple[datetime, datetime]:
    at = datetime.fromtimestamp(created_ms / 1000, UTC)
    return at - timedelta(minutes=1), at + timedelta(minutes=1)


def _details(path: Path, created_ms: int) -> list[dict[str, Any]]:
    start, end = _window(created_ms)
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return load_turn_details(db, PROJECT, start, end)
    finally:
        db.close()


def test_kiro_camel_case_keys_give_command_facts() -> None:
    facts = compute_facts([json.dumps({**e, "seq": i, "received_at": f"2026-01-01T00:00:0{i}.000Z"})
                           for i, e in enumerate(_tool_events(), 1)], None, [], [], [])
    assert [(c.command, c.exit_code) for c in facts.commands] == [("pytest -q", 1)]


def test_snake_case_keys_still_work() -> None:
    line = json.dumps({"kind": "TOOL_CALL", "seq": 1, "received_at": 1, "payload": {
        "tool_call_id": "t", "kind": "execute", "status": "completed",
        "raw_input": {"command": "ls"}, "raw_output": {"exit_code": 0}}})
    assert [(c.command, c.exit_code) for c in compute_facts([line], None, [], [], []).commands] == [("ls", 0)]


def test_a_turn_is_read_as_asked_done_and_said(tmp_path: Path) -> None:
    now = int(time.time() * 1000)
    db = tmp_path / "l3.db"
    events = [_chunk("Let me run the tests. "), _ask(), *_tool_events(), _chunk("The build "), _chunk("is fixed.")]
    _seed(db, _lines(events), created_ms=now)
    [turn] = _details(db, now)
    assert turn["prompt"] == "fix the build" and turn["stop_reason"] == "END_TURN"
    assert turn["message"] == "The build is fixed."  # only what came after the last tool or permission event
    assert turn["commands"] == [{"command": "pytest -q", "exit_code": 1}]
    assert turn["requests"] == [{"request_id": "1", "title": "Run pytest", "capability": "shell", "resource": "pytest -q"}]
    assert turn["session_title"] == "Build fixing" and turn["id"] == f"{SID}:1"


def test_trailing_tool_events_do_not_hide_the_last_text(tmp_path: Path) -> None:
    now = int(time.time() * 1000)
    db = tmp_path / "l3.db"
    _seed(db, _lines([_chunk("I will edit it."), *_tool_events()]), created_ms=now)
    [turn] = _details(db, now)
    assert turn["message"] == "I will edit it."


def test_an_unreported_exit_code_is_kept_unreported(tmp_path: Path) -> None:
    now = int(time.time() * 1000)
    db = tmp_path / "l3.db"
    _seed(db, _lines(_tool_events(code=None)), created_ms=now)
    [turn] = _details(db, now)
    assert turn["commands"] == [{"command": "pytest -q", "exit_code": None}]
    text = activity_log([{**turn, "kind": "turn_detail", "project_id": PROJECT}])["value"]["items"][0]["text"]
    assert "exit code unreported" in text


def test_a_direct_turn_shows_the_presenter_headline_or_says_nothing_was_recorded(tmp_path: Path) -> None:
    now = int(time.time() * 1000)
    db = tmp_path / "l3.db"
    mid = "33333333-3333-4333-8333-333333333333"
    _seed(db, _lines([], prompt="what changed?"), created_ms=now, backend="DIRECT", message_id=mid)
    con = sqlite3.connect(db)
    con.execute(
        "INSERT INTO csp_history (message_id, session_id, created_at, turn_text, csp_json, origin_render_cell)"
        " VALUES (?,?,?,?,?,?)",
        (mid, SID, now, None, json.dumps({"spoken_projection": {"bluf_headline": "Two files changed in the build"}}), "X"),
    )
    con.commit()
    con.close()
    [turn] = _details(db, now)
    assert turn["headline"] == "Two files changed in the build" and turn["message"] == ""
    text = activity_log([{**turn, "kind": "turn_detail", "project_id": PROJECT}])["value"]["items"][0]["text"]
    assert 'Presenter headline: "Two files changed in the build"' in text and "Agent says" not in text
    assert "No message was recorded" not in text  # a headline exists


def test_turns_outside_the_window_are_not_read(tmp_path: Path) -> None:
    now = int(time.time() * 1000)
    db = tmp_path / "l3.db"
    _seed(db, _lines([_chunk("hi")]), created_ms=now)
    start, end = datetime.fromtimestamp(now / 1000 + 120, UTC), datetime.fromtimestamp(now / 1000 + 240, UTC)
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        assert load_turn_details(con, PROJECT, start, end) == []
    finally:
        con.close()


def test_a_broken_turn_does_not_stop_the_others(tmp_path: Path) -> None:
    now = int(time.time() * 1000)
    db = tmp_path / "l3.db"
    _seed(db, ["not json", "{also not", "[]"], created_ms=now)
    [turn] = _details(db, now)
    assert turn["prompt"] == "" and turn["message"] == ""


def test_the_activity_log_reads_as_a_story_in_time_order() -> None:
    rows = [
        {"kind": "turn_detail", "id": "s:1", "project_id": "p", "session_id": "s", "session_title": "Fix",
         "ended_at": "2026-01-01T00:00:10.000Z", "prompt": "fix it", "stop_reason": "END_TURN",
         "commands": [{"command": "pytest", "exit_code": 1}],
         "decisions": [{"outcome": "approved", "action_kind": "FILE_WRITE", "summary": "a.py"}],
         "message": "Done", "requests": [], "headline": "", "backend": "KIRO_ACP"},
        {"kind": "work_diff", "id": "s:1:a.py", "project_id": "p", "session_id": "s", "path": "a.py",
         "change": "MODIFIED", "created_at": "2026-01-01T00:00:10.000Z"},
        {"kind": "check_run", "id": "s:c1", "project_id": "p", "session_id": "s", "command": "pytest",
         "status": "fail", "finished_at": "2026-01-01T00:00:20.000Z"},
        {"kind": "turn", "id": "s:2", "project_id": "p", "session_id": "s", "session_title": "Fix",
         "ended_at": "2026-01-01T00:00:30.000Z"},
    ]
    items = activity_log(rows)["value"]["items"]
    assert [i["kind"] for i in items] == ["TURN", "CHECK", "TURN"]
    first = items[0]["text"]
    for part in ('You asked: "fix it"', "The turn ended: END_TURN", "Changed 1 file: a.py",
                 "Ran pytest (exit 1)", "Decisions: approved FILE_WRITE a.py", 'Agent says (unverified): "Done"'):
        assert part in first
    assert items[0]["ref"] == {"kind": "TURN", "id": "s:1"}
    assert items[1]["ref"] == {"kind": "CHECK_RUN", "id": "s:c1"}
    assert items[2]["text"].endswith("Its details were not read.")


def test_session_cards_link_to_the_last_turn() -> None:
    rows = [
        {"kind": "session", "id": "s", "project_id": "p", "session_id": "s", "session_title": "Fix", "status": "IDLE",
         "last_turn": 4, "finished_at": "2026-01-01T00:00:30.000Z"},
        {"kind": "session", "id": "e", "project_id": "p", "session_id": "e", "session_title": "Empty", "status": "IDLE",
         "last_turn": 0, "finished_at": "2026-01-01T00:00:40.000Z"},
        {"kind": "turn", "id": "s:4", "project_id": "p", "session_id": "s", "ended_at": "2026-01-01T00:00:30.000Z"},
    ]
    table = session_cards(rows)["value"]["rows"]
    assert table[0]["ref"] == {"kind": "TURN", "id": "s:4"} and table[0]["cells"]["turns"] == 1
    assert table[1]["ref"] == {"kind": "LEDGER", "id": "e"}


def test_every_new_entry_has_its_shape_and_refs_on_chart_points() -> None:
    rows = [
        {"kind": "usage", "id": "s:1", "project_id": "p", "session_id": "s", "credits": 0.5,
         "created_at": "2026-01-01T00:00:10.000Z"},
        {"kind": "check_run", "id": "s:c1", "project_id": "p", "session_id": "s", "command": "x", "status": "fail",
         "finished_at": "2026-01-01T00:00:20.000Z"},
        {"kind": "session_failed", "id": "s", "project_id": "p", "session_id": "s", "session_title": "Fix",
         "reason": "failed", "created_at": "2026-01-01T00:00:20.000Z"},
    ]
    cat = build_project_catalog("p", "2026-01-01T00:00:00.000Z", "2026-01-02T00:00:00.000Z", rows)
    assert cat["project.activity_log"]["shape"] == "timeline" and cat["project.session_cards"]["shape"] == "table"
    assert cat["project.usage_per_day"]["value"]["points"][0]["ref"] == {"kind": "TURN", "id": "s:1"}
    assert cat["project.check_results"]["value"]["points"][0]["ref"] == {"kind": "CHECK_RUN", "id": "s:c1"}
    assert cat["project.crashes"]["value"]["items"][0]["ref"] == {"kind": "LEDGER", "id": "s"}


def test_the_report_route_carries_the_story(tmp_path: Path) -> None:
    now = int(time.time() * 1000) - 5000
    db = tmp_path / "l3.db"
    _seed(db, _lines([_chunk("Fixed."), ]), created_ms=now)
    app = FastAPI()
    app.include_router(build_reports_router(build_report_source(db), store=LazyReportStore(db), provider=None))
    res = TestClient(app, raise_server_exceptions=False).post(
        f"/api/projects/{PROJECT}/reports", json={"client_id": "c", "window": "since_marker", "template_id": "catch_up"}
    )
    assert res.status_code == 200, res.text
    log = res.json()["data"]["project.activity_log"]["value"]["items"]
    assert log and 'You asked: "fix the build"' in log[0]["text"] and "[Build fixing]" in log[0]["text"]


def test_the_unseen_counts_do_not_read_turn_records(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import capme.views.project_records as pr

    now = int(time.time() * 1000) - 5000
    db = tmp_path / "l3.db"
    _seed(db, _lines([_chunk("Fixed.")]), created_ms=now)

    def boom(*a: Any, **k: Any) -> Any:
        raise AssertionError("details are for report generation only")

    monkeypatch.setattr(pr, "load_turn_details", boom)
    app = FastAPI()
    app.include_router(build_reports_router(build_report_source(db), store=LazyReportStore(db), provider=None))
    res = TestClient(app).get(f"/api/projects/{PROJECT}/unseen", params={"client_id": "c"})
    assert res.status_code == 200 and res.json()["counts"]["turn"] == 1
    base = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        assert not any(r["kind"] == "turn_detail" for r in load_project_records(base, PROJECT))
    finally:
        base.close()


def test_a_waiting_approval_says_what_it_asks_for(tmp_path: Path) -> None:
    now = int(time.time() * 1000)
    db = tmp_path / "l3.db"
    _seed(db, _lines([_ask()]), created_ms=now)
    con = sqlite3.connect(db)
    con.execute(
        "INSERT INTO permission_requests (request_key, agent_session_id, turn_index, state, received_at, proposal_id)"
        " VALUES (?,?,?,?,?,?)", (f"{SID}:1:1", SID, 1, "HELD", now, "prop-1"))
    con.execute(  # answered by CAPME itself, and a pending one with no proposal: neither needs a text
        "INSERT INTO permission_requests (request_key, agent_session_id, turn_index, state, received_at)"
        " VALUES (?,?,?,?,?)", (f"{SID}:1:2", SID, 1, "RECEIVED", now))
    con.commit()
    con.close()
    ro = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        approvals = {r["id"]: r for r in load_project_records(ro, PROJECT) if r["kind"] == "approval"}
    finally:
        ro.close()
    assert approvals[f"{SID}:1:1"]["what"] == "shell pytest -q" and approvals[f"{SID}:1:1"]["auto"] is False
    assert approvals[f"{SID}:1:2"]["what"] == "" and approvals[f"{SID}:1:2"]["auto"] is True


def test_the_report_leads_with_the_brief_and_the_blocker(tmp_path: Path) -> None:
    now = int(time.time() * 1000) - 5000
    db = tmp_path / "l3.db"
    _seed(db, _lines([_ask(), _chunk("Waiting.")]), created_ms=now)
    con = sqlite3.connect(db)
    con.execute(
        "INSERT INTO permission_requests (request_key, agent_session_id, turn_index, state, received_at, proposal_id)"
        " VALUES (?,?,?,?,?,?)", (f"{SID}:1:1", SID, 1, "HELD", now, "prop-1"))
    con.commit()
    con.close()
    app = FastAPI()
    app.include_router(build_reports_router(build_report_source(db), store=LazyReportStore(db), provider=None))
    res = TestClient(app, raise_server_exceptions=False).post(
        f"/api/projects/{PROJECT}/reports", json={"client_id": "c", "window": "since_marker", "template_id": "catch_up"})
    assert res.status_code == 200, res.text
    report = res.json()
    assert report["spec"]["root"]["children"][0]["key"] == "brief"
    items = report["data"]["project.brief"]["value"]["items"]
    assert items[0]["text"].startswith("In this window: 1 turn in 1 session")
    assert any(i["text"].startswith('BLOCKED: waiting for your approval in "Build fixing": shell pytest -q') for i in items)
