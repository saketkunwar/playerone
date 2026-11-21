"""Audit evidence for report links: one check run with its output, and a turn's requests and ungated actions."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import httpx
import pytest
from fastapi import FastAPI

from capme.agent.work.check_runner import CheckRunner
from capme.agent.work.checks import CheckResult
from capme.audit import session as audit
from capme.audit.rest import build_audit_router
from capme.memory.l3 import L3Store
from capme.memory.l4 import L4Store
from capme.sources.store import LocalFileSourceStore

PROJECT = "11111111-1111-4111-8111-111111111111"
SID = "22222222-2222-4222-8222-222222222222"


async def _seed(tmp_path: Path) -> tuple[L3Store, LocalFileSourceStore, str, L4Store]:
    l3 = await L3Store.open(tmp_path / "l3.db")
    l4 = await L4Store.open(tmp_path / "l4.db")
    store = LocalFileSourceStore(PROJECT, tmp_path / "snap", tmp_path / "l4.db", l4=l4, l3=l3)
    await l3.execute(
        "INSERT INTO agent_sessions (agent_session_id, project_id, backend, title, status, created_at,"
        " last_activity_at) VALUES (?,?,?,?,?,1,1)",
        (SID, PROJECT, "KIRO_ACP", "t", "IDLE"),
    )

    async def runner(argv: list[str], **kw: Any) -> CheckResult:
        return CheckResult("FAILED", 1, 0.2, b"E   assert 1 == 2\n", b"", started_at=1.0)

    project = SimpleNamespace(project_id=PROJECT, root=str(tmp_path), check_commands=("pytest -q",),
                              allow_uncapped_checks=False)
    check_id = await CheckRunner(l3, set(), lambda p: store, runner).run_one(project, SID, "pytest -q")
    return l3, store, check_id, l4


@pytest.mark.asyncio
async def test_a_check_run_comes_back_with_its_output(tmp_path: Path) -> None:
    l3, store, check_id, l4 = await _seed(tmp_path)
    try:
        found = await audit.check_run_detail(l3, store, SID, check_id)
        assert found is not None
        assert found["name"] == "pytest -q" and found["argv"] == ["pytest", "-q"]
        assert found["result"] == "EXITED" and found["exit_code"] == 1
        assert found["output"] is not None and "assert 1 == 2" in found["output"]
        assert await audit.check_run_detail(l3, store, SID, "nope") is None
        assert await audit.check_run_detail(l3, store, "other-session", check_id) is None
    finally:
        await l3.close()
        await l4.close()


@pytest.mark.asyncio
async def test_a_turn_lists_its_permission_requests_and_ungated_actions(tmp_path: Path) -> None:
    l3 = await L3Store.open(tmp_path / "l3.db")
    try:
        await l3.execute(
            "INSERT INTO agent_sessions (agent_session_id, project_id, backend, title, status, created_at,"
            " last_activity_at) VALUES (?,?,?,?,?,1,1)", (SID, PROJECT, "KIRO_ACP", "t", "IDLE"))
        await l3.execute(
            "INSERT INTO turn_records (agent_session_id, turn_index, record_sha256, prev_record_sha256, byte_length,"
            " source_id, created_at) VALUES (?,?,?,?,?,?,?)", (SID, 2, "h", "", 1, "s", 5))
        await l3.execute(
            "INSERT INTO permission_requests (request_key, agent_session_id, turn_index, state, received_at,"
            " answered_at, option_sent) VALUES (?,?,?,?,?,?,?)", (f"{SID}:2:1", SID, 2, "ALLOWED", 10, 12, "allow_once"))
        await l3.execute(
            "INSERT INTO permission_requests (request_key, agent_session_id, turn_index, state, received_at)"
            " VALUES (?,?,?,?,?)", (f"{SID}:3:1", SID, 3, "RECEIVED", 20))
        await l3.execute(
            "INSERT INTO ungated_actions (ungated_id, agent_session_id, turn_index, source, detail_json,"
            " ledger_entry_id, created_at) VALUES (?,?,?,?,?,?,?)",
            ("u1", SID, 2, "tool_call", json.dumps({"title": "rm x"}), "l1", 11))
        turn = await audit.turn_detail(l3, None, SID, 2)
        assert turn is not None
        assert [r["request_key"] for r in turn["permission_requests"]] == [f"{SID}:2:1"]
        assert turn["permission_requests"][0]["state"] == "ALLOWED"
        assert turn["ungated"] == [{"ungated_id": "u1", "source": "tool_call", "detail": {"title": "rm x"},
                                    "ledger_entry_id": "l1", "created_at": 11}]
    finally:
        await l3.close()


@pytest.mark.asyncio
async def test_the_check_run_route(tmp_path: Path) -> None:
    l3, store, check_id, l4 = await _seed(tmp_path)
    try:
        stack = SimpleNamespace(
            l3=l3,
            projects=SimpleNamespace(get=_async(lambda pid: SimpleNamespace(project_id=pid))),
            sources_for=lambda project: store,
        )
        app = FastAPI()
        app.include_router(build_audit_router(lambda: stack, tmp_path / "exports"))
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
            ok = await client.get(f"/api/agent/sessions/{SID}/checks/{check_id}")
            assert ok.status_code == 200 and ok.json()["exit_code"] == 1
            assert (await client.get(f"/api/agent/sessions/{SID}/checks/missing")).status_code == 404
        off = FastAPI()
        off.include_router(build_audit_router(lambda: None, tmp_path / "exports"))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=off), base_url="http://t") as client:
            assert (await client.get(f"/api/agent/sessions/{SID}/checks/x")).status_code == 503
    finally:
        await l3.close()
        await l4.close()


def _async(fn: Any) -> Any:
    async def call(arg: Any) -> Any:
        return fn(arg if not isinstance(arg, UUID) else str(arg))

    return call
