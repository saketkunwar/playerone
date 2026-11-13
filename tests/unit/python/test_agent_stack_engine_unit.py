"""Task 22.1: the agent stack on the real engine gate, desk handlers and Continuity_Ledger.

The Permission_Bridge submits to the engine Mutation_Risk_Gate through ``EngineProposalGate``;
answers come back through ``MutationRiskGate.on_answer`` and the ``agent:`` executor. The risk
classifier is replaced by a fixed result (the engine Req 24.43 allows supplying classifier
results to deterministic gate code). No child process, no model.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
import pytest_asyncio

from capme.agent.models import AgentEventKind
from capme.agent.permission import AgentPermissionExecutor
from capme.agent.projects import Host, ProjectCreate, ProjectStore
from capme.agent.stack import AgentStack, build_agent_stack
from capme.bridge.journal import Journal
from capme.bridge.server import CapmeBridge
from capme.csp.models import RenderCell, RiskTier
from capme.deskhitl import DeskHitl, attach_desk_hitl
from capme.hitl.risk import RiskClassification
from capme.ledger.ledger import ContinuityLedger, DeferReason, LedgerStatus
from capme.memory.l3 import L3Store

from test_agent_wiring_orchestrator_unit import FakeBackend, emit, end, permission

pytestmark = pytest.mark.asyncio


class FakeWs:
    def __init__(self) -> None:
        self.frames: list[dict[str, Any]] = []

    async def send_text(self, data: str) -> None:
        self.frames.append(json.loads(data))


@dataclass
class Env:
    stack: AgentStack
    desk: DeskHitl
    ledger: ContinuityLedger
    be: FakeBackend
    sid: str
    ws: FakeWs
    now: list[float]
    tmp: Path

    def frames(self, kind: str) -> list[dict[str, Any]]:
        return [f for f in self.ws.frames if f["type"] == kind]

    async def request(self, rid: int, kind: str, raw: dict[str, Any]) -> None:
        """Start a turn whose backend asks for one permission and waits for the answer."""

        async def turn(be: FakeBackend, sink: Any, text: str) -> None:
            await emit(sink, AgentEventKind.PERMISSION_REQUEST, permission(rid, f"t{rid}", kind, raw))
            await be.event_for(rid).wait()
            await end(sink)

        self.be.behaviours.append(turn)
        await self.stack.gateway.submit_prompt(self.sid, "go")

    async def until(self, predicate: Any) -> None:
        for _ in range(400):
            if predicate():
                return
            await asyncio.sleep(0.01)
        raise AssertionError("condition not reached")

    async def idle(self) -> None:
        await self.until(lambda: not self.stack.gateway._runtimes[self.sid].running)


def classify_as(tier: RiskTier | None) -> Any:
    async def classify(proposal: Any, scopes: Any) -> RiskClassification:
        if tier is None:
            raise RuntimeError("classifier down")
        from capme.hitl.risk import classify_risk

        base = RiskClassification(risk_tier=tier, reversible=1.0)
        # the engine's scope rule still applies on top of the fixed answer
        return classify_risk(
            proposal,
            SimpleNamespace(
                risk_tier=SimpleNamespace(top_choice=base.risk_tier.name),
                reversible=SimpleNamespace(probability_true=1.0),
            ),
            scopes,
        )

    return classify


async def make_env(tmp_path: Path, tier: RiskTier | None) -> Env:
    l3 = await L3Store.open(tmp_path / "data" / "capme_l3.db")
    journal = Journal(tmp_path / "data" / "capme_l3.db")
    bridge = CapmeBridge(journal=journal)
    ledger = ContinuityLedger(store=l3)
    desk = attach_desk_hitl(bridge, ledger)
    store = ProjectStore(tmp_path / "data" / "capme_l3.db")
    root = tmp_path / "root"
    root.mkdir()
    project = await store.create(ProjectCreate(name="p", root=str(root)))
    now = [1000.0]
    be = FakeBackend()
    stack = await build_agent_stack(
        l3=l3,
        bridge=bridge,
        ledger=ledger,
        desk=desk,
        projects=store,
        host=Host(
            home=tmp_path / "home",
            data_dir=tmp_path / "data",
            config_file=tmp_path / "config" / "capme.toml",
            secrets_file=tmp_path / "config" / "secrets.env",
        ),
        data_dir=tmp_path / "data",
        backend=be,
        classify=classify_as(tier),
        clock=lambda: now[0],
    )
    ws = FakeWs()
    await bridge.on_connect(ws, uuid4(), "desktop")
    record = await stack.gateway.start_session(project)
    env = Env(stack, desk, ledger, be, record.agent_session_id, ws, now, tmp_path)
    env._cleanup = (l3, journal, store)  # type: ignore[attr-defined]
    return env


@pytest_asyncio.fixture
async def make(tmp_path: Path) -> AsyncIterator[Any]:
    created: list[Env] = []

    async def factory(tier: RiskTier | None) -> Env:
        env = await make_env(tmp_path, tier)
        created.append(env)
        return env

    yield factory
    for env in created:
        await env.stack.gateway.shutdown(grace_s=1)
        await env.stack.aclose()
        l3, journal, store = env._cleanup  # type: ignore[attr-defined]
        await store.close()
        await journal.close()
        await l3.close()


def answer(pid: str, decision: str = "APPROVE", surface: str = "TAP", step: int = 1) -> Any:
    return SimpleNamespace(
        proposal_id=UUID(pid), decision=decision, surface=surface, confirmation_step=step, origin=None
    )


MOBILE = SimpleNamespace(client_type="android", render_cell=RenderCell.GLANCEABLE_MOBILE)
DESK = SimpleNamespace(client_type="desktop", render_cell=RenderCell.DEEP_AUDIT_DESKTOP)


async def test_agent_executor_is_registered_and_default_executor_kept(make: Any) -> None:
    env = await make(RiskTier.LOW)
    assert isinstance(env.desk.registry.resolve("agent:file"), AgentPermissionExecutor)
    assert env.desk.registry.resolve("prod/db") is env.desk.executor  # engine proposals unchanged


async def test_low_risk_request_is_broadcast_and_a_tap_approval_answers_allow_once(make: Any) -> None:
    env = await make(RiskTier.LOW)
    await env.request(1, "edit", {"path": "a.txt", "text": "hello"})
    await env.until(lambda: env.frames("hitl.request"))
    req = env.frames("hitl.request")[0]["payload"]
    assert req["agent_session_id"] == env.sid and req["message_id"] is None
    assert req["risk_tier"] == "LOW" and req["action"]["kind"] == "FILE_WRITE"
    assert any("hello" in line for line in req["action"]["view"]["lines"])
    pid = req["proposal_id"]
    record = env.desk.proposals[UUID(pid)]
    assert record.agent_session_id == env.sid and env.be.answers == []
    await env.desk.gate.on_answer(answer(pid), MOBILE)
    await env.idle()
    assert env.be.kinds() == ["allow_once"]
    assert record.status.value == "EXECUTED"
    # a second answer for the decided proposal sends nothing more
    await env.desk.gate.on_answer(answer(pid), MOBILE)
    assert len(env.be.answers) == 1


async def test_high_critical_request_needs_the_desk_with_step_two(make: Any) -> None:
    env = await make(RiskTier.LOW)
    await env.request(2, "edit", {"path": ".git/config", "text": "x"})  # a fixed Critical_Scope
    await env.until(lambda: env.frames("hitl.request"))
    req = env.frames("hitl.request")[0]["payload"]
    assert req["risk_tier"] == "HIGH_CRITICAL" and req["allowed_surfaces"] == ["DESKTOP_DIFF"]
    pid = req["proposal_id"]
    await env.desk.gate.on_answer(answer(pid, surface="TAP"), MOBILE)  # engine Req 13.9
    assert env.be.answers == []
    await env.desk.gate.on_answer(answer(pid, surface="DESKTOP_DIFF", step=1), DESK)
    assert env.be.answers == []
    await env.desk.gate.on_answer(answer(pid, surface="DESKTOP_DIFF", step=2), DESK)
    await env.idle()
    assert env.be.kinds() == ["allow_once"]


async def test_command_is_at_least_medium_and_other_kinds_are_high_critical(make: Any) -> None:
    env = await make(RiskTier.NONE)
    await env.request(3, "execute", {"command": "ls"})
    await env.until(lambda: env.frames("hitl.request"))
    assert env.frames("hitl.request")[0]["payload"]["risk_tier"] == "MEDIUM"  # floor, not NONE
    await env.stack.gateway.cancel(env.sid)
    await env.idle()
    await env.request(4, "think", {})
    await env.until(lambda: len(env.frames("hitl.request")) == 2)
    assert env.frames("hitl.request")[1]["payload"]["risk_tier"] == "HIGH_CRITICAL"
    await env.stack.gateway.cancel(env.sid)
    await env.idle()


async def test_decline_answers_reject_once_and_writes_a_declined_agent_entry(make: Any) -> None:
    env = await make(RiskTier.LOW)
    await env.request(5, "edit", {"path": "b.txt", "text": "x"})
    await env.until(lambda: env.frames("hitl.request"))
    pid = env.frames("hitl.request")[0]["payload"]["proposal_id"]
    await env.desk.gate.on_answer(answer(pid, decision="DECLINE"), MOBILE)
    await env.idle()
    assert env.be.kinds() == ["reject_once"]
    row = await env.ledger.find_open_by_proposal(UUID(pid))
    assert row is None  # the entry is DECLINED, not open
    entries = await env.stack.recovery._db.fetchall(
        "SELECT status, agent_session_id, message_id FROM ledger_entries WHERE proposal_id = ?", (pid,)
    )
    assert [tuple(r) for r in entries] == [("DECLINED", env.sid, None)]


async def test_gate_failure_defers_holds_then_rejects_at_max_hold(make: Any) -> None:
    env = await make(None)  # the classification call fails
    await env.request(6, "edit", {"path": "c.txt", "text": "x"})
    await env.until(lambda: env.desk.proposals)
    pid = next(iter(env.desk.proposals))
    record = env.desk.proposals[pid]
    # An unavailable gate is HIGH_CRITICAL and deferred; nothing executes (engine Req 13.19).
    assert env.be.answers == [] and record.classification.risk_tier == RiskTier.HIGH_CRITICAL
    open_entries = []
    for _ in range(400):
        open_entries = await env.ledger.unresolved_for_hydration()
        if open_entries:
            break
        await asyncio.sleep(0.01)
    assert [(e.defer_reason, e.agent_session_id) for e in open_entries] == [
        (DeferReason.GATE_UNAVAILABLE, env.sid)
    ]
    bridge = env.stack.permission_bridge
    await env.until(lambda: getattr(bridge._entries.get((env.sid, 6)), 'state', None) == 'HELD')
    env.now[0] += 1799
    await env.stack.tick()
    assert env.be.answers == []  # Max_Hold (30 min at ASK) not reached
    env.now[0] += 2
    await env.stack.tick()
    await env.idle()
    assert env.be.kinds() == ["reject_once"]
    assert "APPROVAL_HOLD_EXPIRED" in [f["payload"]["code"] for f in env.frames("notice")]
    states = await env.stack.recovery._db.fetchall(
        "SELECT status FROM ledger_entries WHERE agent_session_id = ?", (env.sid,)
    )
    assert [r[0] for r in states] == [LedgerStatus.DECLINED.value]
    # a late desk approval of the expired proposal sends nothing
    await env.desk.gate.on_answer(answer(str(pid), surface="DESKTOP_DIFF", step=2), DESK)
    assert len(env.be.answers) == 1


async def test_cancelled_request_closes_the_engine_proposal(make: Any) -> None:
    env = await make(RiskTier.LOW)
    await env.request(7, "edit", {"path": "d.txt", "text": "x"})
    await env.until(lambda: env.frames("hitl.request"))
    pid = env.frames("hitl.request")[0]["payload"]["proposal_id"]
    await env.stack.gateway.cancel(env.sid)
    await env.idle()
    assert env.be.kinds() == ["cancelled"]
    await env.desk.gate.on_answer(answer(pid), MOBILE)  # engine Req 13.18: already decided
    assert len(env.be.answers) == 1
    assert env.desk.proposals[UUID(pid)].status.value == "DECLINED"
