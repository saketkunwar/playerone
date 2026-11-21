"""Post-turn Check_Commands (Req 28.2): rows for every outcome, and the turn never waits."""
from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from capme.agent.work.check_runner import CheckRunner, result_row
from capme.agent.work.checks import CheckError, CheckResult
from capme.memory.l3 import L3Store
from capme.views.project_records import load_project_records

SID = "sess-1"
PID = "11111111-1111-4111-8111-111111111111"


def _project(*commands: str, root: str = "/tmp") -> Any:
    return SimpleNamespace(project_id=PID, root=root, check_commands=commands, allow_uncapped_checks=False)


def _turn(project: Any) -> tuple[Any, Any]:
    return SimpleNamespace(record=SimpleNamespace(agent_session_id=SID)), SimpleNamespace(project=project)


async def _rows(l3: L3Store) -> list[dict[str, Any]]:
    cols = ("check_run_id", "name", "argv_json", "started_at", "ended_at", "result", "exit_code", "source_id")
    rows = await l3.fetchall(f"SELECT {', '.join(cols)} FROM check_runs ORDER BY started_at, rowid")
    return [dict(zip(cols, r, strict=True)) for r in rows]


def _run(tmp_path: Path, body: Any) -> None:
    async def go() -> None:
        l3 = await L3Store.open(tmp_path / "l3.db")
        try:
            await body(l3)
        finally:
            await l3.close()

    asyncio.run(go())


def _result(status: str, code: int | None = 0) -> CheckResult:
    return CheckResult(status, code, 0.1, b"out", b"err", started_at=1.0)


def test_result_mapping() -> None:
    assert result_row(_result("PASSED", 0)) == ("EXITED", 0)
    assert result_row(_result("FAILED", 2)) == ("EXITED", 2)
    for status in ("TIMEOUT", "OUT_OF_MEMORY", "REFUSED"):
        assert result_row(_result(status, None))[0] == status


def test_each_outcome_gets_a_finished_row(tmp_path: Path) -> None:
    async def body(l3: L3Store) -> None:
        outcomes = iter([_result("PASSED", 0), _result("FAILED", 1), _result("TIMEOUT", None)])
        calls: list[list[str]] = []

        async def runner(argv: list[str], **kw: Any) -> CheckResult:
            calls.append(argv)
            return next(outcomes)

        kept: list[tuple[str, str]] = []

        class Store:
            async def register(self, title: str, text: str, *, kind: str) -> Any:
                kept.append((title, text))
                return SimpleNamespace(source_id="s" * 64)

        r = CheckRunner(l3, set(), lambda project: Store(), runner)
        project = _project("pytest -q", "mypy src", "slow --x")
        for command in project.check_commands:
            await r.run_one(project, SID, command)
        rows = await _rows(l3)
        assert [(x["result"], x["exit_code"]) for x in rows] == [("EXITED", 0), ("EXITED", 1), ("TIMEOUT", None)]
        assert all(x["ended_at"] is not None and x["ended_at"] >= x["started_at"] for x in rows)
        assert all(x["source_id"] == "s" * 64 for x in rows)
        assert calls[0] == ["pytest", "-q"]
        assert kept[0][0].startswith(f"check/{SID}/") and "--- stdout ---\nout" in kept[0][1]

    _run(tmp_path, body)


def test_refusals_and_failures_to_run_still_get_a_row(tmp_path: Path) -> None:
    async def body(l3: L3Store) -> None:
        async def runner(argv: list[str], **kw: Any) -> CheckResult:
            if argv[0] == "refused":
                raise CheckError("working directory must be inside the Project_Root")
            raise RuntimeError("boom")

        r = CheckRunner(l3, set(), None, runner)
        project = _project("refused now", "explodes", "unbalanced 'quote")
        for command in project.check_commands:
            await r.run_one(project, SID, command)
        rows = await _rows(l3)
        assert [x["result"] for x in rows] == ["REFUSED", "REFUSED", "REFUSED"]
        assert rows[2]["argv_json"] == "[]"
        assert all(x["ended_at"] is not None for x in rows)

    _run(tmp_path, body)


def test_the_turn_does_not_wait_for_a_check(tmp_path: Path) -> None:
    async def body(l3: L3Store) -> None:
        release = asyncio.Event()

        async def runner(argv: list[str], **kw: Any) -> CheckResult:
            await release.wait()
            return _result("PASSED", 0)

        tasks: set[asyncio.Task[None]] = set()
        r = CheckRunner(l3, tasks, None, runner)
        runtime, guard = _turn(_project("pytest"))
        r.after_turn(runtime, guard, "END_TURN")  # returns at once
        await asyncio.sleep(0.05)
        running = await _rows(l3)
        assert len(running) == 1 and running[0]["ended_at"] is None  # started, not finished
        release.set()
        await asyncio.gather(*tasks)
        done = await _rows(l3)
        assert done[0]["result"] == "EXITED" and done[0]["ended_at"] is not None

    _run(tmp_path, body)


def test_no_commands_and_crashed_turns_start_nothing(tmp_path: Path) -> None:
    async def body(l3: L3Store) -> None:
        tasks: set[asyncio.Task[None]] = set()
        r = CheckRunner(l3, tasks, None, lambda *a, **k: asyncio.sleep(0))  # type: ignore[arg-type,return-value]
        r.after_turn(*_turn(_project()), "END_TURN")
        r.after_turn(*_turn(_project("pytest")), "BACKEND_CRASHED")
        r.after_turn(*_turn(_project("pytest")), "BACKEND_ERROR")
        assert not tasks

    _run(tmp_path, body)


def test_a_turn_ending_during_a_run_adds_one_more_pass(tmp_path: Path) -> None:
    async def body(l3: L3Store) -> None:
        gate = asyncio.Event()
        count = 0

        async def runner(argv: list[str], **kw: Any) -> CheckResult:
            nonlocal count
            count += 1
            if count == 1:
                await gate.wait()
            return _result("PASSED", 0)

        tasks: set[asyncio.Task[None]] = set()
        r = CheckRunner(l3, tasks, None, runner)
        runtime, guard = _turn(_project("pytest"))
        r.after_turn(runtime, guard, "END_TURN")
        await asyncio.sleep(0.05)
        for _ in range(3):  # three more turns end while the first pass runs
            r.after_turn(runtime, guard, "END_TURN")
        gate.set()
        await asyncio.gather(*tasks)
        assert count == 2  # the running pass plus one pass for everything after it

    _run(tmp_path, body)


def test_stored_runs_reach_the_report_records(tmp_path: Path) -> None:
    async def body(l3: L3Store) -> None:
        async def runner(argv: list[str], **kw: Any) -> CheckResult:
            return _result("TIMEOUT", None) if argv[0] == "slow" else _result("PASSED", 0)

        r = CheckRunner(l3, set(), None, runner)
        project = _project("ok", "slow")
        await l3.execute(
            "INSERT INTO projects (project_id, name, root, config_json, archived, created_at, updated_at)"
            " VALUES (?,?,?,?,0,1,1)", (PID, "p", "/tmp", "{}"),
        )
        await l3.execute(
            "INSERT INTO agent_sessions (agent_session_id, project_id, backend, title, status, created_at,"
            " last_activity_at) VALUES (?,?,?,?,?,1,1)", (SID, PID, "KIRO_ACP", "t", "IDLE"),
        )
        for command in project.check_commands:
            await r.run_one(project, SID, command)
        db = sqlite3.connect(tmp_path / "l3.db")
        try:
            records = [x for x in load_project_records(db, PID) if x["kind"] == "check_run"]
        finally:
            db.close()
        assert sorted((x["command"], x["status"]) for x in records) == [("ok", "pass"), ("slow", "fail")]

    _run(tmp_path, body)
