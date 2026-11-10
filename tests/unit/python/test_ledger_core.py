"""Unit tests for the Continuity_Ledger (task 14.2; Req 14.1-14.17)."""
from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest

from capme.ledger.ledger import (
    ContinuityLedger,
    DeferReason,
    ExistingEntry,
    LedgerEntry,
    LedgerStatus,
    LedgerWriteFailed,
    TransitionRejected,
    memo_transcript,
)



async def _ledger(tmp_path: Path, **kw: Any) -> ContinuityLedger:
    ledger = ContinuityLedger(tmp_path / "l3.db", **kw)
    await ledger.initialize()
    return ledger


async def _pin(ledger: ContinuityLedger, reason: str = "USER_PIN", mid: UUID | None = None) -> LedgerEntry:
    result = await ledger.create(
        message_id=mid or uuid4(), proposal_id=None, bluf_headline="h", csp_ref="c", defer_reason=reason
    )
    assert isinstance(result, LedgerEntry)
    return result


@pytest.mark.asyncio
async def test_fields_and_uuid4(tmp_path: Path) -> None:
    ledger = await _ledger(tmp_path)
    e = await _pin(ledger)
    assert e.entry_id.version == 4
    assert e.status is LedgerStatus.PINNED_UNRESOLVED and e.resolved_at is None
    await ledger.close()


@pytest.mark.asyncio
async def test_duplicate_pin_returns_existing(tmp_path: Path) -> None:
    ledger = await _ledger(tmp_path)
    mid = uuid4()
    first = await _pin(ledger, mid=mid)
    again = await ledger.create(
        message_id=mid, proposal_id=None, bluf_headline="x", csp_ref="y", defer_reason="APPROVAL_TIMEOUT"
    )
    assert isinstance(again, ExistingEntry) and again.entry == first
    await ledger.close()


@pytest.mark.asyncio
async def test_transition_once_only(tmp_path: Path) -> None:
    ledger = await _ledger(tmp_path)
    e = await _pin(ledger)
    done = await ledger.transition(e.entry_id, "DECLINED")
    assert isinstance(done, LedgerEntry) and done.resolved_at is not None
    assert isinstance(await ledger.transition(e.entry_id, "RESOLVED"), TransitionRejected)
    assert await ledger.get(e.entry_id) == done
    assert isinstance(await ledger.transition(uuid4(), "RESOLVED"), TransitionRejected)
    await ledger.close()


@pytest.mark.asyncio
async def test_calibration_question_nulls(tmp_path: Path) -> None:
    ledger = await _ledger(tmp_path)
    r = await ledger.create(
        message_id=None, proposal_id=None, bluf_headline="Q?", csp_ref=None,
        defer_reason=DeferReason.CALIBRATION_QUESTION,
    )
    assert isinstance(r, LedgerEntry)
    with pytest.raises(ValueError):
        await ledger.create(
            message_id=None, proposal_id=None, bluf_headline="Q?", csp_ref="c", defer_reason="USER_PIN"
        )
    await ledger.close()


@pytest.mark.asyncio
async def test_direct_declined_creation(tmp_path: Path) -> None:
    ledger = await _ledger(tmp_path)
    r = await ledger.create(
        message_id=uuid4(), proposal_id=uuid4(), bluf_headline="h", csp_ref="c",
        defer_reason=None, status="DECLINED",
    )
    assert isinstance(r, LedgerEntry) and r.resolved_at is not None
    assert await ledger.unresolved_for_hydration() == []
    await ledger.close()


@pytest.mark.asyncio
async def test_hydration_order_and_restart(tmp_path: Path) -> None:
    ledger = await _ledger(tmp_path)
    a = await _pin(ledger, "USER_PIN")
    b = await _pin(ledger, "HIGH_CRITICAL_DEFERRED")
    c = await _pin(ledger, "APPROVAL_TIMEOUT")
    await ledger.close()
    again = await _ledger(tmp_path)
    sent: list[LedgerEntry] = []
    assert await again.hydrate(sent.append) == 3
    assert [e.entry_id for e in sent] == [b.entry_id, a.entry_id, c.entry_id]
    await again.close()


@pytest.mark.asyncio
async def test_update_events_and_write_failure(tmp_path: Path) -> None:
    updates: list[LedgerEntry] = []
    notices: list[str] = []
    ledger = await _ledger(
        tmp_path, on_update=updates.append, on_write_failed=lambda code, _t: notices.append(code)
    )
    e = await _pin(ledger)
    await ledger.transition(e.entry_id, "RESOLVED")
    assert [u.status for u in updates] == [LedgerStatus.PINNED_UNRESOLVED, LedgerStatus.RESOLVED]

    await ledger.close()  # a closed store makes the next write fail
    broken = ContinuityLedger(tmp_path / "l3.db", on_update=updates.append,
                              on_write_failed=lambda code, _t: notices.append(code))
    await broken.initialize()
    await broken.close()
    broken._store = None
    store = await broken._db()
    await store.close()
    with pytest.raises(LedgerWriteFailed):
        await broken.create(message_id=uuid4(), proposal_id=None, bluf_headline="h",
                            csp_ref="c", defer_reason="USER_PIN")
    assert notices == ["LEDGER_WRITE_FAILED"] and len(updates) == 2


@pytest.mark.asyncio
async def test_supersession_batches_and_threshold(tmp_path: Path) -> None:
    ledger = await _ledger(tmp_path)
    entries = [await _pin(ledger) for _ in range(20)]
    batches: list[int] = []

    async def scorer(_turn: str, batch: Any) -> dict[UUID, float]:
        batches.append(len(batch))
        return {e.entry_id: (0.9 if e.entry_id == entries[0].entry_id else 0.89) for e in batch}

    changed = await ledger.supersede_by_turn("t", scorer)
    assert batches == [16, 4]
    assert [e.entry_id for e in changed] == [entries[0].entry_id]
    assert changed[0].status is LedgerStatus.SUPERSEDED
    await ledger.close()


def test_memo_threshold() -> None:
    assert memo_transcript("t", 0.70) == "t"
    assert memo_transcript("t", 0.69) is None
