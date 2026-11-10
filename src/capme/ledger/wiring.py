"""Bridge wiring and Mutation_Risk_Gate adapters for the Continuity_Ledger (Req 14.4, 14.15, 14.16).

* ``attach_ledger_to_bridge`` sends one ``ledger.update`` per created or changed entry to every
  Desktop_Client, sends ``notice(LEDGER_WRITE_FAILED)`` when an L3 write fails, and hydrates a
  Desktop_Client with its PINNED_UNRESOLVED entries when it connects.
* ``GateLedger`` provides the ``defer`` and ``decline_or_create`` methods the HITL gate calls.
"""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from uuid import UUID

from capme.bridge.events import LedgerUpdate, Notice
from capme.bridge.server import CapmeBridge, ClientConnection
from capme.csp.models import HitlProposal
from capme.ledger.ledger import (
    ContinuityLedger,
    DeferReason,
    ExistingEntry,
    LedgerEntry,
    LedgerStatus,
    TransitionRejected,
)


def attach_ledger_to_bridge(ledger: ContinuityLedger, bridge: CapmeBridge) -> None:
    def desktops() -> list[ClientConnection]:
        return [c for c in bridge.connections() if c.client_type == "desktop"]

    async def on_update(entry: LedgerEntry) -> None:
        for conn in desktops():
            await bridge.send(conn, "ledger.update", LedgerUpdate(entry=entry.to_wire()))

    async def on_write_failed(code: str, text: str) -> None:
        for conn in bridge.connections():
            await bridge.send(conn, "notice", Notice(code=code, text=text))

    async def hydrate(conn: ClientConnection) -> None:
        if conn.client_type != "desktop":
            return

        async def send(entry: LedgerEntry) -> None:
            await bridge.send(conn, "ledger.update", LedgerUpdate(entry=entry.to_wire()))

        await ledger.hydrate(send)

    ledger.on_update = on_update
    ledger.on_write_failed = on_write_failed
    bridge.connect_hooks.append(hydrate)


@dataclass(frozen=True)
class ProposalContext:
    """What the ledger needs about the CSP a proposal belongs to."""

    message_id: UUID
    bluf_headline: str
    csp_ref: str


ContextResolver = Callable[[HitlProposal], ProposalContext | Awaitable[ProposalContext]]


class GateLedger:
    """Adapter with the ``ledger`` interface of ``MutationRiskGate``."""

    def __init__(self, ledger: ContinuityLedger, resolve: ContextResolver) -> None:
        self.ledger = ledger
        self._resolve = resolve

    async def _context(self, proposal: HitlProposal) -> ProposalContext:
        result = self._resolve(proposal)
        return await result if inspect.isawaitable(result) else result

    async def defer(
        self, proposal: HitlProposal, reason: DeferReason | str
    ) -> LedgerEntry | ExistingEntry:
        """Req 14.7: a deferred proposal becomes a PINNED_UNRESOLVED entry (one per message)."""
        ctx = await self._context(proposal)
        return await self.ledger.create(
            message_id=ctx.message_id,
            proposal_id=proposal.proposal_id,
            bluf_headline=ctx.bluf_headline,
            csp_ref=ctx.csp_ref,
            defer_reason=reason,
        )

    async def decline_or_create(self, proposal: HitlProposal) -> LedgerEntry | TransitionRejected:
        """Req 14.11 / 13.17: DECLINED for an open entry, else a direct DECLINED entry."""
        if proposal.proposal_id is not None:
            open_entry = await self.ledger.find_open_by_proposal(proposal.proposal_id)
            if open_entry is not None:
                return await self.ledger.transition(open_entry.entry_id, LedgerStatus.DECLINED)
        ctx = await self._context(proposal)
        created = await self.ledger.create(
            message_id=ctx.message_id,
            proposal_id=proposal.proposal_id,
            bluf_headline=ctx.bluf_headline,
            csp_ref=ctx.csp_ref,
            defer_reason=None,
            status=LedgerStatus.DECLINED,
        )
        assert isinstance(created, LedgerEntry)
        return created

    async def resolve(self, proposal: HitlProposal) -> LedgerEntry | TransitionRejected | None:
        """Req 14.10: the proposal of an open entry was approved and executed."""
        if proposal.proposal_id is None:
            return None
        open_entry = await self.ledger.find_open_by_proposal(proposal.proposal_id)
        if open_entry is None:
            return None
        return await self.ledger.transition(open_entry.entry_id, LedgerStatus.RESOLVED)

