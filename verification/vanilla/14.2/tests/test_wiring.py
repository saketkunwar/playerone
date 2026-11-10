"""Vanilla tests for the ledger bridge wiring and GateLedger adapter (Req 14.4, 14.7, 14.10, 14.11, 14.15, 14.16)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from conftest import new_ledger, pin, raw_sql, run

from capme.bridge.journal import Journal
from capme.bridge.server import CapmeBridge
from capme.csp.models import HitlProposal
from capme.ledger.ledger import (
    ContinuityLedger,
    DeferReason,
    ExistingEntry,
    LedgerEntry,
    LedgerStatus,
    LedgerWriteFailed,
    TransitionRejected,
)
from capme.ledger.wiring import GateLedger, ProposalContext, attach_ledger_to_bridge


class FakeWs:
    def __init__(self) -> None:
        self.frames: list[dict[str, Any]] = []

    async def send_text(self, data: str) -> None:
        self.frames.append(json.loads(data))

    def of_type(self, type_: str) -> list[dict[str, Any]]:
        return [f for f in self.frames if f["type"] == type_]


async def make(tmp_path: Path) -> tuple[ContinuityLedger, CapmeBridge, Journal]:
    journal = Journal(tmp_path / "journal.db")
    bridge = CapmeBridge(journal=journal)
    ledger = new_ledger(tmp_path)
    attach_ledger_to_bridge(ledger, bridge)
    return ledger, bridge, journal


def proposal(pid: UUID | None = None) -> HitlProposal:
    return HitlProposal(
        proposal_id=pid or uuid4(),
        target_resource="repo",
        target_scope="repo/main",
        state_before={"a": 1},
        state_after={"a": 2},
        human_rationale="because",
    )


# --------------------------------------------------------------------------- ledger.update (14.16)


def test_creation_sends_ledger_update_to_desktop(tmp_path: Path) -> None:
    async def go() -> None:
        ledger, bridge, journal = await make(tmp_path)
        ws = FakeWs()
        await bridge.on_connect(ws, uuid4(), "desktop")
        entry = await pin(ledger)
        updates = ws.of_type("ledger.update")
        assert len(updates) == 1
        assert updates[0]["payload"]["entry"] == entry.to_wire()
        await ledger.close()
        await journal.close()

    run(go())


def test_status_change_sends_ledger_update(tmp_path: Path) -> None:
    async def go() -> None:
        ledger, bridge, journal = await make(tmp_path)
        ws = FakeWs()
        await bridge.on_connect(ws, uuid4(), "desktop")
        entry = await pin(ledger)
        changed = await ledger.transition(entry.entry_id, LedgerStatus.SUPERSEDED)
        assert isinstance(changed, LedgerEntry)
        updates = ws.of_type("ledger.update")
        assert [u["payload"]["entry"]["status"] for u in updates] == [
            "PINNED_UNRESOLVED",
            "SUPERSEDED",
        ]
        assert updates[1]["payload"]["entry"]["resolved_at"] == changed.resolved_at
        await ledger.close()
        await journal.close()

    run(go())


def test_ledger_update_goes_to_every_desktop_but_not_android(tmp_path: Path) -> None:
    async def go() -> None:
        ledger, bridge, journal = await make(tmp_path)
        d1, d2, phone = FakeWs(), FakeWs(), FakeWs()
        await bridge.on_connect(d1, uuid4(), "desktop")
        await bridge.on_connect(d2, uuid4(), "desktop")
        await bridge.on_connect(phone, uuid4(), "android")
        await pin(ledger)
        assert len(d1.of_type("ledger.update")) == 1
        assert len(d2.of_type("ledger.update")) == 1
        assert phone.of_type("ledger.update") == []
        await ledger.close()
        await journal.close()

    run(go())


def test_rejected_transition_and_repeat_pin_send_no_update(tmp_path: Path) -> None:
    async def go() -> None:
        ledger, bridge, journal = await make(tmp_path)
        ws = FakeWs()
        await bridge.on_connect(ws, uuid4(), "desktop")
        mid = uuid4()
        entry = await pin(ledger, mid)
        await ledger.create(
            message_id=mid,
            proposal_id=None,
            bluf_headline="dup",
            csp_ref="c",
            defer_reason=DeferReason.USER_PIN,
        )
        await ledger.transition(entry.entry_id, LedgerStatus.RESOLVED)
        await ledger.transition(entry.entry_id, LedgerStatus.DECLINED)
        assert len(ws.of_type("ledger.update")) == 2
        await ledger.close()
        await journal.close()

    run(go())


def test_ledger_update_is_journaled_for_replay(tmp_path: Path) -> None:
    async def go() -> None:
        ledger, bridge, journal = await make(tmp_path)
        client = uuid4()
        await bridge.on_connect(FakeWs(), client, "desktop")
        entry = await pin(ledger)
        pending = await journal.pending(client)
        assert [json.loads(r.envelope_json)["type"] for r in pending] == ["ledger.update"]
        assert json.loads(pending[0].envelope_json)["payload"]["entry"]["entry_id"] == str(
            entry.entry_id
        )
        await ledger.close()
        await journal.close()

    run(go())


# --------------------------------------------------------------------------- write failure (14.4)


def test_write_failure_sends_notice_and_no_ledger_update(tmp_path: Path) -> None:
    async def go() -> None:
        ledger, bridge, journal = await make(tmp_path)
        desktop, phone = FakeWs(), FakeWs()
        await bridge.on_connect(desktop, uuid4(), "desktop")
        await bridge.on_connect(phone, uuid4(), "android")
        await ledger.initialize()
        raw_sql(
            tmp_path / "capme_l3.db",
            "CREATE TRIGGER fail_insert BEFORE INSERT ON ledger_entries "
            "BEGIN SELECT RAISE(ABORT, 'boom'); END",
        )
        try:
            await pin(ledger)
        except LedgerWriteFailed:
            pass
        else:
            raise AssertionError("expected LedgerWriteFailed")
        for ws in (desktop, phone):
            assert ws.of_type("ledger.update") == []
            notices = ws.of_type("notice")
            assert [n["payload"]["code"] for n in notices] == ["LEDGER_WRITE_FAILED"]
        await ledger.close()
        await journal.close()

    run(go())


def test_status_change_failure_sends_notice_and_keeps_entry(tmp_path: Path) -> None:
    async def go() -> None:
        ledger, bridge, journal = await make(tmp_path)
        ws = FakeWs()
        await bridge.on_connect(ws, uuid4(), "desktop")
        entry = await pin(ledger)
        raw_sql(
            tmp_path / "capme_l3.db",
            "CREATE TRIGGER fail_update BEFORE UPDATE ON ledger_entries "
            "BEGIN SELECT RAISE(ABORT, 'boom'); END",
        )
        try:
            await ledger.transition(entry.entry_id, LedgerStatus.RESOLVED)
        except LedgerWriteFailed:
            pass
        else:
            raise AssertionError("expected LedgerWriteFailed")
        assert len(ws.of_type("ledger.update")) == 1  # only the creation
        assert [n["payload"]["code"] for n in ws.of_type("notice")] == ["LEDGER_WRITE_FAILED"]
        assert await ledger.get(entry.entry_id) == entry
        await ledger.close()
        await journal.close()

    run(go())


# --------------------------------------------------------------------------- hydration on connect (14.15)


def test_desktop_connect_hydrates_open_entries_in_order(tmp_path: Path) -> None:
    async def go() -> None:
        ledger, bridge, journal = await make(tmp_path)
        a = await pin(ledger, reason=DeferReason.USER_PIN)
        b = await pin(ledger, reason=DeferReason.HIGH_CRITICAL_DEFERRED)
        c = await pin(ledger, reason=DeferReason.GATE_UNAVAILABLE)
        done = await pin(ledger, reason=DeferReason.HIGH_CRITICAL_DEFERRED)
        await ledger.transition(done.entry_id, LedgerStatus.RESOLVED)
        ws = FakeWs()
        await bridge.on_connect(ws, uuid4(), "desktop")
        updates = ws.of_type("ledger.update")
        assert [u["payload"]["entry"]["entry_id"] for u in updates] == [
            str(b.entry_id),
            str(a.entry_id),
            str(c.entry_id),
        ]
        assert all(u["payload"]["entry"]["status"] == "PINNED_UNRESOLVED" for u in updates)
        await ledger.close()
        await journal.close()

    run(go())


def test_android_connect_receives_no_hydration(tmp_path: Path) -> None:
    async def go() -> None:
        ledger, bridge, journal = await make(tmp_path)
        await pin(ledger)
        ws = FakeWs()
        await bridge.on_connect(ws, uuid4(), "android")
        assert ws.of_type("ledger.update") == []
        await ledger.close()
        await journal.close()

    run(go())


def test_hydration_goes_only_to_connecting_desktop(tmp_path: Path) -> None:
    async def go() -> None:
        ledger, bridge, journal = await make(tmp_path)
        first = FakeWs()
        await bridge.on_connect(first, uuid4(), "desktop")
        await pin(ledger)
        assert len(first.of_type("ledger.update")) == 1
        second = FakeWs()
        await bridge.on_connect(second, uuid4(), "desktop")
        assert len(second.of_type("ledger.update")) == 1
        assert len(first.of_type("ledger.update")) == 1  # unchanged
        await ledger.close()
        await journal.close()

    run(go())


def test_hydration_with_empty_ledger_sends_nothing(tmp_path: Path) -> None:
    async def go() -> None:
        ledger, bridge, journal = await make(tmp_path)
        ws = FakeWs()
        await bridge.on_connect(ws, uuid4(), "desktop")
        assert ws.of_type("ledger.update") == []
        await ledger.close()
        await journal.close()

    run(go())


def test_hydration_after_backend_restart(tmp_path: Path) -> None:
    async def first() -> LedgerEntry:
        ledger, _bridge, journal = await make(tmp_path)
        entry = await pin(ledger)
        await ledger.close()
        await journal.close()
        return entry

    entry = run(first())

    async def second() -> None:
        journal = Journal(tmp_path / "journal2.db")
        bridge = CapmeBridge(journal=journal)
        ledger = new_ledger(tmp_path)
        attach_ledger_to_bridge(ledger, bridge)
        ws = FakeWs()
        await bridge.on_connect(ws, uuid4(), "desktop")
        updates = ws.of_type("ledger.update")
        assert [u["payload"]["entry"]["entry_id"] for u in updates] == [str(entry.entry_id)]
        await ledger.close()
        await journal.close()

    run(second())


# --------------------------------------------------------------------------- GateLedger (14.7, 14.10, 14.11, 13.17)


def make_gate(ledger: ContinuityLedger, mid: UUID | None = None) -> tuple[GateLedger, UUID]:
    message_id = mid or uuid4()
    gate = GateLedger(
        ledger,
        lambda p: ProposalContext(message_id=message_id, bluf_headline="Do it?", csp_ref="csp-1"),
    )
    return gate, message_id


def test_defer_creates_pinned_entry_with_reason(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        gate, mid = make_gate(ledger)
        p = proposal()
        for reason in (
            DeferReason.HIGH_CRITICAL_DEFERRED,
            DeferReason.APPROVAL_TIMEOUT,
            DeferReason.GATE_UNAVAILABLE,
        ):
            entry = await gate.defer(p, reason)
            assert isinstance(entry, LedgerEntry)
            assert entry.status is LedgerStatus.PINNED_UNRESOLVED
            assert entry.defer_reason is reason
            assert entry.message_id == mid
            assert entry.proposal_id == p.proposal_id
            assert entry.bluf_headline == "Do it?"
            assert entry.csp_ref == "csp-1"
            await ledger.transition(entry.entry_id, LedgerStatus.RESOLVED)
        await ledger.close()

    run(go())


def test_defer_accepts_reason_string(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        gate, _ = make_gate(ledger)
        entry = await gate.defer(proposal(), "APPROVAL_TIMEOUT")
        assert isinstance(entry, LedgerEntry)
        assert entry.defer_reason is DeferReason.APPROVAL_TIMEOUT
        await ledger.close()

    run(go())


def test_defer_twice_for_same_message_returns_existing(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        gate, _ = make_gate(ledger)
        p = proposal()
        first = await gate.defer(p, DeferReason.APPROVAL_TIMEOUT)
        again = await gate.defer(p, DeferReason.GATE_UNAVAILABLE)
        assert isinstance(first, LedgerEntry)
        assert isinstance(again, ExistingEntry)
        assert again.entry == first
        assert len(await ledger.unresolved_for_hydration()) == 1
        await ledger.close()

    run(go())


def test_defer_supports_async_resolver(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        mid = uuid4()

        async def resolve(p: HitlProposal) -> ProposalContext:
            return ProposalContext(message_id=mid, bluf_headline="async", csp_ref="c")

        gate = GateLedger(ledger, resolve)
        entry = await gate.defer(proposal(), DeferReason.GATE_UNAVAILABLE)
        assert isinstance(entry, LedgerEntry)
        assert entry.message_id == mid and entry.bluf_headline == "async"
        await ledger.close()

    run(go())


def test_decline_of_open_entry_sets_declined(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        gate, _ = make_gate(ledger)
        p = proposal()
        opened = await gate.defer(p, DeferReason.APPROVAL_TIMEOUT)
        assert isinstance(opened, LedgerEntry)
        result = await gate.decline_or_create(p)
        assert isinstance(result, LedgerEntry)
        assert result.entry_id == opened.entry_id
        assert result.status is LedgerStatus.DECLINED
        assert result.resolved_at is not None
        assert len(await ledger.unresolved_for_hydration()) == 0
        await ledger.close()

    run(go())


def test_decline_without_entry_creates_declined_entry(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        gate, mid = make_gate(ledger)
        p = proposal()
        result = await gate.decline_or_create(p)
        assert isinstance(result, LedgerEntry)
        assert result.status is LedgerStatus.DECLINED
        assert result.resolved_at is not None
        assert result.defer_reason is None
        assert result.message_id == mid
        assert result.proposal_id == p.proposal_id
        assert await ledger.unresolved_for_hydration() == []
        await ledger.close()

    run(go())


def test_decline_twice_does_not_reopen(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        gate, _ = make_gate(ledger)
        p = proposal()
        first = await gate.decline_or_create(p)
        second = await gate.decline_or_create(p)
        assert isinstance(first, LedgerEntry) and isinstance(second, LedgerEntry)
        assert first.status is second.status is LedgerStatus.DECLINED
        assert await ledger.unresolved_for_hydration() == []
        await ledger.close()

    run(go())


def test_resolve_sets_resolved_for_open_entry(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        gate, _ = make_gate(ledger)
        p = proposal()
        opened = await gate.defer(p, DeferReason.HIGH_CRITICAL_DEFERRED)
        assert isinstance(opened, LedgerEntry)
        result = await gate.resolve(p)
        assert isinstance(result, LedgerEntry)
        assert result.entry_id == opened.entry_id
        assert result.status is LedgerStatus.RESOLVED
        assert result.resolved_at is not None
        # a later decline cannot change a resolved entry; it creates a separate DECLINED one
        stored = await ledger.get(opened.entry_id)
        assert stored is not None and stored.status is LedgerStatus.RESOLVED
        await ledger.close()

    run(go())


def test_resolve_without_open_entry_returns_none(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        gate, _ = make_gate(ledger)
        assert await gate.resolve(proposal()) is None
        no_id = proposal().model_copy(update={"proposal_id": None})
        assert await gate.resolve(no_id) is None
        await ledger.close()

    run(go())


def test_resolve_twice_second_returns_none(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        gate, _ = make_gate(ledger)
        p = proposal()
        await gate.defer(p, DeferReason.APPROVAL_TIMEOUT)
        assert isinstance(await gate.resolve(p), LedgerEntry)
        assert await gate.resolve(p) is None
        await ledger.close()

    run(go())


def test_gate_changes_reach_desktop_via_bridge(tmp_path: Path) -> None:
    async def go() -> None:
        ledger, bridge, journal = await make(tmp_path)
        ws = FakeWs()
        await bridge.on_connect(ws, uuid4(), "desktop")
        gate, _ = make_gate(ledger)
        p = proposal()
        await gate.defer(p, DeferReason.GATE_UNAVAILABLE)
        await gate.resolve(p)
        statuses = [u["payload"]["entry"]["status"] for u in ws.of_type("ledger.update")]
        assert statuses == ["PINNED_UNRESOLVED", "RESOLVED"]
        await ledger.close()
        await journal.close()

    run(go())


def test_transition_rejected_type_is_returned_for_terminal_via_ledger(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        gate, _ = make_gate(ledger)
        p = proposal()
        opened = await gate.defer(p, DeferReason.APPROVAL_TIMEOUT)
        assert isinstance(opened, LedgerEntry)
        await gate.resolve(p)
        result = await ledger.transition(opened.entry_id, LedgerStatus.DECLINED)
        assert isinstance(result, TransitionRejected)
        await ledger.close()

    run(go())
