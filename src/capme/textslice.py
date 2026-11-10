"""Text slice wiring: ``text.input`` -> CSP_Pipeline -> ``csp.ready`` (task 16.9; Req 6.3, 22.3).

``attach_text_slice`` registers a ``TextInput`` handler on the bridge. A turn can take many
seconds, so each one runs as a background task and the socket's receive loop stays free to
handle acks and ``mode.state``. With a ``ledger`` the Mutation_Risk_Gate, the Continuity_Ledger
and the desk handlers are wired (``capme.deskhitl``); without one a proposal is not routed.
Not wired here: source stores and history across turns.
"""

from __future__ import annotations

import asyncio
import logging

from capme.bridge.events import TextInput
from capme.bridge.server import CapmeBridge, ClientConnection
from capme.csp.enrich import CspEnricher
from capme.csp.pipeline import CspPipeline
from capme.csp.sources import SourceReader, SourceRef
from capme.deskhitl import DeskHitl, attach_desk_hitl
from capme.epistemic.derivation import CallsiteEntailment, SpanEntailmentClient
from capme.ledger.ledger import ContinuityLedger
from capme.llm.provider import LLMProvider
from capme.sessions import SessionManager

log = logging.getLogger(__name__)


class NoSources:
    """A ``SourceReader`` with no sources: every cited title is unknown."""

    def resolve(self, source_title: str) -> SourceRef | None:
        return None

    def read_bytes(self, source_id: str, start: int, end: int) -> bytes:
        raise KeyError(source_id)

    def length(self, source_id: str) -> int:
        raise KeyError(source_id)


class TextSlice:
    def __init__(self, pipeline: CspPipeline, desk: DeskHitl | None = None) -> None:
        self.pipeline = pipeline
        self.desk = desk
        self._tasks: set[asyncio.Task[None]] = set()

    async def on_text(self, conn: ClientConnection, payload: TextInput) -> None:
        task = asyncio.get_running_loop().create_task(self._run(conn, payload.text))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _run(self, conn: ClientConnection, text: str) -> None:
        try:
            await self.pipeline.run_turn(conn.session_id, conn.client_id, text)
        except Exception:
            log.exception("turn failed for client %s", conn.client_id)

    async def idle(self) -> None:
        """Wait for running turns (tests and shutdown)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    async def aclose(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*list(self._tasks), return_exceptions=True)
        await self.pipeline.aclose()


def attach_text_slice(
    bridge: CapmeBridge,
    sessions: SessionManager,
    provider: LLMProvider,
    *,
    sources: SourceReader | None = None,
    entailment: SpanEntailmentClient | None = None,
    ledger: ContinuityLedger | None = None,
) -> TextSlice:
    desk = attach_desk_hitl(bridge, ledger) if ledger is not None else None
    pipeline = CspPipeline(
        provider=provider,
        bridge=bridge,
        sessions=sessions,
        sources=sources if sources is not None else NoSources(),
        enricher=CspEnricher(entailment if entailment is not None else CallsiteEntailment()),
        risk_gate=desk.gate if desk is not None else None,
        ledger=desk.gate_ledger if desk is not None else None,
        on_release=desk.on_release if desk is not None else None,
    )
    if desk is not None:
        desk.context_for = pipeline.context_for
    slice_ = TextSlice(pipeline, desk)
    bridge.register(TextInput, slice_.on_text)
    return slice_
