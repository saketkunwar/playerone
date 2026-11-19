"""Mutation_Risk_Gate: pure routing plus answer handling (design component 12; Req 13.6-13.19).

``route`` is a pure function of the proposal, its classification and the origin Render_Cell. It
takes no affect, urgency or mood input (Req 13.5, 16.15) and makes no model call (Req 13.6).
"""

from __future__ import annotations

import inspect
import logging
from enum import StrEnum
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict

from capme.csp.models import HitlProposal, RenderCell, RiskTier, Surface
from capme.hitl.risk import RiskClassification

_log = logging.getLogger(__name__)

HIGH_CRITICAL_CONFIRMATION_STEP = 2
APPROVAL_TIMEOUT_S = 60

_HEADS_DOWN_CELLS = frozenset(
    {
        RenderCell.KINETIC_MOBILE,
        RenderCell.KINETIC_DESKTOP,
        RenderCell.GLANCEABLE_MOBILE,
        RenderCell.GLANCEABLE_DESKTOP,
    }
)
_NO_VISUAL_CELLS = frozenset({RenderCell.KINETIC_MOBILE, RenderCell.KINETIC_DESKTOP})


class DeferReason(StrEnum):
    USER_PIN = "USER_PIN"
    HIGH_CRITICAL_DEFERRED = "HIGH_CRITICAL_DEFERRED"
    APPROVAL_TIMEOUT = "APPROVAL_TIMEOUT"
    GATE_UNAVAILABLE = "GATE_UNAVAILABLE"
    CALIBRATION_QUESTION = "CALIBRATION_QUESTION"
    UNGATED_ACTION = "UNGATED_ACTION"


class ProposalStatus(StrEnum):
    AWAITING = "AWAITING"
    DEFERRED = "DEFERRED"
    EXECUTING = "EXECUTING"
    EXECUTED = "EXECUTED"
    DECLINED = "DECLINED"


_DECIDED = frozenset({"EXECUTING", "EXECUTED", "DECLINED"})
_OPEN = (ProposalStatus.AWAITING, ProposalStatus.DEFERRED)

_SURFACES: dict[RiskTier, list[Surface]] = {
    RiskTier.HIGH_CRITICAL: [Surface.DESKTOP_DIFF],
    RiskTier.MEDIUM: [Surface.VOICE, Surface.TAP, Surface.DESKTOP_DIFF],
    RiskTier.LOW: [Surface.VOICE, Surface.TAP, Surface.DESKTOP_DIFF],
    RiskTier.NONE: [],
}


class RouteDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["EXECUTE_NOW", "REQUEST_APPROVAL", "DEFER"]
    allowed_surfaces: list[Surface]
    defer_reason: DeferReason | None
    double_confirm_on_voice: bool
    speak: str | None


def route(p: HitlProposal, c: RiskClassification, origin_cell: RenderCell) -> RouteDecision:
    tier = RiskTier(c.risk_tier)
    surfaces = list(_SURFACES[tier])  # Req 13.7
    if tier == RiskTier.NONE:
        return RouteDecision(
            action="EXECUTE_NOW",
            allowed_surfaces=surfaces,
            defer_reason=None,
            double_confirm_on_voice=False,
            speak=None,
        )  # Req 13.15
    if tier == RiskTier.HIGH_CRITICAL and origin_cell in _HEADS_DOWN_CELLS:
        return RouteDecision(
            action="DEFER",
            allowed_surfaces=surfaces,
            defer_reason=DeferReason.HIGH_CRITICAL_DEFERRED,
            double_confirm_on_voice=False,
            speak="Pinned for desk — high-risk change queued",
        )  # Req 13.8
    return RouteDecision(
        action="REQUEST_APPROVAL",
        allowed_surfaces=surfaces,
        defer_reason=None,
        double_confirm_on_voice=tier == RiskTier.MEDIUM,
        speak=None,
    )


def renders_visual(cell: RenderCell) -> bool:
    return cell not in _NO_VISUAL_CELLS


class _Executor(Protocol):
    def execute(self, p: HitlProposal) -> Any: ...


async def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


def _name(value: Any) -> str:
    return str(getattr(value, "value", value))


class MutationRiskGate:
    """Handles ``hitl.answer`` events for proposals held in ``proposals`` (Req 13.9-13.18).

    ``proposals`` maps ``proposal_id`` to a record with ``proposal``, ``classification``,
    ``allowed_surfaces`` and ``status``. ``notice(code, text)`` sends a notice to the client.
    ``ledger`` provides ``decline_or_create(proposal)`` and ``defer(proposal, reason)``.
    """

    def __init__(self, proposals: Any, ledger: Any, executor: _Executor, notice: Any) -> None:
        self.proposals = proposals
        self.ledger = ledger
        self.executor = executor
        self.notice = notice
        #: ``VoiceConfirmations`` when a client can take the read-back; None keeps MEDIUM by voice rejected.
        self.voice_confirmations: Any = None

    async def _notice(self, code: str, text: str) -> None:
        await _maybe_await(self.notice(code, text))

    async def _cas(
        self, record: Any, new: ProposalStatus, allowed: tuple[ProposalStatus, ...]
    ) -> bool:
        if _name(record.status) not in {_name(s) for s in allowed}:
            return False
        cas = getattr(self.proposals, "cas", None)
        if cas is not None and not await _maybe_await(cas(record, allowed, new)):
            return False
        record.status = new
        return True

    async def _already_decided(self) -> None:
        await self._notice("HITL_ALREADY_DECIDED", "This proposal is already decided.")

    async def _reject(self, record: Any, *, keep_deferred: bool) -> None:
        _log.info("approval %s refused (tier %s)", str(record.proposal.proposal_id)[:8], self._tier(record).name)
        await self._notice("HITL_APPROVAL_REJECTED", "The approval was rejected.")
        if keep_deferred:
            await _maybe_await(
                self.ledger.defer(record.proposal, DeferReason.HIGH_CRITICAL_DEFERRED)
            )

    async def _execute(self, record: Any) -> None:
        _log.info("approval %s executes", str(record.proposal.proposal_id)[:8])
        self._forget_confirmation(record)
        if not await self._cas(record, ProposalStatus.EXECUTING, _OPEN):
            await self._already_decided()  # lost the race (Req 13.18)
            return
        try:
            await _maybe_await(self.executor.execute(record.proposal))
        except BaseException:
            record.status = ProposalStatus.DEFERRED
            raise
        record.status = ProposalStatus.EXECUTED

    def _tier(self, record: Any) -> RiskTier:
        tier = record.classification.risk_tier
        return RiskTier[tier] if isinstance(tier, str) else RiskTier(tier)

    async def on_answer(self, a: Any, conn: Any) -> None:
        _log.info(
            "hitl.answer for %s: %s by %s from a %s client",
            str(a.proposal_id)[:8], _name(a.decision), _name(a.surface), getattr(conn, "client_type", "?"),
        )
        record = self.proposals.get(a.proposal_id)
        if record is None:
            record = self.proposals.get(str(a.proposal_id))
        if record is None:
            return
        if _name(record.status) in _DECIDED:
            await self._already_decided()  # Req 13.18
            return
        if _name(a.decision) == "DECLINE":  # Req 13.17
            self._forget_confirmation(record)
            if await self._cas(record, ProposalStatus.DECLINED, _OPEN):
                await _maybe_await(self.ledger.decline_or_create(record.proposal))
            else:
                await self._already_decided()
            return

        tier = self._tier(record)
        high = tier == RiskTier.HIGH_CRITICAL
        surface = a.surface
        voice_from_client = (
            _name(surface) == Surface.VOICE.value
            and _name(getattr(a, "origin", None)) != "INTERNAL_VOICE"
        )
        if voice_from_client or surface not in record.allowed_surfaces:
            await self._reject(record, keep_deferred=high)
            return
        if high:
            ok = (
                _name(surface) == Surface.DESKTOP_DIFF.value
                and getattr(conn, "client_type", None) == "desktop"
                and getattr(conn, "render_cell", None) == RenderCell.DEEP_AUDIT_DESKTOP
                and getattr(a, "confirmation_step", None) == HIGH_CRITICAL_CONFIRMATION_STEP
            )
            if not ok:
                await self._reject(record, keep_deferred=True)  # Req 13.9
                return
            await self._execute(record)  # Req 13.10
        elif _name(surface) in {Surface.TAP.value, Surface.DESKTOP_DIFF.value}:
            cell = getattr(conn, "render_cell", RenderCell.KINETIC_MOBILE)
            if renders_visual(cell):
                await self._execute(record)  # Req 13.14
            else:
                await self._reject(record, keep_deferred=False)
        elif tier == RiskTier.LOW:
            await self._execute(record)  # Req 13.13
        elif self.voice_confirmations is not None and self.voice_confirmations.has(record.proposal.proposal_id):
            # MEDIUM by VOICE: the Double_Confirmation_Dialogue (Req 13.11). Only the second yes executes.
            if await self.voice_confirmations.approve(record.proposal.proposal_id):
                await self._execute(record)
        else:
            # MEDIUM by VOICE without a dialogue: an approval without it is rejected.
            await self._reject(record, keep_deferred=False)

    def _forget_confirmation(self, record: Any) -> None:
        if self.voice_confirmations is not None:
            self.voice_confirmations.forget(record.proposal.proposal_id)

    async def on_deadline(self, proposal_id: Any) -> None:
        """No answer within 60 s: defer with APPROVAL_TIMEOUT, no mutation (Req 13.16)."""
        record = self.proposals.get(proposal_id)
        if record is None or _name(record.status) != ProposalStatus.AWAITING.value:
            return
        self._forget_confirmation(record)
        if await self._cas(record, ProposalStatus.DEFERRED, (ProposalStatus.AWAITING,)):
            await _maybe_await(self.ledger.defer(record.proposal, DeferReason.APPROVAL_TIMEOUT))
