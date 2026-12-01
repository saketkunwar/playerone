"""Assembly of the agent front end on the CAPME backend (task 22.1).

``build_agent_stack`` creates the Agent_Gateway and connects it to the Autonomy_Policy, the
Permission_Bridge, the engine Mutation_Risk_Gate (through ``DeskHitl``), the Continuity_Ledger,
ungated detection, the Budget_Guard and Recovery. ``capme.app`` calls it from the FastAPI lifespan.

Proposals of the Permission_Bridge use the engine gate unchanged: ``EngineProposalGate`` stores a
``ProposalRecord`` in the desk's proposal store, so a ``hitl.answer`` for it runs through
``MutationRiskGate.on_answer`` and its rules (desk-only HIGH_CRITICAL, no client voice approval).
Executing the proposal answers the agent with ``allow_once`` through ``AgentPermissionExecutor``,
registered under ``agent:``. Nothing here calls a model except the engine's own ``mutation_risk``
Jev call site.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import shutil
import tempfile
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID

from capme.agent.autonomy import snapshot_from_project
from capme.agent.backend import AgentBackend
from capme.agent.backends.kiro.backend import KiroAcpBackend
from capme.agent.budget import BudgetGuard
from capme.agent.budget_log import l3_warning_sink
from capme.agent.gateway import AgentGateway
from capme.agent.orchestrator import REQUEST_CONTEXT, AgentOrchestrator, UngatedPort, parts_hit
from capme.agent.permission import (
    AgentPermissionExecutor,
    GlobScope,
    PermissionBridge,
    approval_view,
)
from capme.agent.permission_log import L3PermissionLog
from capme.agent.work.check_runner import CheckRunner
from capme.agent.approval_csp import approval_csp, gist
from capme.agent.projects import HostPaths, Project, ProjectStore
from capme.agent.metrics import store_presenter_latency
from capme.agent.presenter_run import PresenterRunner, store_released_csp
from capme.agent.session_state import L3SessionStore, store_event
from capme.agent.wire import AgentWire
from capme.agent.recovery import RecoveryService, crash_handler_for
from capme.agent import ungated as ung
from capme.bridge.events import CspReady, HitlRequest, Notice
from capme.bridge.mode_detector import render_cell_for
from capme.bridge.server import CapmeBridge
from capme.csp.models import CSP, HitlProposal, RenderCell, RiskTier, Surface
from capme.csp.pipeline import ProposalRecord
from capme.csp.enrich import risk_answers
from capme.deskhitl import DeskHitl
from capme.hitl.gate import APPROVAL_TIMEOUT_S, DeferReason, ProposalStatus, route
from capme.hitl.risk import RiskClassification, classify_risk
from capme.hitl.scopes import CriticalScope
from capme.ledger.ledger import ContinuityLedger, LedgerStatus
from capme.ledger.ledger import DeferReason as LedgerDeferReason
from capme.llm.provider import LLMProvider
from capme.memory.l3 import L3Store
from capme.memory.l4 import L4Store
from capme.sources.indexer import ScanConfig, scan_folders
from capme.sources.indexer import SourceFolder as ScanFolder
from capme.sources.store import LocalFileSourceStore

log = logging.getLogger(__name__)

INDEX_INTERVAL_S = 60.0  # design A9: the indexer re-scans every Source_Folder this often

AGENT_PREFIX = "agent:"
_CLOSED_LEDGER = frozenset({"SUPERSEDED", "DECLINED"})
#: Heads-down cells defer HIGH_CRITICAL requests (engine Req 13.8). When the client that sent the
#: session's latest prompt is not known (not connected any more), a request is routed as from the
#: desktop: the answer rules still apply.
DEFAULT_ORIGIN_CELL = RenderCell.DEEP_AUDIT_DESKTOP


class LedgerUngatedPort:
    """Ungated_Actions as Continuity_Ledger entries (Req 10.3, 10.4)."""

    def __init__(self, ledger: ContinuityLedger) -> None:
        self._ledger = ledger

    async def record(self, agent_session_id: str, item: ung.UngatedRecord, headline: str) -> None:
        await self._ledger.create(
            message_id=None,
            proposal_id=None,
            bluf_headline=headline,
            csp_ref=None,
            defer_reason=LedgerDeferReason.UNGATED_ACTION,
            status=LedgerStatus.PINNED_UNRESOLVED,
            agent_session_id=agent_session_id,
        )

    async def unresolved(self, agent_session_id: str) -> int:
        entries = await self._ledger.unresolved_for_hydration()
        return sum(
            1
            for e in entries
            if e.agent_session_id == agent_session_id
            and e.defer_reason is LedgerDeferReason.UNGATED_ACTION
        )


class AgentGateLedger:
    """``MutationRiskGate.ledger`` that also serves agent proposals (no CSP, so no message_id).

    Proposals the ``EngineProposalGate`` registered get agent entries and tell the
    Permission_Bridge about a decline or a deferral. All other proposals go to the engine's
    ``GateLedger`` unchanged.
    """

    def __init__(self, inner: Any, ledger: ContinuityLedger) -> None:
        self._inner = inner
        self._ledger = ledger
        self._agent: dict[UUID, str] = {}
        self.bridge: PermissionBridge | None = None

    def register(self, proposal_id: UUID, agent_session_id: str) -> None:
        self._agent[proposal_id] = agent_session_id

    def is_agent(self, proposal: Any) -> bool:
        return proposal.proposal_id in self._agent

    @staticmethod
    def _headline(proposal: HitlProposal) -> str:
        return proposal.human_rationale[:200]

    async def defer(self, proposal: Any, reason: Any) -> Any:
        sid = self._agent.get(proposal.proposal_id)
        if sid is None:
            return await self._inner.defer(proposal, reason)
        existing = await self._ledger.find_open_by_proposal(proposal.proposal_id)
        if existing is not None:
            return existing  # one open entry per proposal; the hold already runs
        entry = await self._ledger.create(
            message_id=None,
            proposal_id=proposal.proposal_id,
            bluf_headline=self._headline(proposal),
            csp_ref=None,
            defer_reason=reason,
            agent_session_id=sid,
        )
        if self.bridge is not None:
            await self.bridge.on_deferred(str(proposal.proposal_id))
        return entry

    async def decline_or_create(self, proposal: Any) -> Any:
        sid = self._agent.get(proposal.proposal_id)
        if sid is None:
            return await self._inner.decline_or_create(proposal)
        open_entry = await self._ledger.find_open_by_proposal(proposal.proposal_id)
        if open_entry is not None:
            result: Any = await self._ledger.transition(open_entry.entry_id, LedgerStatus.DECLINED)
        else:
            result = await self._ledger.create(
                message_id=None,
                proposal_id=proposal.proposal_id,
                bluf_headline=self._headline(proposal),
                csp_ref=None,
                defer_reason=None,
                status=LedgerStatus.DECLINED,
                agent_session_id=sid,
            )
        if self.bridge is not None:
            await self.bridge.on_declined(str(proposal.proposal_id))
        return result

    async def resolve(self, proposal: Any) -> Any:
        return await self._inner.resolve(proposal)


class EngineProposalGate:
    """``PermissionBridge.submit``: classify, floor, route and store an agent proposal.

    The same steps as the engine pipeline's dispatch (engine Req 13.1, 13.7, 13.8, 13.15, 13.16,
    13.19), for a proposal that belongs to an Agent_Session instead of a CSP.
    """

    def __init__(
        self,
        *,
        desk: DeskHitl,
        gate_ledger: AgentGateLedger,
        bridge: CapmeBridge,
        permission_bridge: Callable[[], PermissionBridge | None],
        origin_cell: RenderCell = DEFAULT_ORIGIN_CELL,
        approval_timeout_s: float = float(APPROVAL_TIMEOUT_S),
        classify: Callable[[HitlProposal, Sequence[CriticalScope]], Any] | None = None,
        on_release: Callable[[CSP], Awaitable[None]] | None = None,
        confirmations: Any = None,
    ) -> None:
        self._desk = desk
        self._ledger = gate_ledger
        self._bridge = bridge
        self._permission = permission_bridge
        self._cell = origin_cell
        #: Render_Cell of the client that prompted a session, or None (then ``origin_cell`` is used).
        self.origin_for: Callable[[str], RenderCell | None] | None = None
        self._timeout = approval_timeout_s
        self._classify = classify if classify is not None else self._engine_classify
        self._deadlines: set[asyncio.Task[None]] = set()
        #: Told about each approval CSP after it went to the clients (the Voice_Intent_Resolver context).
        self._on_release = on_release
        #: ``VoiceConfirmations``: MEDIUM proposals can be approved by voice with a read-back and a second yes.
        self._confirmations = confirmations
        #: Requests sent, kept so a client that (re)connects gets every still-open approval.
        self._sent: dict[UUID, Any] = {}
        self._csps: dict[UUID, CSP] = {}
        #: Requests held for the desk (engine Req 13.8): only a desktop client is given them.
        self._desk_only: set[UUID] = set()

    @staticmethod
    async def _engine_classify(
        proposal: HitlProposal, scopes: Sequence[CriticalScope]
    ) -> RiskClassification:
        try:
            answers = await risk_answers(proposal)
        except Exception:  # noqa: BLE001 - any failure is the safe default (engine Req 13.4)
            answers = None
        return classify_risk(proposal, answers, scopes)

    async def submit(self, proposal: HitlProposal, floor: Callable[[RiskTier], RiskTier]) -> None:
        ctx = REQUEST_CONTEXT.get()
        permission = self._permission()
        if ctx is None or permission is None or proposal.proposal_id is None:
            raise RuntimeError("no agent request is being handled")
        pid = proposal.proposal_id
        # Bound before anything can execute, so an execution finds its request.
        permission.bind_proposal(ctx.session_id, ctx.request_id, str(pid))
        self._ledger.register(pid, ctx.session_id)
        try:
            engine_scopes = tuple(s for s in ctx.scopes if not isinstance(s, GlobScope))
            base = await self._classify(proposal, engine_scopes)
            tier = floor(RiskTier(base.risk_tier))
            if parts_hit(ctx.action.target_scope, ctx.scopes):
                tier = RiskTier.HIGH_CRITICAL
            classification = RiskClassification(risk_tier=tier, reversible=base.reversible)
            cell = self.origin_for(ctx.session_id) if self.origin_for is not None else None
            decision = route(proposal, classification, cell or self._cell)
            log.info(
                "approval %s of %s: %s tier %s -> %s, answerable by %s",
                str(pid)[:8], ctx.session_id[:8], ctx.action.action_kind, classification.risk_tier.name,
                decision.action, [str(s) for s in decision.allowed_surfaces],
            )
            if decision.action == "EXECUTE_NOW":  # tier NONE (engine Req 13.15)
                await self._desk.gate.executor.execute(proposal)
            elif decision.action == "DEFER":
                assert decision.defer_reason is not None
                self._store(proposal, classification, decision.allowed_surfaces, ProposalStatus.DEFERRED, ctx.session_id)
                # Held for the desk, but the person is told first: the approval CSP says where to answer.
                csp = approval_csp(ctx.action, proposal, desk_only=True)
                self._csps[pid] = csp
                await self._release(csp)
                # The desk is given the request itself, so it has an approval to answer (the phone is not).
                self._desk_only.add(pid)
                await self._broadcast_request(proposal, classification, decision.allowed_surfaces, ctx)
                await self._ledger.defer(proposal, decision.defer_reason)
            else:
                self._store(proposal, classification, decision.allowed_surfaces, ProposalStatus.AWAITING, ctx.session_id)
                # The CSP first, so a client has the headline when the request arrives.
                csp = approval_csp(ctx.action, proposal)
                self._csps[pid] = csp
                await self._release(csp)
                await self._broadcast_request(proposal, classification, decision.allowed_surfaces, ctx)
                if (
                    self._confirmations is not None
                    and classification.risk_tier == RiskTier.MEDIUM
                    and Surface.VOICE in decision.allowed_surfaces
                ):
                    await self._confirmations.register(proposal, "the agent will " + gist(ctx.action))
                self._start_deadline(pid)
        except Exception:  # noqa: BLE001 - an unavailable gate executes nothing (engine Req 13.19)
            log.warning("risk gate unavailable for agent proposal %s", pid, exc_info=True)
            self._store(proposal, None, [], ProposalStatus.DEFERRED, ctx.session_id)
            await self._ledger.defer(proposal, DeferReason.GATE_UNAVAILABLE)

    async def _release(self, csp: CSP) -> None:
        """Send the approval CSP to every client with that client's own Render_Cell (like ``csp.ready``)."""
        for conn in self._bridge.connections():
            cell = render_cell_for(conn.cognitive_mode, conn.device_class)
            with contextlib.suppress(Exception):
                await self._bridge.send(conn, "csp.ready", CspReady(message_id=csp.message_id, csp=csp, render_cell=cell))
        if self._on_release is not None:
            with contextlib.suppress(Exception):
                await self._on_release(csp)

    def _store(
        self,
        proposal: HitlProposal,
        classification: RiskClassification | None,
        surfaces: Sequence[Any],
        status: ProposalStatus,
        session_id: str,
    ) -> None:
        if classification is None:
            # Gate unavailable: HIGH_CRITICAL, so only a desk answer with step 2 can ever execute it.
            classification = RiskClassification(risk_tier=RiskTier.HIGH_CRITICAL, reversible=0.0)
        assert proposal.proposal_id is not None
        self._desk.proposals[proposal.proposal_id] = ProposalRecord(
            proposal=proposal,
            classification=classification,
            allowed_surfaces=list(surfaces),
            status=status,
            agent_session_id=session_id,
        )

    async def _broadcast_request(
        self,
        proposal: HitlProposal,
        classification: RiskClassification,
        surfaces: Sequence[Any],
        ctx: Any,
    ) -> None:
        assert proposal.proposal_id is not None
        view = approval_view(ctx.action)
        request = HitlRequest(
            proposal_id=proposal.proposal_id,
            message_id=None,
            risk_tier=classification.risk_tier,
            reversible=classification.reversible,
            summary=proposal.human_rationale,
            allowed_surfaces=list(surfaces),
            agent_session_id=ctx.session_id,
            action={
                "kind": str(ctx.action.action_kind),
                "target_resource": ctx.action.target_resource,
                "target_scope": ctx.action.target_scope,
                "view": {"kind": view.action_kind, "lines": view.lines},
            },
        )
        self._sent[proposal.proposal_id] = request
        desk_only = proposal.proposal_id in self._desk_only
        for conn in self._bridge.connections():
            if desk_only and conn.client_type != "desktop":
                continue
            with contextlib.suppress(Exception):
                await self._bridge.send(conn, "hitl.request", request)

    async def replay(self, conn: Any) -> None:
        """Connect hook: send every agent approval that is still open to a client that just connected."""
        for pid, request in list(self._sent.items()):
            record = self._desk.proposals.get(pid)
            status = str(getattr(record, "status", "")) if record is not None else ""
            held = status.endswith("DEFERRED") and pid in self._desk_only
            if not (status.endswith("AWAITING") or held):
                self._sent.pop(pid, None)
                self._csps.pop(pid, None)
                self._desk_only.discard(pid)
                continue
            if held and conn.client_type != "desktop":
                continue
            csp = self._csps.get(pid)
            with contextlib.suppress(Exception):
                if csp is not None:  # the gist first, as when the request was made
                    cell = render_cell_for(conn.cognitive_mode, conn.device_class)
                    await self._bridge.send(conn, "csp.ready", CspReady(message_id=csp.message_id, csp=csp, render_cell=cell))
                await self._bridge.send(conn, "hitl.request", request)

    def _start_deadline(self, proposal_id: UUID) -> None:
        async def expire() -> None:
            await asyncio.sleep(self._timeout)  # engine Req 13.16
            await self._desk.gate.on_deadline(proposal_id)

        task = asyncio.get_running_loop().create_task(expire())
        self._deadlines.add(task)
        task.add_done_callback(self._deadlines.discard)

    async def aclose(self) -> None:
        for task in list(self._deadlines):
            task.cancel()
        await asyncio.gather(*self._deadlines, return_exceptions=True)


@dataclass
class AgentStack:
    gateway: AgentGateway
    orchestrator: AgentOrchestrator
    permission_bridge: PermissionBridge
    recovery: RecoveryService
    budget: BudgetGuard
    proposal_gate: EngineProposalGate
    ungated: UngatedPort
    wire: AgentWire
    projects: ProjectStore
    l3: L3Store
    sources_for: Callable[[Any], LocalFileSourceStore]
    _closers: list[Callable[[], Any]] = field(default_factory=list)
    _tasks: set[asyncio.Task[None]] = field(default_factory=set)
    _index_task: asyncio.Task[None] | None = None
    _index_next_check: float = 0.0
    _index_state: dict[str, tuple[float, tuple[tuple[str, str], ...]]] = field(default_factory=dict)

    async def tick(self) -> None:
        """Expire approval holds (Req 9.8, 25.14) and start the Source_Folder indexer. Called from the maintenance loop."""
        await self.permission_bridge.tick()
        self._schedule_index()

    def _schedule_index(self) -> None:
        """At most one indexer run at a time, checked once a second (design A9: on Project save and every 60 s)."""
        if self._index_task is not None and not self._index_task.done():
            return
        now = time.monotonic()
        if now < self._index_next_check:
            return
        self._index_next_check = now + 1.0
        task = asyncio.get_running_loop().create_task(self._index_due(now))
        self._index_task = task
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _index_due(self, now: float) -> None:
        """Scan the Source_Folders of every Project that is new, changed, or not scanned for ``INDEX_INTERVAL_S``."""
        try:
            for project in await self.projects.list(include_archived=False):
                if not project.source_folders:
                    continue
                signature = tuple((f.path, f.label) for f in project.source_folders)
                last = self._index_state.get(str(project.project_id))
                if last is not None and last[1] == signature and now - last[0] < INDEX_INTERVAL_S:
                    continue
                self._index_state[str(project.project_id)] = (now, signature)
                folders = [ScanFolder(Path(f.path), f.label) for f in project.source_folders]
                await scan_folders(self.sources_for(project), folders, ScanConfig(project_root=Path(project.root)))
        except Exception:
            log.exception("source indexing failed")

    async def aclose(self) -> None:
        await self.wire.aclose()
        await self.proposal_gate.aclose()
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        for closer in reversed(self._closers):
            try:
                result = closer()
                if hasattr(result, "__await__"):
                    await result
            except Exception:
                log.exception("agent stack closer failed")


async def build_agent_stack(
    *,
    l3: L3Store,
    bridge: CapmeBridge,
    ledger: ContinuityLedger,
    desk: DeskHitl,
    projects: ProjectStore,
    host: HostPaths,
    data_dir: Path,
    backend: AgentBackend | None = None,
    kiro_bin: str = "kiro-cli",
    agents_dir: Path | None = None,
    budgets: dict[str, float] | None = None,
    origin_cell: RenderCell = DEFAULT_ORIGIN_CELL,
    approval_timeout_s: float = float(APPROVAL_TIMEOUT_S),
    classify: Callable[[HitlProposal, Sequence[CriticalScope]], Any] | None = None,
    turn_sources: Callable[[Any], LocalFileSourceStore] | None = None,
    clock: Callable[[], float] = time.monotonic,
    presenter_provider: LLMProvider | None = None,
    presenter_setting: str = "always",
    max_agent_processes: int = 2,
    on_release: Callable[[CSP], Awaitable[None]] | None = None,
    confirmations: Any = None,
    on_ungated: str = "suspend",
) -> AgentStack:
    """Create the gateway and connect the Wave 3 components to it. Starts no child process."""
    data_dir.mkdir(parents=True, exist_ok=True)
    closers: list[Callable[[], Any]] = []
    stack_tasks: set[asyncio.Task[None]] = set()

    async def broadcast(code: str, text: str) -> None:
        for conn in bridge.connections():
            with contextlib.suppress(Exception):
                await bridge.send(conn, "notice", Notice(code=code, text=text))

    def budget_notice(notice: Any) -> None:
        code, text = str(notice.get("code", "")), str(notice.get("message", ""))
        task = asyncio.get_running_loop().create_task(broadcast(code, text))
        stack_tasks.add(task)
        task.add_done_callback(stack_tasks.discard)

    budget = BudgetGuard(
        data_dir / "capme_budget.db", budgets, notice_sink=budget_notice, warning_sink=l3_warning_sink(l3, stack_tasks)
    )
    closers.append(budget.close)

    recovery = RecoveryService(l3)
    # The Span_Tool (Req 13): each session of the Kiro backend gets the ``capme-sources`` MCP server and a sink
    # socket. The socket directory is short (a Unix socket path is limited) and private to this process.
    gateway_holder: list[AgentGateway] = []
    span_dir: Path | None = None
    if backend is None:
        span_dir = Path(tempfile.mkdtemp(prefix="capme-sp-"))
        closers.append(lambda: shutil.rmtree(span_dir, ignore_errors=True))
        backend = KiroAcpBackend(
            kiro_bin=kiro_bin,
            policy_snapshot=lambda project: snapshot_from_project(project, host),
            agents_dir=agents_dir,
            recorder=recovery.record_process,
            session_span_tool_server=lambda project, sid: gateway_holder[0].span_tool_entry(project, sid),
        )

    if turn_sources is None:
        l4 = await L4Store.open(data_dir / "capme_l4.db")
        closers.append(l4.close)
        cache: dict[str, LocalFileSourceStore] = {}

        def sources_for(project: Any) -> LocalFileSourceStore:
            pid = str(project.project_id)
            if pid not in cache:
                cache[pid] = LocalFileSourceStore(
                    pid, data_dir / "sources" / pid, data_dir / "capme_l4.db", l4=l4, l3=l3
                )
            return cache[pid]

        turn_sources = sources_for

    ungated_port = LedgerUngatedPort(ledger)

    async def lookup(project_id: str) -> Project:
        return await projects.get(UUID(project_id))

    orchestrator = AgentOrchestrator(
        host=host,
        budget=budget,
        projects=lookup,
        ungated_port=ungated_port,
        notice_hook=broadcast_hook(broadcast),
        clock=clock,
        on_ungated=on_ungated,
    )

    holder: list[PermissionBridge] = []
    gate_ledger = AgentGateLedger(desk.gate_ledger, ledger)
    desk.gate.ledger = gate_ledger
    proposal_gate = EngineProposalGate(
        desk=desk,
        gate_ledger=gate_ledger,
        bridge=bridge,
        permission_bridge=lambda: holder[0] if holder else None,
        origin_cell=origin_cell,
        approval_timeout_s=approval_timeout_s,
        classify=classify,
        on_release=on_release,
        confirmations=confirmations,
    )
    desk.gate.voice_confirmations = confirmations

    gateway = AgentGateway(
        backend,
        store=L3SessionStore(l3),
        turn_db=l3,
        turn_sources=turn_sources,
        orchestrator=orchestrator,
        span_socket_dir=span_dir,
        data_dir=data_dir if span_dir is not None else None,
        max_agent_processes=max_agent_processes,
    )
    gateway_holder.append(gateway)

    async def persist_event(event: Any) -> None:
        await store_event(l3, event)

    gateway.event_persist = persist_event

    async def ledger_set(proposal_id: str, status: str) -> None:
        pid = UUID(proposal_id)
        if status in _CLOSED_LEDGER:
            record = desk.proposals.get(pid)
            if record is not None:
                record.status = ProposalStatus.DECLINED  # a later desk approval is "already decided"
        entry = await ledger.find_open_by_proposal(pid)
        if entry is not None:
            await ledger.transition(entry.entry_id, LedgerStatus(status))

    async def pause(session_id: str) -> None:
        await gateway.cancel(session_id, clear=True)  # Req 19.5: the session stops taking work

    permission_bridge = PermissionBridge(
        gateway=gateway,
        notice=broadcast,
        submit=proposal_gate.submit,
        ledger_set=ledger_set,
        record_autonomy=gateway.record_autonomy,
        scopes=_request_scopes,
        clock=clock,
        pause=pause,
        session_notice=orchestrator.notice_for,
        requests=L3PermissionLog(l3),
    )
    holder.append(permission_bridge)
    gate_ledger.bridge = permission_bridge
    orchestrator.bridge = permission_bridge
    orchestrator.check_after_turn = CheckRunner(l3, stack_tasks, turn_sources).after_turn
    desk.register_executor(AGENT_PREFIX, AgentPermissionExecutor(permission_bridge))
    gateway.set_crash_handler(crash_handler_for(permission_bridge))
    presenter = (
        PresenterRunner(
            provider=presenter_provider,
            bridge=bridge,
            sources_for=turn_sources,
            budget=budget,
            setting=presenter_setting,
            on_latency=store_presenter_latency(l3),
            store_csp=store_released_csp(l3),
        )
        if presenter_provider is not None
        else None
    )
    wire = AgentWire(
        bridge=bridge,
        gateway=gateway,
        projects=projects,
        l3=l3,
        sources_for=turn_sources,
        presenter=presenter,
    )
    wire.install(desk, orchestrator)
    previous_update = ledger.on_update

    async def ledger_changed(entry: Any) -> None:
        if previous_update is not None:
            result = previous_update(entry)
            if isinstance(result, Awaitable):
                await result
        await wire.on_ledger_entry(entry)

    ledger.on_update = ledger_changed
    # After the wire's own connect hook: a client must have its sessions before it is sent their open requests.
    bridge.connect_hooks.append(proposal_gate.replay)
    proposal_gate.origin_for = wire.origin_cell
    return AgentStack(
        gateway=gateway,
        orchestrator=orchestrator,
        permission_bridge=permission_bridge,
        recovery=recovery,
        budget=budget,
        proposal_gate=proposal_gate,
        ungated=ungated_port,
        wire=wire,
        projects=projects,
        l3=l3,
        sources_for=turn_sources,
        _closers=closers,
        _tasks=stack_tasks,
    )


def broadcast_hook(broadcast: Callable[[str, str], Any]) -> Callable[[str, str, str], Any]:
    async def hook(session_id: str, code: str, text: str) -> None:
        await broadcast(code, text)

    return hook


def _request_scopes() -> Sequence[CriticalScope]:
    """Scopes of the request being handled; with none known, everything is a hit (fails closed)."""
    ctx = REQUEST_CONTEXT.get()
    if ctx is None:
        return (CriticalScope("**"),)
    return ctx.scopes
