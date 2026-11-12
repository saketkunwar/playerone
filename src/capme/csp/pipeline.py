"""CSP_Pipeline orchestration (design component 2, "Turn algorithm"; Req 2.5-2.15, 6.3, 12.9, 13).

One user turn: a ``message_id`` assigned up front and shared by every attempt (D-2), a
streamed completion scanned field by field, a draft ``earcon.cue`` as soon as the first cue
closes, up to 2 retries, then enrichment and release. A failed turn ends as a SYSTEM_ERROR CSP
(validation failures) or a ``notice`` LLM_UNAVAILABLE (provider failures).

Not in this module: L3/L4 persistence and PKM changes (the ``persist`` hook of the enricher),
speech and the KineticRenderer (the ``on_release`` and ``say`` hooks), and the Double
Confirmation Dialogue.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, MutableMapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol
from uuid import UUID, uuid4

from pydantic import BaseModel

from capme.bridge.events import EarconCue, HitlRequest, Notice
from capme.bridge.mode_detector import render_cell_for
from capme.csp.enrich import CspEnricher
from capme.csp.errors import ValidationFailure
from capme.csp.headline import headline_ceiling
from capme.csp.models import CSP, AffectEstimate, Earcon, RenderCell, SystemErrorKind
from capme.csp.prompts import SourceSegment, build_system_prompt
from capme.csp.sources import SourceReader
from capme.csp.stream_scanner import CspStreamScanner
from capme.csp.validator import make_system_error, validate_csp, validate_field
from capme.hitl.gate import DeferReason, MutationRiskGate, ProposalStatus, route
from capme.hitl.risk import RiskClassification
from capme.ledger.wiring import ProposalContext
from capme.llm.provider import ChatMessage, LLMProvider, LLMProviderError, LLMRequest

_log = logging.getLogger("capme.csp.pipeline")

MAX_RETRIES = 2
TOKEN_TIMEOUT_S = 30.0
APPROVAL_TIMEOUT_S = 60.0

LLM_UNAVAILABLE = "LLM_UNAVAILABLE"
PLAIN_RESPONSE = "PLAIN_RESPONSE"


class PipelineBridge(Protocol):
    """The part of ``CapmeBridge`` the pipeline uses."""

    async def send_csp_ready(self, session_id: UUID, csp: CSP) -> bool: ...

    async def broadcast(self, session_id: UUID, type: str, payload: BaseModel) -> None: ...

    def connection(self, client_id: UUID) -> Any: ...


class SessionFlags(Protocol):
    def csp_enabled(self, session_id: UUID) -> bool: ...


class TokenTimeout(Exception):
    """No token within the allowed time (Req 2.11)."""


class _Invalid(Exception):
    def __init__(self, failure: ValidationFailure) -> None:
        super().__init__(failure.reason)
        self.failure = failure


@dataclass
class ProposalRecord:
    """What ``MutationRiskGate`` keeps per proposal."""

    proposal: Any
    classification: RiskClassification
    allowed_surfaces: list[Any]
    status: ProposalStatus = ProposalStatus.AWAITING
    agent_session_id: str | None = None  # set for agent proposals (message_id is then null)


@dataclass
class _Failure:
    llm: bool
    reason: str
    kind: SystemErrorKind = SystemErrorKind.PARSE_FAILURE
    retryable: bool = True
    retry_after: float | None = None
    code: str | None = None


@dataclass
class _Turn:
    message_id: UUID
    session_id: UUID
    draft_cue: Earcon | None = None
    last: _Failure | None = field(default=None)


async def with_token_timeout(
    stream: AsyncIterator[str], *, first_s: float, gap_s: float
) -> AsyncIterator[str]:
    """Pass deltas through; raise ``TokenTimeout`` if one is late (Req 2.11)."""
    limit = first_s
    try:
        while True:
            try:
                delta = await asyncio.wait_for(stream.__anext__(), timeout=limit)
            except StopAsyncIteration:
                return
            except TimeoutError:
                raise TokenTimeout(f"no token within {limit:g} s") from None
            limit = gap_s
            yield delta
    finally:
        aclose = getattr(stream, "aclose", None)
        if aclose is not None:
            await aclose()


class CspPipeline:
    def __init__(
        self,
        *,
        provider: LLMProvider,
        bridge: PipelineBridge,
        sessions: SessionFlags,
        sources: SourceReader,
        enricher: CspEnricher,
        max_tokens: int = 4096,
        risk_gate: MutationRiskGate | None = None,
        ledger: Any = None,
        affect_of: Callable[[UUID], AffectEstimate | None] = lambda _session: None,
        source_table: Callable[[], Sequence[SourceSegment]] = lambda: (),
        concepts_in: Callable[[str], Sequence[str]] = lambda _text: (),
        on_release: Callable[[CSP, UUID], Awaitable[None]] | None = None,
        say: Callable[[str], Awaitable[None]] | None = None,
        token_timeout_s: float = TOKEN_TIMEOUT_S,
        approval_timeout_s: float = APPROVAL_TIMEOUT_S,
    ) -> None:
        self._provider = provider
        self._bridge = bridge
        self._sessions = sessions
        self._sources = sources
        self._enricher = enricher
        self._max_tokens = max_tokens
        self._gate = risk_gate
        self._ledger = ledger
        self._affect_of = affect_of
        self._source_table = source_table
        self._concepts_in = concepts_in
        self._on_release = on_release
        self._say = say
        self._token_timeout_s = token_timeout_s
        self._approval_timeout_s = approval_timeout_s
        self._contexts: dict[UUID, ProposalContext] = {}
        self._deadlines: set[asyncio.Task[None]] = set()

    # --- public ---------------------------------------------------------------------------

    def context_for(self, proposal: Any) -> ProposalContext:
        """``ContextResolver`` for ``GateLedger``: which CSP a proposal belongs to (Req 14.7)."""
        return self._contexts[proposal.proposal_id]

    async def aclose(self) -> None:
        for task in list(self._deadlines):
            task.cancel()
        await asyncio.gather(*self._deadlines, return_exceptions=True)

    async def run_turn(
        self,
        session_id: UUID,
        origin_client_id: UUID,
        text: str,
        *,
        history: Sequence[ChatMessage] = (),
    ) -> None:
        turn = _Turn(message_id=uuid4(), session_id=session_id)  # D-2
        messages = [*history, ChatMessage(role="user", content=text)]
        if not self._sessions.csp_enabled(session_id):  # Req 2.13-2.15
            await self._plain_response(turn, messages)
            return

        concepts = list(self._concepts_in(text))
        for attempt in range(MAX_RETRIES + 1):  # one try and two retries (Req 2.9)
            csp = await self._attempt(turn, messages, concepts, attempt)
            if csp is None:
                last_failure = turn.last
                if last_failure is not None and last_failure.llm:
                    if not last_failure.retryable:  # e.g. LLM_AUTH_FAILED (Req 5.8)
                        await self._notice(session_id, last_failure.code or LLM_UNAVAILABLE, "")
                        return
                    if last_failure.retry_after and attempt < MAX_RETRIES:  # Req 5.9
                        await asyncio.sleep(last_failure.retry_after)
                continue
            csp, classification = await self._enricher.enrich(csp)
            await self._release(turn, csp)
            if csp.hitl_proposal is not None and classification is not None:
                await self._dispatch(turn, origin_client_id, csp, classification)
            return

        last = turn.last
        assert last is not None
        if last.llm:  # Req 2.11
            await self._notice(session_id, LLM_UNAVAILABLE, "")
            return
        error = make_system_error(last.kind, last.reason)  # Req 2.10
        await self._release(turn, error.model_copy(update={"message_id": turn.message_id}))

    # --- one attempt ----------------------------------------------------------------------

    async def _attempt(
        self, turn: _Turn, messages: list[ChatMessage], concepts: list[str], attempt: int
    ) -> CSP | None:
        ceiling = headline_ceiling(self._affect_of(turn.session_id))
        request = LLMRequest(
            system=build_system_prompt(
                message_id=turn.message_id,
                headline_ceiling=ceiling,
                sources=self._source_table(),
                concepts_to_define=concepts,
                retry_reason=turn.last.reason if turn.last else None,
            ),
            messages=messages,
            max_tokens=self._max_tokens,
            request_id=uuid4(),
        )
        scanner = CspStreamScanner()
        chunks: list[str] = []
        try:
            stream = with_token_timeout(
                self._provider.stream(request),
                first_s=self._token_timeout_s,
                gap_s=self._token_timeout_s,
            )
            async for delta in stream:
                chunks.append(delta)
                for event in scanner.feed(delta):
                    await self._on_scan_event(turn, event.kind, event.key, event.raw)
            for event in scanner.finish():
                await self._on_scan_event(turn, event.kind, event.key, event.raw)
            result = validate_csp(
                "".join(chunks),
                expected_message_id=turn.message_id,
                headline_ceiling=ceiling,
                sources=self._sources,
            )
            if isinstance(result, ValidationFailure):
                raise _Invalid(result)
        except (LLMProviderError, TokenTimeout) as exc:
            turn.last = _Failure(
                llm=True,
                reason=str(exc),
                retryable=getattr(exc, "retryable", True),
                retry_after=getattr(exc, "retry_after", None),
                code=getattr(exc, "code", None),
            )
            self._log_failure(turn, turn.last.reason, attempt)
            return None
        except _Invalid as exc:
            turn.last = _Failure(llm=False, reason=exc.failure.reason, kind=exc.failure.kind)
            self._log_failure(turn, exc.failure.reason, attempt)  # Req 2.12
            return None
        return result

    async def _on_scan_event(
        self, turn: _Turn, kind: str, key: str | None, raw: str | None
    ) -> None:
        if kind == "DRAFT_EARCON" and raw is not None:
            cue = Earcon[raw]
            turn.draft_cue = cue
            await self._bridge.broadcast(
                turn.session_id, "earcon.cue", EarconCue(message_id=turn.message_id, cue=cue)
            )
        elif kind == "FIELD_COMPLETE" and key is not None and raw is not None:
            failure = validate_field(key, raw)  # Req 2.5
            if failure is not None:
                raise _Invalid(failure)
        elif kind == "SCAN_ERROR":
            raise _Invalid(
                ValidationFailure(
                    kind=SystemErrorKind.PARSE_FAILURE, reason="malformed JSON stream", step=1
                )
            )

    def _log_failure(self, turn: _Turn, reason: str, retry_count: int) -> None:
        _log.warning(
            "csp attempt failed message_id=%s retry=%d reason=%s", turn.message_id, retry_count, reason
        )

    # --- release --------------------------------------------------------------------------

    async def _release(self, turn: _Turn, csp: CSP) -> None:
        if csp.system_error is None:
            cue = csp.epistemic_summary.earcon_cue
            if cue is not None and cue != turn.draft_cue:  # Req 2.7, 2.8
                await self._bridge.broadcast(
                    turn.session_id, "earcon.cue", EarconCue(message_id=turn.message_id, cue=cue)
                )
        await self._bridge.send_csp_ready(turn.session_id, csp)  # carries render_cell (Req 6.3)
        if self._on_release is not None:
            await self._on_release(csp, turn.session_id)

    async def _plain_response(self, turn: _Turn, messages: list[ChatMessage]) -> None:
        request = LLMRequest(
            system="Answer plainly.",
            messages=messages,
            max_tokens=self._max_tokens,
            request_id=uuid4(),
        )
        try:
            reply = await self._provider.complete_text(request)
        except LLMProviderError:
            await self._notice(turn.session_id, LLM_UNAVAILABLE, "")
            return
        await self._notice(turn.session_id, PLAIN_RESPONSE, reply)

    async def _notice(self, session_id: UUID, code: str, text: str) -> None:
        await self._bridge.broadcast(session_id, "notice", Notice(code=code, text=text))

    # --- HITL proposal (Req 13.1, 13.19, 14.7) ----------------------------------------------

    async def _dispatch(
        self, turn: _Turn, origin_client_id: UUID, csp: CSP, classification: RiskClassification
    ) -> None:
        proposal = csp.hitl_proposal
        assert proposal is not None and proposal.proposal_id is not None
        self._contexts[proposal.proposal_id] = ProposalContext(
            message_id=turn.message_id,
            bluf_headline=csp.spoken_projection.bluf_headline,
            csp_ref=str(turn.message_id),
        )
        try:
            if self._gate is None:
                raise RuntimeError("Mutation_Risk_Gate is not configured")
            conn = self._bridge.connection(origin_client_id)
            cell: RenderCell = render_cell_for(conn.cognitive_mode, conn.device_class)
            decision = route(proposal, classification, cell)
            if decision.action == "EXECUTE_NOW":  # Req 13.15
                await self._gate.executor.execute(proposal)
            elif decision.action == "DEFER":  # Req 13.8
                assert decision.defer_reason is not None
                await self._defer(proposal, decision.defer_reason)
                if decision.speak and self._say is not None:
                    await self._say(decision.speak)
            else:
                self._gate.proposals[proposal.proposal_id] = ProposalRecord(
                    proposal=proposal,
                    classification=classification,
                    allowed_surfaces=list(decision.allowed_surfaces),
                )
                await self._bridge.broadcast(
                    turn.session_id,
                    "hitl.request",
                    HitlRequest(
                        proposal_id=proposal.proposal_id,
                        message_id=turn.message_id,
                        risk_tier=classification.risk_tier,
                        reversible=classification.reversible,
                        summary=proposal.human_rationale,
                        allowed_surfaces=list(decision.allowed_surfaces),
                    ),
                )
                self._start_deadline(proposal.proposal_id)
        except Exception:  # noqa: BLE001 - an unavailable gate executes nothing (Req 13.19)
            _log.warning("risk gate unavailable for message_id=%s", turn.message_id, exc_info=True)
            await self._defer(proposal, DeferReason.GATE_UNAVAILABLE)

    async def _defer(self, proposal: Any, reason: DeferReason) -> None:
        if self._ledger is not None:
            await self._ledger.defer(proposal, reason)

    def _start_deadline(self, proposal_id: UUID) -> None:
        async def expire() -> None:
            await asyncio.sleep(self._approval_timeout_s)  # Req 13.16
            assert self._gate is not None
            await self._gate.on_deadline(proposal_id)

        task = asyncio.get_running_loop().create_task(expire())
        self._deadlines.add(task)
        task.add_done_callback(self._deadlines.discard)


ProposalStore = MutableMapping[UUID, ProposalRecord]
