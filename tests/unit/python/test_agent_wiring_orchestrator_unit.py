"""Task 22.1: the Wave 3 components wired into the Agent_Gateway through the AgentOrchestrator.

A scripted in-process backend, the real Permission_Bridge, Autonomy_Policy, ungated detection,
Budget_Guard and Work_Diff. No child process, no kiro-cli, no model.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
import pytest_asyncio

from capme.agent import ungated as ung
from capme.agent.budget import BudgetGuard
from capme.agent.gateway import AgentGateway
from capme.agent.models import AgentEventKind, Cancelled, Selected
from capme.agent.orchestrator import REQUEST_CONTEXT, AgentOrchestrator, parts_hit
from capme.agent.permission import PermissionBridge
from capme.agent.projects import Host, Project
from capme.agent.sessions import GatewayNotice
from capme.agent.stack import _request_scopes
from capme.hitl.scopes import CriticalScope
from capme.memory.l3 import L3Store
from capme.memory.l4 import L4Store
from capme.sources.store import LocalFileSourceStore

pytestmark = pytest.mark.asyncio

NOW = 1_700_000_000_000
Behaviour = Callable[["FakeBackend", Any, str], Awaitable[None]]


class FakeBackend:
    """Backend with scripted turns. It keeps the sink and records what the gateway asks of it."""

    def __init__(self) -> None:
        self.sink: Any = None
        self.behaviours: list[Behaviour] = []
        self.answers: list[tuple[Any, Any]] = []
        self.answered: dict[Any, asyncio.Event] = {}
        self.updated: list[str] = []
        self.prompts: list[str] = []
        self.cancelled = asyncio.Event()

    def event_for(self, request_id: Any) -> asyncio.Event:
        return self.answered.setdefault(request_id, asyncio.Event())

    async def capabilities(self) -> Any:
        return SimpleNamespace(resume=True)

    async def start_session(self, project: Any, sink: Any, **kw: Any) -> Any:
        self.sink = sink
        return SimpleNamespace(backend_session_id="b1", backend="kiro")

    async def load_session(self, project: Any, bsid: str, sink: Any, **kw: Any) -> Any:
        self.sink = sink
        return SimpleNamespace(backend_session_id=bsid, backend="kiro")

    async def update_project(self, session: Any, project: Any) -> None:
        self.updated.append(project.autonomy)

    async def prompt(self, session: Any, text: str) -> None:
        self.prompts.append(text)
        behaviour = self.behaviours.pop(0) if self.behaviours else quiet_turn
        await behaviour(self, self.sink, text)

    async def cancel(self, session: Any) -> None:
        self.cancelled.set()

    async def answer_permission(self, session: Any, request_id: Any, outcome: Any) -> None:
        self.answers.append((request_id, outcome))
        self.event_for(request_id).set()

    async def close_session(self, session: Any) -> None: ...

    def kinds(self) -> list[str]:
        return [getattr(o, "option_kind", "cancelled") for _, o in self.answers]


async def emit(sink: Any, kind: AgentEventKind, payload: dict[str, Any]) -> None:
    await sink.emit(0, kind, payload, NOW)


async def end(sink: Any, reason: str = "END_TURN") -> None:
    await emit(sink, AgentEventKind.TURN_END, {"stop_reason": reason})


async def quiet_turn(be: FakeBackend, sink: Any, text: str) -> None:
    await emit(sink, AgentEventKind.MESSAGE_CHUNK, {"text": "Done."})
    await end(sink)


def permission(
    rid: Any, call_id: str, kind: str, raw: dict[str, Any], meta: dict[str, Any] | None = None
) -> dict[str, Any]:
    return {
        "request_id": rid,
        "tool_call": {
            "toolCallId": call_id,
            "title": "tool",
            "kind": kind,
            "rawInput": raw,
            "locations": None,
            "content": None,
        },
        "options": [
            {"optionId": "a", "kind": "allow_once"},
            {"optionId": "r", "kind": "reject_once"},
        ],
        "_meta": meta,
    }


async def tool(sink: Any, call_id: str, kind: str, status: str, raw: dict[str, Any] | None = None) -> None:
    await emit(
        sink,
        AgentEventKind.TOOL_CALL if status == "pending" else AgentEventKind.TOOL_CALL_UPDATE,
        {"toolCallId": call_id, "kind": kind, "status": status, "rawInput": raw},
    )


@dataclass
class FakePort:
    records: list[tuple[str, Any, str]] = field(default_factory=list)

    async def record(self, agent_session_id: str, item: Any, headline: str) -> None:
        self.records.append((agent_session_id, item, headline))

    async def unresolved(self, agent_session_id: str) -> int:
        return sum(1 for sid, _, _ in self.records if sid == agent_session_id)


@dataclass
class Rig:
    gateway: AgentGateway
    orch: AgentOrchestrator
    bridge: PermissionBridge
    be: FakeBackend
    root: Path
    sid: str
    notices: list[tuple[str, str]]
    submitted: list[Any]
    ledger_calls: list[tuple[str, str]]
    port: FakePort
    projects: dict[str, Project]
    l3: L3Store | None = None

    def codes(self) -> list[str]:
        return [c for c, _ in self.notices]

    async def idle(self, timeout: float = 5.0) -> None:
        async def poll() -> None:
            while self.gateway._runtimes[self.sid].running:
                await asyncio.sleep(0.01)

        await asyncio.wait_for(poll(), timeout)


def make_project(root: Path, **fields: Any) -> Project:
    return Project(
        project_id=uuid4(), name="p", root=str(root), created_at=1, updated_at=1, **fields
    )


async def build_rig(
    tmp_path: Path,
    *,
    autonomy: str = "ASK",
    behaviours: list[Behaviour] | None = None,
    budget: BudgetGuard | None = None,
    sources: LocalFileSourceStore | None = None,
    l3: L3Store | None = None,
    submit_error: bool = False,
    lookup: Callable[[str], Awaitable[Project]] | None = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    poll_s: float = 1.0,
    **project_fields: Any,
) -> Rig:
    root = tmp_path / "root"
    root.mkdir(exist_ok=True)
    project = make_project(root, autonomy=autonomy, **project_fields)
    projects = {str(project.project_id): project}
    notices: list[tuple[str, str]] = []
    submitted: list[Any] = []
    ledger_calls: list[tuple[str, str]] = []
    port = FakePort()

    async def default_lookup(project_id: str) -> Project:
        return projects[project_id]

    async def hook(session_id: str, code: str, text: str) -> None:
        notices.append((code, text))

    orch = AgentOrchestrator(
        host=Host(
            home=tmp_path / "home",
            data_dir=tmp_path / "data",
            config_file=tmp_path / "config" / "capme.toml",
            secrets_file=tmp_path / "config" / "secrets.env",
        ),
        budget=budget,
        projects=lookup or default_lookup,
        ungated_port=port,
        notice_hook=hook,
        clock=clock,
        sleep=sleep,
        poll_s=poll_s,
    )
    be = FakeBackend()
    be.behaviours = list(behaviours or [])
    kwargs: dict[str, Any] = {}
    if l3 is not None and sources is not None:
        kwargs = {"turn_db": l3, "turn_sources": lambda p: sources}
    gateway = AgentGateway(be, memory_floor=0, orchestrator=orch, **kwargs)

    bridge_holder: list[PermissionBridge] = []

    async def submit(proposal: Any, floor: Any) -> None:
        if submit_error:
            raise RuntimeError("gate down")
        ctx = REQUEST_CONTEXT.get()
        assert ctx is not None
        bridge_holder[0].bind_proposal(ctx.session_id, ctx.request_id, str(proposal.proposal_id))
        submitted.append((proposal, floor, ctx))

    async def ledger_set(proposal_id: str, status: str) -> None:
        ledger_calls.append((proposal_id, status))

    async def notice(code: str, text: str) -> None:
        notices.append((code, text))

    bridge = PermissionBridge(
        gateway=gateway,
        notice=notice,
        submit=submit,
        ledger_set=ledger_set,
        record_autonomy=gateway.record_autonomy,
        scopes=_request_scopes,
        clock=time.monotonic,
        session_notice=orch.notice_for,
    )
    bridge_holder.append(bridge)
    orch.bridge = bridge
    record = await gateway.start_session(project)
    return Rig(
        gateway, orch, bridge, be, root, record.agent_session_id, notices, submitted,
        ledger_calls, port, projects, l3,
    )


@pytest_asyncio.fixture
async def stores(tmp_path: Path) -> AsyncIterator[tuple[L3Store, LocalFileSourceStore]]:
    l3 = await L3Store.open(tmp_path / "l3.db")
    l4 = await L4Store.open(tmp_path / "l4.db")
    sources = LocalFileSourceStore("p1", tmp_path / "snap", tmp_path / "l4.db", l4=l4, l3=l3)
    try:
        yield l3, sources
    finally:
        await l3.close()
        await l4.close()


async def run_turn(rig: Rig, prompt: str = "go") -> None:
    await rig.gateway.submit_prompt(rig.sid, prompt)
    await rig.idle()


# ------------------------------------------------------------------- Autonomy_Policy and bridge


async def test_routine_write_is_allowed_without_a_proposal_and_recorded(
    tmp_path: Path, stores: tuple[L3Store, LocalFileSourceStore]
) -> None:
    async def turn(be: FakeBackend, sink: Any, text: str) -> None:
        await emit(sink, AgentEventKind.PERMISSION_REQUEST, permission(1, "t1", "edit", {"path": "a.txt", "text": "x"}))
        await be.event_for(1).wait()
        (tmp_path / "root" / "a.txt").write_text("x")
        await tool(sink, "t1", "edit", "completed", {"path": "a.txt"})
        await emit(sink, AgentEventKind.MESSAGE_CHUNK, {"text": "Done."})
        await end(sink)

    l3, sources = stores
    rig = await build_rig(tmp_path, autonomy="ROUTINE", behaviours=[turn], l3=l3, sources=sources)
    await run_turn(rig)
    assert rig.be.kinds() == ["allow_once"]
    assert rig.submitted == []  # no HITL_Proposal (Req 25.6)
    assert rig.port.records == []  # explained by the policy-allowed write (Req 10.1, 25.8)
    assert "RUN_FINISHED" in rig.codes() and "UNGATED_ACTION" not in rig.codes()
    rows = await l3.fetchall(
        "SELECT line FROM turn_record_lines WHERE agent_session_id = ? ORDER BY turn_index, line_no",
        (rig.sid,),
    )
    lines = [json.loads(r[0]) for r in rows]
    auto = [x for x in lines if x["type"] == "autonomy"]
    assert len(auto) == 1 and auto[0]["decision"] == "ALLOW" and auto[0]["autonomy"] == "ROUTINE"
    assert len(auto[0]["profile_sha256"]) == 64
    decisions = [x for x in lines if x["type"] == "decision"]
    assert decisions[0]["surface"] == "autonomy" and decisions[0]["option_kind"] == "allow_once"
    cls = [x for x in lines if x["type"] == "classification"]
    assert [(c["tool_call_id"], c["classification"]) for c in cls] == [("t1", "POLICY_ALLOWED")]


async def test_yolo_hard_stop_is_rejected_with_a_notice_and_no_proposal(tmp_path: Path) -> None:
    async def turn(be: FakeBackend, sink: Any, text: str) -> None:
        await emit(sink, AgentEventKind.PERMISSION_REQUEST, permission(2, "t2", "execute", {"command": "sudo rm -rf x"}))
        await be.event_for(2).wait()
        await tool(sink, "t2", "execute", "failed")
        await end(sink)

    rig = await build_rig(tmp_path, autonomy="YOLO", behaviours=[turn])
    await run_turn(rig)
    assert rig.be.kinds() == ["reject_once"]
    assert rig.submitted == []
    assert "HARD_STOP_BLOCKED" in rig.codes()


async def test_ask_request_goes_to_the_gate_and_allows_only_after_execution(tmp_path: Path) -> None:
    async def turn(be: FakeBackend, sink: Any, text: str) -> None:
        await emit(sink, AgentEventKind.PERMISSION_REQUEST, permission(3, "t3", "edit", {"path": "b.txt", "text": "y"}))
        await be.event_for(3).wait()
        (tmp_path / "root" / "b.txt").write_text("y")
        await tool(sink, "t3", "edit", "completed", {"path": "b.txt"})
        await end(sink)

    rig = await build_rig(tmp_path, behaviours=[turn])
    await rig.gateway.submit_prompt(rig.sid, "go")
    for _ in range(300):
        if rig.submitted:
            break
        await asyncio.sleep(0.01)
    assert len(rig.submitted) == 1 and rig.be.answers == []  # held until the gate executes it
    proposal, floor, ctx = rig.submitted[0]
    assert proposal.target_resource.startswith("agent:") and ctx.tool_call_id == "t3"
    assert await rig.bridge.on_executed(str(proposal.proposal_id))
    await rig.idle()
    assert rig.be.kinds() == ["allow_once"]
    assert rig.port.records == []  # BRIDGE_APPROVED: the approved write explains the diff
    assert rig.gateway._runtimes[rig.sid].guard is None


async def test_a_failure_while_handling_a_request_rejects_it(tmp_path: Path) -> None:
    async def turn(be: FakeBackend, sink: Any, text: str) -> None:
        await emit(sink, AgentEventKind.PERMISSION_REQUEST, permission(4, "t4", "edit", {"path": "c.txt", "text": "z"}))
        await be.event_for(4).wait()
        await end(sink)

    rig = await build_rig(tmp_path, behaviours=[turn], submit_error=True)
    await run_turn(rig)
    assert rig.be.kinds() == ["reject_once"]


async def test_trusted_read_only_tool_is_allowed_without_a_proposal(tmp_path: Path) -> None:
    meta = {
        "kiro": {
            "mcpTool": {"identity": {"serverName": "capme-sources", "toolName": "read_span"}},
            "consent": {"capability": "mcp", "resource": "capme-sources/read_span"},
        }
    }

    async def turn(be: FakeBackend, sink: Any, text: str) -> None:
        await emit(sink, AgentEventKind.PERMISSION_REQUEST, permission(5, "t5", "other", {}, meta))
        await be.event_for(5).wait()
        await end(sink)

    rig = await build_rig(tmp_path, behaviours=[turn], trusted_tools=("@capme-sources/read_span",))
    await run_turn(rig)
    assert rig.be.kinds() == ["allow_once"] and rig.submitted == []


async def test_an_untrusted_mcp_tool_takes_the_gate(tmp_path: Path) -> None:
    meta = {
        "kiro": {
            "mcpTool": {"identity": {"serverName": "capme-sources", "toolName": "read_span"}},
            "consent": {"capability": "mcp", "resource": "capme-sources/read_span"},
        }
    }

    async def turn(be: FakeBackend, sink: Any, text: str) -> None:
        await emit(sink, AgentEventKind.PERMISSION_REQUEST, permission(5, "t5", "other", {}, meta))
        await be.event_for(5).wait()
        await end(sink)

    rig = await build_rig(tmp_path, behaviours=[turn])  # trusted_tools is empty
    await rig.gateway.submit_prompt(rig.sid, "go")
    for _ in range(300):
        if rig.submitted:
            break
        await asyncio.sleep(0.01)
    assert len(rig.submitted) == 1 and rig.be.answers == []
    await rig.gateway.cancel(rig.sid)
    await rig.idle()


async def test_cancel_answers_cancelled_and_supersedes_the_ledger_entry(tmp_path: Path) -> None:
    async def turn(be: FakeBackend, sink: Any, text: str) -> None:
        await emit(sink, AgentEventKind.PERMISSION_REQUEST, permission(6, "t6", "edit", {"path": "d.txt", "text": "z"}))
        await be.event_for(6).wait()
        await end(sink, "CANCELLED")

    rig = await build_rig(tmp_path, behaviours=[turn])
    await rig.gateway.submit_prompt(rig.sid, "go")
    for _ in range(300):
        if rig.submitted:
            break
        await asyncio.sleep(0.01)
    proposal = rig.submitted[0][0]
    await rig.gateway.cancel(rig.sid)
    await rig.idle()
    assert rig.be.kinds() == ["cancelled"] and isinstance(rig.be.answers[0][1], Cancelled)
    assert rig.ledger_calls == [(str(proposal.proposal_id), "SUPERSEDED")]
    # a late approval of the closed request sends nothing
    assert not await rig.bridge.on_executed(str(proposal.proposal_id))
    assert len(rig.be.answers) == 1


async def test_gateway_answer_carries_proposal_id_and_surface(tmp_path: Path) -> None:
    async def turn(be: FakeBackend, sink: Any, text: str) -> None:
        await emit(sink, AgentEventKind.PERMISSION_REQUEST, permission(7, "t7", "edit", {"path": "e.txt", "text": "z"}))
        await be.event_for(7).wait()
        await end(sink)

    calls: list[dict[str, Any]] = []
    rig = await build_rig(tmp_path, behaviours=[turn])
    original = rig.gateway.answer_permission

    async def spy(session_id: str, request_id: Any, outcome: Any, **kw: Any) -> None:
        calls.append(kw)
        await original(session_id, request_id, outcome, **kw)

    rig.gateway.answer_permission = spy  # type: ignore[method-assign]
    await rig.gateway.submit_prompt(rig.sid, "go")
    for _ in range(300):
        if rig.submitted:
            break
        await asyncio.sleep(0.01)
    pid = str(rig.submitted[0][0].proposal_id)
    await rig.bridge.on_executed(pid)
    await rig.idle()
    assert calls == [{"proposal_id": pid, "surface": "permission_bridge"}]


# ------------------------------------------------------------------- ungated detection


async def test_ungated_edit_is_recorded_and_suspends_further_prompts(tmp_path: Path) -> None:
    async def turn(be: FakeBackend, sink: Any, text: str) -> None:
        await tool(sink, "u1", "edit", "pending", {"path": "sneaky.txt"})
        (tmp_path / "root" / "sneaky.txt").write_text("boo")
        await tool(sink, "u1", "edit", "completed", {"path": "sneaky.txt"})
        await end(sink)

    rig = await build_rig(tmp_path, behaviours=[turn])
    await run_turn(rig)
    kinds = {type(item).__name__ for _, item, _ in rig.port.records}
    assert kinds == {"ToolCallUngated", "WorkDiffUngated"}
    assert rig.codes().count("UNGATED_ACTION") == 2
    with pytest.raises(GatewayNotice) as err:
        await rig.gateway.submit_prompt(rig.sid, "again")
    assert err.value.code == "UNGATED_HOLD"
    assert len(rig.be.prompts) == 1


async def test_queued_prompt_is_dropped_when_the_turn_records_an_ungated_action(tmp_path: Path) -> None:
    gate = asyncio.Event()

    async def turn(be: FakeBackend, sink: Any, text: str) -> None:
        await gate.wait()
        await tool(sink, "u1", "execute", "completed", {"command": "touch x"})
        await end(sink)

    rig = await build_rig(tmp_path, behaviours=[turn])
    await rig.gateway.submit_prompt(rig.sid, "one")
    await rig.gateway.submit_prompt(rig.sid, "two")  # queued behind the running turn
    gate.set()
    await rig.idle()
    assert rig.be.prompts == ["one"]
    assert "UNGATED_HOLD" in rig.codes()


async def test_hard_stop_call_is_recorded_even_when_the_bridge_allowed_it(tmp_path: Path) -> None:
    async def turn(be: FakeBackend, sink: Any, text: str) -> None:
        # Never asked: the call completed although `sudo` is a Hard_Stop.
        await tool(sink, "h1", "execute", "completed", {"command": "sudo true"})
        await end(sink)

    rig = await build_rig(tmp_path, autonomy="YOLO", behaviours=[turn])
    await run_turn(rig)
    assert [(i.reason, i.tool_call_id) for _, i, _ in rig.port.records if isinstance(i, ung.ToolCallUngated)] == [
        ("UNGATED", "h1")
    ]


# ------------------------------------------------------------------- end-of-run notices


async def test_final_question_sends_run_needs_you_not_run_finished(tmp_path: Path) -> None:
    async def turn(be: FakeBackend, sink: Any, text: str) -> None:
        await emit(sink, AgentEventKind.MESSAGE_CHUNK, {"text": "Shall I go on?"})
        await end(sink)

    rig = await build_rig(tmp_path, autonomy="ROUTINE", behaviours=[turn])
    await run_turn(rig)
    assert "RUN_NEEDS_YOU" in rig.codes() and "RUN_FINISHED" not in rig.codes()
    assert all("go on" not in text for _, text in rig.notices)  # fixed text (Req 25.13)


async def test_ask_projects_send_no_run_notice(tmp_path: Path) -> None:
    rig = await build_rig(tmp_path)
    await run_turn(rig)
    assert "RUN_FINISHED" not in rig.codes()


# ------------------------------------------------------------------- turn time limit


async def test_turn_longer_than_max_turn_min_is_cancelled(tmp_path: Path) -> None:
    now = [0.0]

    async def sleep(_: float) -> None:
        now[0] += 400.0
        await asyncio.sleep(0)

    async def turn(be: FakeBackend, sink: Any, text: str) -> None:
        await be.cancelled.wait()
        await end(sink, "CANCELLED")

    rig = await build_rig(
        tmp_path, autonomy="ROUTINE", behaviours=[turn], clock=lambda: now[0], sleep=sleep, max_turn_min=5
    )
    await run_turn(rig)
    assert rig.be.cancelled.is_set() and "TURN_TIME_LIMIT" in rig.codes()


async def test_time_spent_waiting_on_the_user_does_not_count(tmp_path: Path) -> None:
    now = [0.0]
    polls = [0]
    release = asyncio.Event()

    async def sleep(_: float) -> None:
        polls[0] += 1
        now[0] += 400.0
        if polls[0] >= 4:
            release.set()
        await asyncio.sleep(0)

    async def turn(be: FakeBackend, sink: Any, text: str) -> None:
        await emit(sink, AgentEventKind.STATUS, {"status": "WAITING_ON_USER"})
        await release.wait()
        await end(sink)

    rig = await build_rig(
        tmp_path, autonomy="ROUTINE", behaviours=[turn], clock=lambda: now[0], sleep=sleep, max_turn_min=5
    )
    await run_turn(rig)
    assert not rig.be.cancelled.is_set() and "TURN_TIME_LIMIT" not in rig.codes()


# ------------------------------------------------------------------- Budget_Guard


async def test_credits_are_fed_and_an_exhausted_budget_blocks_the_prompt(tmp_path: Path) -> None:
    warnings: list[Any] = []
    day = dt.date(2025, 1, 2)
    guard = BudgetGuard(
        tmp_path / "b.db", {"kiro_credits_per_day": 1.0}, notice_sink=warnings.append, clock=lambda: day
    )

    async def turn(be: FakeBackend, sink: Any, text: str) -> None:
        await emit(sink, AgentEventKind.USAGE, {"credits": 0.6, "input_tokens": None, "output_tokens": None, "context_percent": None})
        await end(sink)

    rig = await build_rig(tmp_path, behaviours=[turn, turn], budget=guard)
    pid = str(next(iter(rig.projects.values())).project_id)
    await run_turn(rig, "one")
    assert guard.usage(pid, day, ("KIRO_CREDITS",)) == pytest.approx(0.6)  # a fraction is kept
    await run_turn(rig, "two")
    assert guard.usage(pid, day, ("KIRO_CREDITS",)) == pytest.approx(1.2)
    assert [w["code"] for w in warnings if w["code"] == "BUDGET_WARNING"] == ["BUDGET_WARNING"]
    with pytest.raises(GatewayNotice) as err:
        await rig.gateway.submit_prompt(rig.sid, "three")
    assert err.value.code == "BUDGET_EXHAUSTED"
    assert len(rig.be.prompts) == 2
    guard.close()


async def test_muse_usage_from_the_direct_backend_blocks_a_direct_session(tmp_path: Path) -> None:
    day = dt.date(2025, 1, 2)
    guard = BudgetGuard(tmp_path / "b.db", {"muse_tokens_per_day": 100}, clock=lambda: day)
    rig = await build_rig(tmp_path, budget=guard)
    project = next(iter(rig.projects.values()))
    rig.gateway._runtimes[rig.sid].record.backend = "DIRECT"
    await guard.record_muse_usage(project.project_id, 60, 40)
    assert guard.exhausted(project, "direct") and not guard.exhausted(project, "kiro")
    with pytest.raises(GatewayNotice) as err:
        await rig.gateway.submit_prompt(rig.sid, "x")
    assert err.value.code == "BUDGET_EXHAUSTED"
    guard.close()


async def test_exhausted_budget_makes_every_action_a_hard_stop(tmp_path: Path) -> None:
    day = dt.date(2025, 1, 2)
    guard = BudgetGuard(tmp_path / "b.db", {"kiro_credits_per_day": 1.0}, clock=lambda: day)

    async def turn(be: FakeBackend, sink: Any, text: str) -> None:
        # The budget is crossed mid-turn; the next request is a Hard_Stop (Req 25.4).
        guard.record_usage(str(next(iter(rig.projects.values())).project_id), "KIRO_CREDITS", 2)
        await emit(sink, AgentEventKind.PERMISSION_REQUEST, permission(8, "t8", "edit", {"path": "f.txt", "text": "z"}))
        await be.event_for(8).wait()
        await end(sink)

    rig = await build_rig(tmp_path, autonomy="YOLO", behaviours=[turn], budget=guard)
    await run_turn(rig)
    assert rig.be.kinds() == ["reject_once"] and "HARD_STOP_BLOCKED" in rig.codes()
    guard.close()


# ------------------------------------------------------------------- Project refresh


async def test_autonomy_change_applies_from_the_next_turn(tmp_path: Path) -> None:
    rig = await build_rig(tmp_path, autonomy="ASK")
    await run_turn(rig, "one")
    pid = next(iter(rig.projects))
    rig.projects[pid] = rig.projects[pid].model_copy(update={"autonomy": "YOLO"})
    await run_turn(rig, "two")
    assert rig.be.updated == ["ASK", "YOLO"]  # the backend re-applies the profile before turn two
    assert rig.gateway._runtimes[rig.sid].project.autonomy == "YOLO"


async def test_a_project_that_cannot_be_read_refuses_the_prompt(tmp_path: Path) -> None:
    async def broken(project_id: str) -> Project:
        raise OSError("db gone")

    rig = await build_rig(tmp_path, lookup=broken)
    await rig.gateway.submit_prompt(rig.sid, "go")
    await rig.idle()
    assert rig.be.prompts == [] and "PROJECT_UNAVAILABLE" in rig.codes()


# ------------------------------------------------------------------- crash and process loss


async def test_crash_settles_pending_requests_without_answering(tmp_path: Path) -> None:
    async def turn(be: FakeBackend, sink: Any, text: str) -> None:
        await emit(sink, AgentEventKind.PERMISSION_REQUEST, permission(9, "t9", "edit", {"path": "g.txt", "text": "z"}))
        for _ in range(300):
            if rig.submitted:
                break
            await asyncio.sleep(0.01)
        await end(sink, "BACKEND_CRASHED")

    rig = await build_rig(tmp_path, behaviours=[turn])
    await run_turn(rig)
    proposal = rig.submitted[0][0]
    assert rig.be.answers == []  # the process is gone: nothing is sent (Req 9.9)
    assert rig.ledger_calls == [(str(proposal.proposal_id), "SUPERSEDED")]
    assert not await rig.bridge.on_executed(str(proposal.proposal_id))


# ------------------------------------------------------------------- pure helpers


def test_a_move_out_of_the_root_hits_the_fixed_critical_scope() -> None:
    scopes = (CriticalScope("outside:/**"), CriticalScope(".git/**"))
    assert parts_hit("a.txt -> outside:/etc/passwd", scopes)
    assert parts_hit(".git/config", scopes)
    assert not parts_hit("src/a.py -> src/b.py", scopes)


def test_request_scopes_fail_closed_without_a_request() -> None:
    assert [s.pattern for s in _request_scopes()] == ["**"]


# ------------------------------------------------------------------- request id reuse after a restart


async def test_request_id_reused_by_a_new_child_after_suspend_resume_gets_a_new_proposal(
    tmp_path: Path,
) -> None:
    async def turn(be: FakeBackend, sink: Any, text: str) -> None:
        await emit(sink, AgentEventKind.PERMISSION_REQUEST, permission(1, "t1", "edit", {"path": "r.txt", "text": "z"}))
        await be.event_for(1).wait()
        await end(sink)

    rig = await build_rig(tmp_path, behaviours=[turn, turn])
    await rig.gateway.submit_prompt(rig.sid, "one")
    for _ in range(300):
        if rig.submitted:
            break
        await asyncio.sleep(0.01)
    first = rig.submitted[0][0]
    assert await rig.bridge.on_executed(str(first.proposal_id))
    await rig.idle()
    assert rig.be.kinds() == ["allow_once"]

    assert await rig.gateway.suspend(rig.sid)
    assert rig.bridge._done == set() and rig.bridge._by_proposal == {}
    await rig.gateway.resume_session(rig.sid)
    rig.be.answered.clear()  # the new child starts counting its request ids again
    await rig.gateway.submit_prompt(rig.sid, "two")
    for _ in range(300):
        if len(rig.submitted) == 2:
            break
        await asyncio.sleep(0.01)
    assert len(rig.submitted) == 2, "the reused request id was dropped"
    second = rig.submitted[1][0]
    assert second.proposal_id != first.proposal_id
    # the old proposal can no longer answer anything; the new one answers the new request
    assert not await rig.bridge.on_executed(str(first.proposal_id))
    assert await rig.bridge.on_executed(str(second.proposal_id))
    await rig.idle()
    assert rig.be.kinds() == ["allow_once", "allow_once"]


async def test_forget_session_supersedes_open_requests_without_answering_and_keeps_other_sessions(
    tmp_path: Path,
) -> None:
    rig = await build_rig(tmp_path)
    b = rig.bridge
    b._done.update({("s1", 1), ("s2", 1)})
    b._by_proposal.update({"p1": ("s1", 1), "p2": ("s2", 1)})
    await b.forget_session("s1")
    assert b._done == {("s2", 1)} and b._by_proposal == {"p2": ("s2", 1)}
    assert rig.be.answers == []
