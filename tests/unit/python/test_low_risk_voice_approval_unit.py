"""Req 13.13: a LOW HITL_Proposal executes on a single verbal approve (task 20.2).

The approve comes from the Voice_Intent_Resolver as a ``VoiceAnswer`` (surface VOICE, origin
INTERNAL_VOICE). For contrast: a MEDIUM proposal needs the Double_Confirmation_Dialogue
(Req 13.11), and a VOICE answer sent by a client is never accepted.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from capme.csp.models import RenderCell
from capme.hitl.gate import MutationRiskGate
from capme.voice.intent import VoiceAnswer


class Executor:
    def __init__(self) -> None:
        self.calls: list[Any] = []

    async def execute(self, proposal: Any) -> None:
        self.calls.append(proposal)


class Ledger:
    async def defer(self, *_a: Any) -> None:
        return None

    async def decline_or_create(self, *_a: Any) -> None:
        return None


def _run(tier: str, answer: Any) -> tuple[Executor, list[str], Any]:
    pid = uuid4()
    record = SimpleNamespace(
        proposal_id=pid,
        proposal=SimpleNamespace(proposal_id=pid),
        classification=SimpleNamespace(risk_tier=tier, reversible=1.0),
        allowed_surfaces=["VOICE", "TAP", "DESKTOP_DIFF"],
        status="AWAITING",
    )
    executor, notices = Executor(), []

    async def notice(code: str, _text: str) -> None:
        notices.append(code)

    gate = MutationRiskGate({pid: record}, Ledger(), executor, notice)
    conn = SimpleNamespace(client_type="android", render_cell=RenderCell.KINETIC_MOBILE)
    asyncio.run(gate.on_answer(answer(pid), conn))
    return executor, notices, record


def test_low_proposal_executes_once_on_a_single_verbal_approve() -> None:
    executor, notices, record = _run("LOW", lambda pid: VoiceAnswer(proposal_id=pid, decision="APPROVE"))
    assert len(executor.calls) == 1 and str(record.status).endswith("EXECUTED") and notices == []


def test_medium_proposal_does_not_execute_on_a_single_verbal_approve() -> None:  # Req 13.11
    executor, notices, _ = _run("MEDIUM", lambda pid: VoiceAnswer(proposal_id=pid, decision="APPROVE"))
    assert executor.calls == [] and notices == ["HITL_APPROVAL_REJECTED"]


def test_low_proposal_rejects_a_client_sent_voice_answer() -> None:
    def client_voice(pid: Any) -> Any:
        return SimpleNamespace(proposal_id=pid, decision="APPROVE", surface="VOICE",
                               origin=None, confirmation_step=1)

    executor, notices, _ = _run("LOW", client_voice)
    assert executor.calls == [] and notices == ["HITL_APPROVAL_REJECTED"]
