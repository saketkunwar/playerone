"""Unit tests for task 22 (component A21, Req 19.1 to 19.6): crash, sweep, shutdown."""

from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
import pytest_asyncio

from capme.agent.backends.kiro.backend import KiroAcpBackend
from capme.agent.backends.kiro.process import ProcessRow
from capme.agent.gateway import AgentGateway
from capme.agent.models import AgentEventKind, SessionStatus
from capme.agent.projects import Project
from capme.agent.recovery import RecoveryService, crash_handler_for, graceful_shutdown
from capme.memory.l3 import L3Store

pytestmark = pytest.mark.asyncio

FAKE = Path(__file__).resolve().parents[1] / "fixtures" / "acp" / "fake_agent.py"


@pytest_asyncio.fixture
async def l3(tmp_path: Path) -> AsyncIterator[L3Store]:
    store = await L3Store.open(tmp_path / "l3.db")
    try:
        yield store
    finally:
        await store.close()


# ------------------------------------------------------------------ Req 19.3 startup sweep
async def _seed(db: L3Store) -> None:
    await db.execute(
        "INSERT INTO projects VALUES ('p','n','/r','{}',0,1,1)"
    )
    for sid, status in [("s-run", "RUNNING"), ("s-wait", "WAITING_ON_USER"), ("s-stall", "STALLED"),
                        ("s-idle", "IDLE"), ("s-fail", "FAILED")]:
        await db.execute(
            "INSERT INTO agent_sessions (agent_session_id, backend_session_id, project_id, backend, title,"
            " status, created_at, last_activity_at) VALUES (?, 'b', 'p', 'KIRO_ACP', '', ?, 1, 1)",
            (sid, status),
        )
    await db.execute(
        "INSERT INTO hitl_proposals (proposal_id, agent_session_id, proposal_json, risk_tier, reversible,"
        " allowed_surfaces, status, created_at) VALUES ('prop1','s-wait','{}','HIGH',0.0,'[]','AWAITING',1)"
    )
    await db.execute(
        "INSERT INTO hitl_proposals (proposal_id, agent_session_id, proposal_json, risk_tier, reversible,"
        " allowed_surfaces, status, created_at, decided_at) VALUES ('prop2','s-idle','{}','LOW',1.0,'[]','EXECUTED',1,2)"
    )
    await db.execute(
        "INSERT INTO permission_requests (request_key, agent_session_id, turn_index, proposal_id, state, received_at)"
        " VALUES ('s-wait:1:5','s-wait',1,'prop1','HELD',1)"
    )
    await db.execute(
        "INSERT INTO permission_requests (request_key, agent_session_id, turn_index, state, option_sent,"
        " received_at, answered_at) VALUES ('s-idle:1:6','s-idle',1,'ALLOWED','allow_once',1,2)"
    )
    await db.execute(
        "INSERT INTO ledger_entries (entry_id, proposal_id, agent_session_id, bluf_headline, status,"
        " defer_reason, created_at) VALUES ('e1','prop1','s-wait','x','PINNED_UNRESOLVED','HIGH_CRITICAL_DEFERRED',1)"
    )
    await db.execute(
        "INSERT INTO ledger_entries (entry_id, agent_session_id, bluf_headline, status,"
        " defer_reason, created_at) VALUES ('e2','s-idle','ungated','PINNED_UNRESOLVED','UNGATED_ACTION',1)"
    )


async def test_startup_sweep_interrupts_sessions_and_supersedes_open_entries(l3: L3Store) -> None:
    await _seed(l3)
    report = await RecoveryService(l3, clock=lambda: 99).startup_sweep()

    rows = dict(await l3.fetchall("SELECT agent_session_id, status FROM agent_sessions"))
    assert rows == {"s-run": "INTERRUPTED", "s-wait": "INTERRUPTED", "s-stall": "INTERRUPTED",
                    "s-idle": "IDLE", "s-fail": "FAILED"}
    assert sorted(report.sessions_interrupted) == ["s-run", "s-stall", "s-wait"]
    req = await l3.fetchall("SELECT request_key, state, answered_at FROM permission_requests ORDER BY 1")
    assert req == [("s-idle:1:6", "ALLOWED", 2), ("s-wait:1:5", "CANCELLED", 99)]
    props = dict(await l3.fetchall("SELECT proposal_id, status FROM hitl_proposals"))
    assert props == {"prop1": "DECLINED", "prop2": "EXECUTED"}
    ledger = dict(await l3.fetchall("SELECT entry_id, status FROM ledger_entries"))
    assert ledger == {"e1": "SUPERSEDED", "e2": "PINNED_UNRESOLVED"}  # ungated entries are not permission entries
    assert (report.requests_cancelled, report.proposals_declined, report.ledger_superseded) == (1, 1, 1)


async def test_startup_sweep_is_idempotent(l3: L3Store) -> None:
    await _seed(l3)
    svc = RecoveryService(l3)
    await svc.startup_sweep()
    again = await svc.startup_sweep()
    assert (again.sessions_interrupted, again.requests_cancelled, again.ledger_superseded) == ([], 0, 0)


async def test_startup_sweep_kills_recorded_process_group(l3: L3Store) -> None:
    proc = subprocess.Popen(["sleep", "60"], start_new_session=True)
    try:
        svc = RecoveryService(l3)
        await svc.record_process(ProcessRow(proc.pid, os.getpgid(proc.pid), "u"), "s1")
        report = await svc.startup_sweep()
        assert report.processes_killed == [proc.pid]
        assert proc.wait(timeout=5) == -signal.SIGTERM
        rows = await l3.fetchall("SELECT ended_at FROM agent_processes")
        assert rows[0][0] is not None
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


async def test_startup_sweep_spares_a_reused_pid(l3: L3Store) -> None:
    proc = subprocess.Popen(["sleep", "60"], start_new_session=True)
    try:
        svc = RecoveryService(l3, clock=lambda: 1_000)  # row claims an old start: this pid is a newer process
        await svc.record_process(ProcessRow(proc.pid, os.getpgid(proc.pid), "u"), "s1")
        report = await svc.startup_sweep()
        assert report.processes_killed == [] and report.processes_gone == 1
        assert proc.poll() is None
    finally:
        proc.kill()
        proc.wait()


# ------------------------------------------------------------------ Req 19.1, 19.2 crash
def _project(tmp_path: Path) -> Project:
    return Project(project_id=uuid4(), name="p", root=str(tmp_path), created_at=1, updated_at=1)


async def test_crash_mid_turn_fails_session_and_resends_nothing(tmp_path: Path, l3: L3Store) -> None:
    record = tmp_path / "record.jsonl"
    scenario = json.loads((FAKE.parent / "scenarios" / "crash_mid_turn.json").read_text())
    sc = tmp_path / "sc.json"
    sc.write_text(json.dumps({**scenario, "record_path": str(record)}))
    kiro = tmp_path / "kiro"
    kiro.write_text(f"#!/bin/sh\nexec {sys.executable} {FAKE} {sc}\n")
    kiro.chmod(0o755)
    backend = KiroAcpBackend(kiro_bin=str(kiro), scope_available=False, secrets=lambda: ())

    handled: list[tuple[str, list[Any]]] = []

    async def handler(sid: str, pending: list[Any]) -> None:
        handled.append((sid, pending))

    gw = AgentGateway(backend, memory_floor=0, crash_handler=handler)
    events: list[Any] = []

    async def sub(event: Any) -> None:
        events.append(event)

    rec = await gw.start_session(_project(tmp_path))
    sid = rec.agent_session_id
    gw.subscribe(sid, sub)
    await gw.submit_prompt(sid, "first")
    await gw.submit_prompt(sid, "queued")
    for _ in range(400):
        if rec.status is SessionStatus.FAILED:
            break
        await asyncio.sleep(0.05)
    assert rec.status is SessionStatus.FAILED
    assert handled == [(sid, [])]
    stops = [e.payload for e in events if e.kind is AgentEventKind.TURN_END]
    assert stops == [{"stop_reason": "BACKEND_CRASHED"}]
    codes = [e.payload.get("code") for e in events if e.kind is AgentEventKind.BACKEND_ERROR]
    assert "AGENT_CRASHED" in codes
    await asyncio.sleep(0.3)
    sent = [json.loads(line)["received"] for line in record.read_text().splitlines() if '"received"' in line]
    prompts = [m for m in sent if m.get("method") == "session/prompt"]
    assert len(prompts) == 1  # the queued prompt was dropped, not resent
    assert gw._runtimes[sid].queue == type(gw._runtimes[sid].queue)()
    await gw.shutdown(1.0)


async def test_crash_handler_cancels_each_pending_request_for_a_dead_process() -> None:
    calls: list[tuple[str, Any, bool]] = []

    class Bridge:
        async def cancel(self, session_id: str, request_id: Any, *, process_alive: bool = True) -> None:
            calls.append((session_id, request_id, process_alive))

    await crash_handler_for(Bridge())("s", [3, 4])
    assert calls == [("s", 3, False), ("s", 4, False)]


# ------------------------------------------------------------------ Req 19.4 shutdown, 19.6 disconnect
class _Backend:
    def __init__(self, hang_close: bool = False) -> None:
        self.hang_close = hang_close
        self.answers: list[Any] = []
        self.cancels = 0
        self.closed = 0
        self.entered = asyncio.Event()
        self.sink: Any = None

    async def capabilities(self) -> Any:
        return SimpleNamespace(resume=True)

    async def start_session(self, project: Any, sink: Any) -> Any:
        self.sink = sink
        return SimpleNamespace(backend_session_id="b", backend="fake")

    async def load_session(self, project: Any, bsid: str, sink: Any) -> Any:
        return SimpleNamespace(backend_session_id=bsid, backend="fake")

    async def prompt(self, session: Any, text: str) -> None:
        await self.sink.emit(1, AgentEventKind.PERMISSION_REQUEST, {"request_id": 7}, 1)
        self.entered.set()
        await asyncio.sleep(60)

    async def cancel(self, session: Any) -> None:
        self.cancels += 1

    async def answer_permission(self, session: Any, request_id: Any, outcome: Any) -> None:
        self.answers.append((request_id, type(outcome).__name__))

    async def close_session(self, session: Any) -> None:
        self.closed += 1
        if self.hang_close:
            await asyncio.sleep(60)


def _stub_project() -> Any:
    return SimpleNamespace(project_id="p", root=Path.cwd(), idle_timeout_minutes=15)


async def test_shutdown_cancels_turns_answers_cancelled_and_suspends() -> None:
    be = _Backend()
    gw = AgentGateway(be, memory_floor=0)
    rec = await gw.start_session(_stub_project())
    await gw.submit_prompt(rec.agent_session_id, "go")
    await asyncio.wait_for(be.entered.wait(), 5)
    await graceful_shutdown(gw, None, 2.0)
    assert be.cancels == 1
    assert be.answers == [(7, "Cancelled")]
    assert be.closed == 1
    assert rec.status is SessionStatus.SUSPENDED


async def test_shutdown_kills_groups_after_the_grace_period() -> None:
    be = _Backend(hang_close=True)
    gw = AgentGateway(be, memory_floor=0)
    rec = await gw.start_session(_stub_project())
    killed: list[bool] = []

    async def kill() -> None:
        killed.append(True)

    loop = asyncio.get_running_loop()
    t0 = loop.time()
    await gw.shutdown(0.2, kill)
    assert killed == [True]
    assert loop.time() - t0 < 5
    assert rec.status is SessionStatus.IDLE  # the stop did not finish; the sweep fixes the rest


async def test_client_disconnect_does_not_stop_the_session_and_catch_up_works() -> None:
    be = _Backend()
    gw = AgentGateway(be, memory_floor=0)
    rec = await gw.start_session(_stub_project())
    seen: list[Any] = []

    async def sub(event: Any) -> None:
        seen.append(event)

    unsubscribe = gw.subscribe(rec.agent_session_id, sub)
    await gw.submit_prompt(rec.agent_session_id, "go")
    await asyncio.wait_for(be.entered.wait(), 5)
    unsubscribe()  # client disconnects
    assert gw._runtimes[rec.agent_session_id].running
    assert rec.status is SessionStatus.RUNNING
    await be.sink.emit(1, AgentEventKind.MESSAGE_CHUNK, {"text": "later"}, 2)
    gw.subscribe(rec.agent_session_id, sub)  # reconnects
    await be.sink.emit(1, AgentEventKind.MESSAGE_CHUNK, {"text": "after"}, 3)
    assert [e.payload.get("text") for e in seen if e.kind is AgentEventKind.MESSAGE_CHUNK] == ["after"]
    await gw.shutdown(1.0)
