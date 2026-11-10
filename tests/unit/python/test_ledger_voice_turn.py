"""Unit tests for the voice-turn entry points of the Continuity_Ledger (Req 14.8, 14.9)."""
from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest

from capme.jev import callsites
from capme.jev.client import JevQuestion, JevResult, JevScoreResult
from capme.ledger.jev import score_pin_memo, score_supersession, supersession_question
from capme.ledger.ledger import ContinuityLedger, LedgerEntry, LedgerStatus


def _score(value: float) -> JevScoreResult:
    return JevScoreResult(
        value=value, level_probabilities=[1 - value, value], confidence=0.9, model_version="t"
    )


class FakeJev:
    ready = True

    def __init__(self, value: float) -> None:
        self.value = value
        self.calls: list[dict[str, JevQuestion]] = []

    async def evaluate(
        self, state: Any, questions: dict[str, JevQuestion], *, timeout_s: float
    ) -> dict[str, JevResult]:
        self.calls.append(questions)
        return {name: _score(self.value) for name in questions}


@pytest.fixture(autouse=True)
def _reset() -> Any:
    yield
    callsites.configure(None, "test")


async def _ledger(tmp_path: Path) -> ContinuityLedger:
    ledger = ContinuityLedger(tmp_path / "l3.db")
    await ledger.initialize()
    return ledger


async def _voice(ledger: ContinuityLedger, memo: float) -> LedgerEntry:
    e = await ledger.create_from_voice(
        transcript="pin this, check the Q3 number",
        contains_pin_memo=memo,
        message_id=uuid4(),
        proposal_id=None,
        bluf_headline="h",
        csp_ref="c",
    )
    assert isinstance(e, LedgerEntry)
    return e


@pytest.mark.asyncio
@pytest.mark.parametrize("memo,stored", [(0.69, False), (0.70, True), (0.95, True)])
async def test_memo_threshold(tmp_path: Path, memo: float, stored: bool) -> None:
    ledger = await _ledger(tmp_path)
    e = await _voice(ledger, memo)
    assert (e.voice_note_transcript is not None) is stored


@pytest.mark.asyncio
async def test_score_pin_memo_uses_jev_and_defaults_to_zero() -> None:
    assert await score_pin_memo("x") == 0.0
    callsites.configure(FakeJev(0.8), "test")
    assert await score_pin_memo("x") == pytest.approx(0.8)


@pytest.mark.asyncio
@pytest.mark.parametrize("value,superseded", [(0.89, False), (0.90, True)])
async def test_on_user_turn_threshold(tmp_path: Path, value: float, superseded: bool) -> None:
    ledger = await _ledger(tmp_path)
    e = await _voice(ledger, 0.0)
    callsites.configure(FakeJev(value), "test")
    changed = await ledger.on_user_turn("never mind")
    assert bool(changed) is superseded
    got = await ledger.get(e.entry_id)
    assert got is not None
    assert (got.status is LedgerStatus.SUPERSEDED) is superseded
    assert (got.resolved_at is not None) is superseded


@pytest.mark.asyncio
async def test_no_classifier_supersedes_nothing_and_batches_16(tmp_path: Path) -> None:
    ledger = await _ledger(tmp_path)
    for _ in range(17):
        await _voice(ledger, 0.0)
    assert await ledger.on_user_turn("t") == []
    fake = FakeJev(0.0)
    callsites.configure(fake, "test")
    await ledger.on_user_turn("t")
    assert [len(c) for c in fake.calls] == [16, 1]


@pytest.mark.asyncio
async def test_score_supersession_keys() -> None:
    assert await score_supersession("t", []) == {}
    ids: list[UUID] = [uuid4()]
    assert supersession_question(ids[0]).startswith("pin_superseded_by_turn_")
