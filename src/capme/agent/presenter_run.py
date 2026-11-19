"""Presenter runner (Wave 4 wiring; Req 8.3, 8.4, 8.6, 20.5; design A11).

After a turn's Turn_Facts exist, ``PresenterRunner.run`` calls ``run_presenter`` with the Project's
presenter setting. ``generate`` drives a ``CspPipeline`` (the engine validation path) whose
enricher is the engine enricher wrapped in ``FactCheckEnricher``. The released CSP goes to the
connected clients as ``csp.ready``; a SYSTEM_ERROR CSP is captured but not sent, so no Presenter
claim reaches a client (Req 8.6). The only model call is the configured ``LLMProvider``, inside
the pipeline.

OPEN POINT: ``presenter: on_demand`` is not wired; the setting is always ``always``.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any, cast
from uuid import UUID

from pydantic import BaseModel

from capme.agent.budget import BudgetGuard
from capme.agent.facts import TurnFacts, facts_title, render_facts_text
from capme.agent.presenter import (
    FactCheckEnricher,
    PresenterSegment,
    PresenterStatus,
    agent_summary_prompt_section,
    build_segments,
    run_presenter,
)
from capme.bridge.mode_detector import render_cell_for
from capme.bridge.server import CapmeBridge, ClientConnection
from capme.csp.enrich import CspEnricher
from capme.csp.models import CSP
from capme.csp.pipeline import CspPipeline
from capme.epistemic.derivation import CallsiteEntailment
from capme.llm.provider import LLMProvider
from capme.memory.l3 import L3Store
from capme.sources.store import LocalFileSourceStore

log = logging.getLogger(__name__)

SETTING = "always"

#: ``(csp, engine session id, origin Render_Cell)``: keeps the released CSP (Req 17.1, 17.5).
StoreCsp = Callable[[CSP, str, str], Awaitable[None]]


def store_released_csp(l3: L3Store) -> StoreCsp:
    """Write a released Presenter CSP to ``csp_history``, so the Audit_Bundle export finds it."""

    async def store(csp: CSP, session_id: str, origin_render_cell: str) -> None:
        await l3.execute(
            "INSERT OR REPLACE INTO csp_history"
            " (message_id, session_id, created_at, turn_text, csp_json, origin_render_cell)"
            " VALUES (?,?,?,?,?,?)",
            (str(csp.message_id), session_id, int(time.time() * 1000), None, csp.model_dump_json(), origin_render_cell),
        )

    return store


class _AlwaysOn:
    def csp_enabled(self, session_id: UUID) -> bool:
        return True


class _CaptureBridge:
    """``PipelineBridge`` that keeps the CSP and forwards it unless it is a SYSTEM_ERROR."""

    def __init__(self, bridge: CapmeBridge) -> None:
        self._bridge = bridge
        self.csp: CSP | None = None

    async def send_csp_ready(self, session_id: UUID, csp: CSP) -> bool:
        self.csp = csp
        if csp.system_error is not None:
            return False
        return await self._bridge.send_csp_ready(session_id, csp)

    async def broadcast(self, session_id: UUID, type: str, payload: BaseModel) -> None:
        await self._bridge.broadcast(session_id, type, payload)

    def connection(self, client_id: UUID) -> Any:
        return self._bridge.connection(client_id)


class PresenterRunner:
    def __init__(
        self,
        *,
        provider: LLMProvider,
        bridge: CapmeBridge,
        sources_for: Callable[[Any], LocalFileSourceStore],
        budget: BudgetGuard | None = None,
        setting: str = SETTING,
        on_latency: Callable[[str, int, int], Awaitable[None]] | None = None,
        store_csp: StoreCsp | None = None,
    ) -> None:
        self._store_csp = store_csp
        self._on_latency = on_latency  # (agent_session_id, turn_index, ms): Req 22.1
        self._provider = provider
        self._bridge = bridge
        self._sources_for = sources_for
        self._budget = budget
        self._setting = setting

    def _origin(self) -> ClientConnection | None:
        conns = self._bridge.connections()
        desktops = [c for c in conns if c.client_type == "desktop"]
        if desktops:
            return desktops[0]
        return conns[0] if conns else None

    async def run(
        self,
        *,
        project: Any,
        agent_session_id: str,
        turn_index: int,
        facts: TurnFacts,
        message_lines: list[str],
        question: str | None = None,
    ) -> tuple[PresenterStatus, str | None]:
        """Returns ``(status, message_id)``; the id is set only for RELEASED."""
        origin = self._origin()
        if origin is None:
            return PresenterStatus.SKIPPED, None  # nobody to show it to
        store = self._sources_for(project)
        capture = _CaptureBridge(self._bridge)
        blocked = self._budget is not None and self._budget.exhausted(project, "presenter")

        async def generate() -> CSP | None:
            await store.load_titles()
            pipeline = CspPipeline(
                provider=self._provider,
                bridge=capture,
                sessions=self._bridge.sessions if self._bridge.sessions is not None else _AlwaysOn(),
                sources=store.view,
                source_table=store.view.table,
                enricher=cast(CspEnricher, FactCheckEnricher(CspEnricher(CallsiteEntailment()), facts)),
            )
            title = facts_title(agent_session_id, turn_index)
            # The agent's own words, as a clean text source: spans cite this text, not the raw event log.
            answer_title = f"answer/{agent_session_id}/{turn_index}"
            answer_text = "\n".join(message_lines).strip()
            answer_segments: list[PresenterSegment] = []
            if answer_text:
                await store.register(answer_title, answer_text, kind="TEXT")
                await store.load_titles()
                answer_segments = [PresenterSegment(answer_title, answer_text)]
            segments = build_segments(
                facts=[PresenterSegment(title, render_facts_text(facts))],
                workdiff_headers=[],
                message_lines=[],
                turn_title=answer_title,
                spans=answer_segments,
            )
            try:
                await pipeline.run_turn(
                    origin.session_id, origin.client_id, agent_summary_prompt_section(segments, question=question)
                )
            finally:
                await pipeline.aclose()
            return capture.csp

        async def cite(csp: CSP) -> None:
            ids: set[str] = set()
            for span in csp.provenance_ledger:
                record = await store.resolve(span.source_title)
                if record is not None:
                    ids.add(record.source_id)
            await store.cite(str(csp.message_id), sorted(ids))
            if self._store_csp is not None:
                cell = render_cell_for(origin.cognitive_mode, origin.device_class).value
                try:
                    await self._store_csp(csp, str(origin.session_id), cell)
                except Exception:
                    log.exception("could not store the released CSP of %s turn %s", agent_session_id, turn_index)

        started = time.monotonic()
        try:
            status, csp = await run_presenter(
                setting=self._setting,
                stop_reason=facts.stop_reason,
                requested=False,
                budget_blocked=blocked,
                generate=generate,
                cite=cite,
            )
        except Exception:
            log.exception("presenter failed for %s turn %s", agent_session_id, turn_index)
            return PresenterStatus.FAILED, None
        if self._on_latency is not None and status is PresenterStatus.RELEASED:
            try:
                await self._on_latency(agent_session_id, turn_index, int((time.monotonic() - started) * 1000))
            except Exception:
                log.exception("could not store the presenter latency of %s turn %s", agent_session_id, turn_index)
        return status, (str(csp.message_id) if csp is not None else None)
