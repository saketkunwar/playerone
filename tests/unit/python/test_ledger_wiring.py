"""Unit tests for Continuity_Ledger bridge wiring and gate adapters (task 14.2)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest

from capme.bridge.journal import Journal
from capme.bridge.server import CapmeBridge
from capme.csp.models import HitlProposal
from capme.ledger.ledger import ContinuityLedger, LedgerEntry, LedgerStatus, TransitionRejected
from capme.ledger.wiring import GateLedger, ProposalContext, attach_ledger_to_bridge


class FakeWs:
    def __init__(self) -> None:
        self.frames: list[dict[str, Any]] = []

    async def send_text(self, data: str) -> None:
        self.frames.append(json.loads(data))

    def of(self, type_: str) -> list[dict[str, Any]]:
        return [f["payload"] for f in self.frames if f["type"] == type_]


def _proposal() -> HitlProposal:
    return HitlProposal(
        proposal_id=uuid4(), target_resource="r", target_scope="a/b",
        state_before=1, state_after=2, human_rationale="why",
    )


async def _setup(tmp_path: Path) -> tuple[ContinuityLedger, CapmeBridge, GateLedger]:
    bridge = CapmeBridge(journal=Journal(tmp_path / "j.db"))
    ledger = ContinuityLedger(tmp_path / "l3.db")
    await ledger.initialize()
    attach_ledger_to_bridge(ledger, bridge)
    ctx = ProposalContext(uuid4(), "headline", "csp:1")
    return ledger, bridge, GateLedger(ledger, lambda _p: ctx)


@pytest.mark.asyncio
async def test_update_events_go_to_desktop_only(tmp_path: Path) -> None:
    ledger, bridge, gate = await _setup(tmp_path)
    desk, phone = FakeWs(), FakeWs()
    await bridge.on_connect(desk, uuid4(), "desktop")
    await bridge.on_connect(phone, uuid4(), "android")
    result = await gate.defer(_proposal(), "APPROVAL_TIMEOUT")
    assert isinstance(result, LedgerEntry)
    assert [p["entry"]["entry_id"] for p in desk.of("ledger.update")] == [str(result.entry_id)]
    assert phone.of("ledger.update") == []
    await ledger.close()


@pytest.mark.asyncio
async def test_hydration_on_desktop_connect_in_order(tmp_path: Path) -> None:
    ledger, bridge, gate = await _setup(tmp_path)
    a = await gate.defer(_proposal(), "USER_PIN")
    # distinct message ids so both stay open
    gate2 = GateLedger(ledger, lambda _p: ProposalContext(uuid4(), "h2", "csp:2"))
    b = await gate2.defer(_proposal(), "HIGH_CRITICAL_DEFERRED")
    assert isinstance(a, LedgerEntry) and isinstance(b, LedgerEntry)
    desk, phone = FakeWs(), FakeWs()
    await bridge.on_connect(desk, uuid4(), "desktop")
    await bridge.on_connect(phone, uuid4(), "android")
    ids = [p["entry"]["entry_id"] for p in desk.of("ledger.update")]
    assert ids == [str(b.entry_id), str(a.entry_id)]
    assert phone.of("ledger.update") == []
    await ledger.close()


@pytest.mark.asyncio
async def test_write_failure_sends_notice_and_no_update(tmp_path: Path) -> None:
    ledger, bridge, gate = await _setup(tmp_path)
    desk = FakeWs()
    await bridge.on_connect(desk, uuid4(), "desktop")
    store = await ledger._db()
    await store.close()
    with pytest.raises(Exception):
        await gate.defer(_proposal(), "USER_PIN")
    assert [n["code"] for n in desk.of("notice")] == ["LEDGER_WRITE_FAILED"]
    assert desk.of("ledger.update") == []


@pytest.mark.asyncio
async def test_decline_transitions_open_entry(tmp_path: Path) -> None:
    ledger, _bridge, gate = await _setup(tmp_path)
    p = _proposal()
    opened = await gate.defer(p, "APPROVAL_TIMEOUT")
    assert isinstance(opened, LedgerEntry)
    declined = await gate.decline_or_create(p)
    assert isinstance(declined, LedgerEntry)
    assert declined.entry_id == opened.entry_id and declined.status is LedgerStatus.DECLINED
    await ledger.close()


@pytest.mark.asyncio
async def test_decline_without_entry_creates_declined(tmp_path: Path) -> None:
    ledger, _bridge, gate = await _setup(tmp_path)
    p = _proposal()
    created = await gate.decline_or_create(p)
    assert isinstance(created, LedgerEntry)
    assert created.status is LedgerStatus.DECLINED and created.resolved_at is not None
    assert created.proposal_id == p.proposal_id
    await ledger.close()


@pytest.mark.asyncio
async def test_resolve_after_execution(tmp_path: Path) -> None:
    ledger, _bridge, gate = await _setup(tmp_path)
    p = _proposal()
    assert await gate.resolve(p) is None
    await gate.defer(p, "GATE_UNAVAILABLE")
    done = await gate.resolve(p)
    assert isinstance(done, LedgerEntry) and done.status is LedgerStatus.RESOLVED
    again = await gate.resolve(p)
    assert again is None or isinstance(again, TransitionRejected)
    await ledger.close()


def test_proposal_ids_are_uuid() -> None:
    assert isinstance(_proposal().proposal_id, UUID)
