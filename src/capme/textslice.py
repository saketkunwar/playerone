"""Text slice wiring: ``text.input`` -> CSP_Pipeline -> ``csp.ready`` (task 16.9; Req 6.3, 22.3).

``attach_text_slice`` registers a ``TextInput`` handler on the bridge. A turn can take many
seconds, so each one runs as a background task and the socket's receive loop stays free to
handle acks and ``mode.state``. With a ``ledger`` the Mutation_Risk_Gate, the Continuity_Ledger
and the desk handlers are wired (``capme.deskhitl``); without one a proposal is not routed.
With a ``source_store`` the pipeline reads sources through its project-scoped view (text and
voice share the pipeline). Not wired here: history across turns.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING
from uuid import UUID

from capme.bridge.events import TextInput
from capme.bridge.server import CapmeBridge, ClientConnection
from capme.csp.enrich import CspEnricher
from capme.csp.models import CSP
from capme.csp.pipeline import CspPipeline
from capme.csp.sources import SourceReader, SourceRef
from capme.deskhitl import DeskHitl, attach_desk_hitl
from capme.epistemic.derivation import CallsiteEntailment, SpanEntailmentClient
from capme.ledger.ledger import ContinuityLedger
from capme.llm.provider import LLMProvider
from capme.sessions import SessionManager
from capme.sources.store import LocalFileSourceStore

if TYPE_CHECKING:
    from capme.voicewiring import VoiceTurns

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
        self._session_of: dict[asyncio.Task[None], UUID] = {}

    async def on_text(self, conn: ClientConnection, payload: TextInput) -> None:
        task = asyncio.get_running_loop().create_task(self._run(conn, payload.text))
        self._tasks.add(task)
        self._session_of[task] = conn.session_id

        def done(finished: asyncio.Task[None]) -> None:
            self._tasks.discard(finished)
            self._session_of.pop(finished, None)

        task.add_done_callback(done)

    async def cancel_turns(self, session_id: UUID) -> int:
        """Cancel the turns still running for ``session_id`` (Req 4.6). Returns how many."""
        victims = [t for t, sid in self._session_of.items() if sid == session_id and not t.done()]
        for task in victims:
            task.cancel()
        await asyncio.gather(*victims, return_exceptions=True)
        return len(victims)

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
    source_store: LocalFileSourceStore | None = None,
    entailment: SpanEntailmentClient | None = None,
    ledger: ContinuityLedger | None = None,
    voice: VoiceTurns | None = None,
) -> TextSlice:
    desk = attach_desk_hitl(bridge, ledger) if ledger is not None else None
    on_release: Callable[[CSP, UUID], Awaitable[None]] | None = desk.on_release if desk is not None else None
    if voice is not None:
        on_release = voice.chain_release(on_release)
    # The project-scoped view serves the text path and, through the shared pipeline, the voice path.
    if sources is None and source_store is not None:
        sources = source_store.view
    pipeline = CspPipeline(
        provider=provider,
        bridge=bridge,
        sessions=sessions,
        sources=sources if sources is not None else NoSources(),
        source_table=source_store.view.table if source_store is not None else (lambda: ()),
        enricher=CspEnricher(entailment if entailment is not None else CallsiteEntailment()),
        risk_gate=desk.gate if desk is not None else None,
        ledger=desk.gate_ledger if desk is not None else None,
        on_release=on_release,
        say=voice.say_pinned if voice is not None else None,
    )
    if desk is not None:
        desk.context_for = pipeline.context_for
    slice_ = TextSlice(pipeline, desk)
    if voice is not None:
        voice.bind(slice_, desk)
    bridge.register(TextInput, slice_.on_text)
    return slice_
