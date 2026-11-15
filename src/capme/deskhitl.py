"""Live wiring of the Mutation_Risk_Gate and Continuity_Ledger (Req 13.9, 14.5, 14.10, 14.16).

``attach_desk_hitl`` builds the gate, the ledger adapter and the handlers for the inbound
``hitl.answer``, ``ledger.pin`` and ``ledger.resolve`` events, and returns the ``risk_gate``,
``ledger`` and ``on_release`` arguments the CSP_Pipeline takes. Approval rules stay in
``capme.hitl.gate``; nothing here relaxes them.

``ledger.pin`` and ``ledger.resolve`` are not in the Req 3.3 list. Their names are a CAPME
extension (see ``capme.bridge.events``).
"""

from __future__ import annotations

import contextvars
import logging
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from capme.bridge.events import HitlAnswer, LedgerPin, LedgerResolve, Notice
from capme.bridge.mode_detector import render_cell_for
from capme.bridge.server import CapmeBridge, ClientConnection
from capme.csp.models import CSP, RenderCell
from capme.hitl.executor import (
    ExecutionResult,
    ExecutorRegistry,
    MutationExecutor,
    RecordOnlyExecutor,
)
from capme.hitl.gate import MutationRiskGate, ProposalStatus
from capme.ledger.ledger import (
    ContinuityLedger,
    DeferReason,
    LedgerStatus,
    TransitionRejected,
)
from capme.ledger.wiring import GateLedger

log = logging.getLogger(__name__)

MAX_RELEASED_PER_SESSION = 100


@dataclass(frozen=True)
class _ConnView:
    """What ``MutationRiskGate.on_answer`` reads from a connection."""

    client_type: str
    render_cell: RenderCell


class _ResolvingExecutor:
    """Runs the mutation, then resolves the proposal's open ledger entry (Req 14.10)."""

    def __init__(self, inner: MutationExecutor, ledger: GateLedger) -> None:
        self._inner = inner
        self._ledger = ledger

    async def execute(self, p: Any) -> ExecutionResult:
        result = await self._inner.execute(p)
        if not result.ok:
            raise RuntimeError(f"mutation failed: {result.detail}")
        await self._ledger.resolve(p)
        return result


class DeskHitl:
    def __init__(
        self,
        bridge: CapmeBridge,
        ledger: ContinuityLedger,
        executor: MutationExecutor | None = None,
    ) -> None:
        self._bridge = bridge
        self.ledger = ledger
        self.proposals: dict[UUID, Any] = {}
        self._released: dict[UUID, OrderedDict[UUID, CSP]] = {}
        self._current: contextvars.ContextVar[ClientConnection | None] = contextvars.ContextVar(
            "desk_hitl_conn", default=None
        )
        self.context_for: Any = None  # set by attach_desk_hitl to CspPipeline.context_for
        self.gate_ledger = GateLedger(ledger, lambda p: self.context_for(p))
        self.executor = executor if executor is not None else RecordOnlyExecutor()
        # Dispatch by target prefix; the empty prefix is the default executor. The agent
        # front end registers ``agent:`` here (capme.agent.stack).
        self.registry = ExecutorRegistry()
        self.registry.register("", self.executor)
        #: Awaited after each ``hitl.answer`` was handled: ``(conn, answer)``.
        self.answer_hooks: list[Any] = []
        self.gate = MutationRiskGate(
            self.proposals,
            self.gate_ledger,
            _ResolvingExecutor(self.registry, self.gate_ledger),
            self._notice,
        )

    def register_executor(self, prefix: str, executor: MutationExecutor) -> None:
        """Route proposals whose ``target_resource`` starts with ``prefix`` to ``executor``."""
        self.registry.register(prefix, executor)

    # --- pipeline hooks ---------------------------------------------------------------

    async def on_release(self, csp: CSP, session_id: UUID) -> None:
        if csp.system_error is not None:
            return
        per_session = self._released.setdefault(session_id, OrderedDict())
        per_session[csp.message_id] = csp
        while len(per_session) > MAX_RELEASED_PER_SESSION:
            per_session.popitem(last=False)

    # --- inbound handlers -------------------------------------------------------------

    async def _notice(self, code: str, text: str) -> None:
        conn = self._current.get()
        if conn is not None:
            await self._bridge.send(conn, "notice", Notice(code=code, text=text))

    async def on_answer(self, conn: ClientConnection, answer: HitlAnswer) -> None:
        token = self._current.set(conn)
        try:
            view = _ConnView(
                client_type=conn.client_type,
                render_cell=render_cell_for(conn.cognitive_mode, conn.device_class),
            )
            try:
                await self.gate.on_answer(answer, view)
            except Exception:  # noqa: BLE001 - a failed mutation stays deferred
                log.exception("hitl.answer failed for proposal %s", answer.proposal_id)
                await self._notice("HITL_EXECUTION_FAILED", "The change was not executed.")
        finally:
            self._current.reset(token)
        for hook in self.answer_hooks:
            try:
                await hook(conn, answer)
            except Exception:
                log.exception("answer hook failed for proposal %s", answer.proposal_id)

    async def on_pin(self, conn: ClientConnection, pin: LedgerPin) -> None:
        """Req 14.5: PINNED_UNRESOLVED / USER_PIN entry for a released CSP of the session."""
        released = self._released.get(conn.session_id)
        csp = None if released is None else released.get(pin.message_id)
        if csp is None:
            await self._bridge.send(
                conn, "notice", Notice(code="PIN_TARGET_UNKNOWN", text="No such CSP to pin.")
            )
            return
        proposal_id: UUID | None = None
        proposal = csp.hitl_proposal
        if proposal is not None and proposal.proposal_id is not None:
            record = self.proposals.get(proposal.proposal_id)
            if record is not None and record.status == ProposalStatus.AWAITING:
                proposal_id = proposal.proposal_id
        await self.ledger.create(  # an existing open entry for the message is kept (Req 14.6)
            message_id=csp.message_id,
            proposal_id=proposal_id,
            bluf_headline=csp.spoken_projection.bluf_headline,
            csp_ref=str(csp.message_id),
            defer_reason=DeferReason.USER_PIN,
        )

    async def on_resolve(self, conn: ClientConnection, req: LedgerResolve) -> None:
        """Req 14.10: the user marks an entry resolved; ``ledger.update`` follows from the ledger."""
        result = await self.ledger.transition(req.entry_id, LedgerStatus.RESOLVED)
        if isinstance(result, TransitionRejected):
            await self._bridge.send(
                conn, "notice", Notice(code="LEDGER_TRANSITION_REJECTED", text=result.reason)
            )


def attach_desk_hitl(
    bridge: CapmeBridge, ledger: ContinuityLedger, executor: MutationExecutor | None = None
) -> DeskHitl:
    desk = DeskHitl(bridge, ledger, executor)
    bridge.register(HitlAnswer, desk.on_answer)
    bridge.register(LedgerPin, desk.on_pin)
    bridge.register(LedgerResolve, desk.on_resolve)
    return desk


__all__ = ["DeskHitl", "attach_desk_hitl"]
