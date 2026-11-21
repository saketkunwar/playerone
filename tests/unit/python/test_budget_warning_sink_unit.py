"""Budget warnings reach L3 once per project, day and key (Req 28.3)."""
from __future__ import annotations

import asyncio
import datetime as dt
import sqlite3
from pathlib import Path
from typing import Any

from capme.agent.budget import KIRO_CREDITS, BudgetGuard
from capme.agent.budget_log import l3_warning_sink
from capme.memory.l3 import L3Store

DAY = dt.date(2026, 11, 20)


def test_crossing_80_percent_calls_the_sink_once(tmp_path: Path) -> None:
    calls: list[tuple[str, str, str]] = []
    guard = BudgetGuard(
        tmp_path / "b.db", {"kiro_credits_per_day": 10}, warning_sink=lambda *a: calls.append(a), clock=lambda: DAY
    )
    guard.record_usage("p1", KIRO_CREDITS, 7)
    assert calls == []
    notice = guard.record_usage("p1", KIRO_CREDITS, 1.5)
    assert notice is not None and calls == [("p1", "2026-11-20", "kiro_credits_per_day")]
    guard.record_usage("p1", KIRO_CREDITS, 1)
    assert len(calls) == 1  # the same project, day and key warns once
    guard.record_usage("p1", KIRO_CREDITS, 20, local_date=dt.date(2026, 11, 21))
    assert len(calls) == 2  # a new day warns again
    guard.close()


def test_a_failing_sink_does_not_stop_usage_from_being_counted(tmp_path: Path) -> None:
    def broken(*a: Any) -> None:
        raise RuntimeError("sink down")

    guard = BudgetGuard(tmp_path / "b.db", {"kiro_credits_per_day": 10}, warning_sink=broken, clock=lambda: DAY)
    assert guard.record_usage("p1", KIRO_CREDITS, 9) is not None
    assert guard.usage("p1", DAY, (KIRO_CREDITS,)) == 9
    guard.close()


def test_the_l3_sink_writes_one_row(tmp_path: Path) -> None:
    async def go() -> None:
        l3 = await L3Store.open(tmp_path / "l3.db")
        tasks: set[asyncio.Task[None]] = set()
        guard = BudgetGuard(
            tmp_path / "b.db", {"kiro_credits_per_day": 10}, warning_sink=l3_warning_sink(l3, tasks), clock=lambda: DAY
        )
        guard.record_usage("p1", KIRO_CREDITS, 9)
        guard.record_usage("p1", KIRO_CREDITS, 1)
        await asyncio.gather(*tasks)
        rows = await l3.fetchall("SELECT project_id, local_date, metric FROM budget_warnings")
        assert [tuple(r) for r in rows] == [("p1", "2026-11-20", "kiro_credits_per_day")]
        await l3.close()
        guard.close()

    asyncio.run(go())


def test_the_report_words_a_stored_warning(tmp_path: Path) -> None:
    from capme.views.project_records import load_project_records

    con = sqlite3.connect(":memory:")
    con.executescript(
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
        INSERT INTO budget_warnings VALUES ('p1','2026-11-20','kiro_credits_per_day');
        """
    )
    [row] = load_project_records(con, "p1")
    assert row["message"] == "Kiro credits per day budget reached 80% on 2026-11-20"
