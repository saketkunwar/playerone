"""Vanilla tests for Req 14.8 (voice memo) and Req 14.9 (supersession by a user turn)."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from conftest import new_ledger, pin, run

from capme.jev import callsites
from capme.ledger.jev import SUPERSEDED_SITE, score_pin_memo, score_supersession
from capme.ledger.ledger import (
    SUPERSEDE_BATCH_SIZE,
    SUPERSEDED_THRESHOLD,
    ContinuityLedger,
    DeferReason,
    LedgerEntry,
    LedgerStatus,
    memo_transcript,
)

OLLAMA = "http://127.0.0.1:11434"


def _ollama_up() -> bool:
    try:
        return httpx.get(f"{OLLAMA}/api/tags", timeout=3).status_code == 200
    except httpx.HTTPError:
        return False


# --------------------------------------------------------------------------- 14.8 voice memo


@pytest.mark.parametrize("score", [0.70, 0.71, 0.9, 1.0])
def test_memo_stored_at_or_above_threshold(tmp_path: Path, score: float) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        text = "pin this and remind me to check the rollout"
        entry = await ledger.create_from_voice(
            transcript=text,
            contains_pin_memo=score,
            message_id=uuid4(),
            proposal_id=None,
            bluf_headline="rollout",
            csp_ref="ref",
        )
        assert isinstance(entry, LedgerEntry)
        assert entry.voice_note_transcript == text
        stored = await ledger.get(entry.entry_id)
        assert stored is not None and stored.voice_note_transcript == text
        await ledger.close()

    run(go())


@pytest.mark.parametrize("score", [0.0, 0.3, 0.69, 0.6999])
def test_memo_not_stored_below_threshold(tmp_path: Path, score: float) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        entry = await ledger.create_from_voice(
            transcript="pin this",
            contains_pin_memo=score,
            message_id=uuid4(),
            proposal_id=None,
            bluf_headline="h",
            csp_ref="ref",
        )
        assert isinstance(entry, LedgerEntry)
        assert entry.voice_note_transcript is None
        stored = await ledger.get(entry.entry_id)
        assert stored is not None and stored.voice_note_transcript is None
        await ledger.close()

    run(go())


def test_voice_entry_defaults_to_pinned_user_pin(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        entry = await ledger.create_from_voice(
            transcript="t",
            contains_pin_memo=0.8,
            message_id=uuid4(),
            proposal_id=None,
            bluf_headline="h",
            csp_ref="ref",
        )
        assert isinstance(entry, LedgerEntry)
        assert entry.status == LedgerStatus.PINNED_UNRESOLVED
        assert entry.defer_reason == DeferReason.USER_PIN
        await ledger.close()

    run(go())


def test_repeated_voice_pin_keeps_first_transcript(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        mid = uuid4()
        kwargs = dict(message_id=mid, proposal_id=None, bluf_headline="h", csp_ref="ref")
        first = await ledger.create_from_voice(transcript="first memo", contains_pin_memo=0.9, **kwargs)  # type: ignore[arg-type]
        assert isinstance(first, LedgerEntry)
        await ledger.create_from_voice(transcript="second memo", contains_pin_memo=0.9, **kwargs)  # type: ignore[arg-type]
        stored = await ledger.get(first.entry_id)
        assert stored is not None and stored.voice_note_transcript == "first memo"
        await ledger.close()

    run(go())


def test_memo_transcript_empty_text_edge() -> None:
    assert memo_transcript("", 0.9) == ""
    assert memo_transcript("", 0.1) is None


# --------------------------------------------------------------------------- 14.9 supersession


class Scorer:
    """Plain scorer function object: fixed scores by entry, records each batch."""

    def __init__(self, scores: dict[UUID, float] | None = None, default: float = 0.0) -> None:
        self.scores = scores or {}
        self.default = default
        self.calls: list[tuple[str, list[UUID]]] = []

    async def __call__(self, turn_text: str, entries: Sequence[LedgerEntry]) -> dict[UUID, float]:
        self.calls.append((turn_text, [e.entry_id for e in entries]))
        return {e.entry_id: self.scores.get(e.entry_id, self.default) for e in entries}


def test_threshold_constant_is_point_nine() -> None:
    assert SUPERSEDED_THRESHOLD == 0.90
    assert SUPERSEDE_BATCH_SIZE == 16


def test_entry_at_threshold_is_superseded_with_resolved_at(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        entry = await pin(ledger)
        assert entry.resolved_at is None
        changed = await ledger.on_user_turn("done, replaced", Scorer({entry.entry_id: 0.90}))
        assert [e.entry_id for e in changed] == [entry.entry_id]
        stored = await ledger.get(entry.entry_id)
        assert stored is not None
        assert stored.status == LedgerStatus.SUPERSEDED
        assert stored.resolved_at is not None
        await ledger.close()

    run(go())


@pytest.mark.parametrize("score", [0.0, 0.5, 0.89, 0.8999])
def test_entry_below_threshold_stays_pinned(tmp_path: Path, score: float) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        entry = await pin(ledger)
        changed = await ledger.on_user_turn("hello", Scorer({entry.entry_id: score}))
        assert changed == []
        stored = await ledger.get(entry.entry_id)
        assert stored is not None
        assert stored.status == LedgerStatus.PINNED_UNRESOLVED
        assert stored.resolved_at is None
        await ledger.close()

    run(go())


def test_only_entries_at_or_above_threshold_change(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        a, b, c = await pin(ledger), await pin(ledger), await pin(ledger)
        await ledger.on_user_turn("turn", Scorer({a.entry_id: 0.95, b.entry_id: 0.5, c.entry_id: 1.0}))
        statuses = {}
        for e in (a, b, c):
            s = await ledger.get(e.entry_id)
            assert s is not None
            statuses[e.entry_id] = s.status
        assert statuses[a.entry_id] == LedgerStatus.SUPERSEDED
        assert statuses[b.entry_id] == LedgerStatus.PINNED_UNRESOLVED
        assert statuses[c.entry_id] == LedgerStatus.SUPERSEDED
        await ledger.close()

    run(go())


def test_scorer_receives_turn_text(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        await pin(ledger)
        scorer = Scorer()
        await ledger.on_user_turn("what the user said", scorer)
        assert [c[0] for c in scorer.calls] == ["what the user said"]
        await ledger.close()

    run(go())


def test_terminal_entries_are_not_scored_or_changed(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        resolved = await pin(ledger)
        declined = await pin(ledger)
        open_entry = await pin(ledger)
        await ledger.transition(resolved.entry_id, LedgerStatus.RESOLVED)
        await ledger.transition(declined.entry_id, LedgerStatus.DECLINED)
        before = await ledger.get(resolved.entry_id)
        scorer = Scorer(default=1.0)
        changed = await ledger.on_user_turn("turn", scorer)
        scored = [i for _, ids in scorer.calls for i in ids]
        assert scored == [open_entry.entry_id]
        assert [e.entry_id for e in changed] == [open_entry.entry_id]
        assert await ledger.get(resolved.entry_id) == before
        d = await ledger.get(declined.entry_id)
        assert d is not None and d.status == LedgerStatus.DECLINED
        await ledger.close()

    run(go())


def test_empty_ledger_makes_no_scorer_call(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        scorer = Scorer(default=1.0)
        assert await ledger.on_user_turn("turn", scorer) == []
        assert scorer.calls == []
        await ledger.close()

    run(go())


@pytest.mark.parametrize(
    ("count", "expected_batches"),
    [(1, [1]), (16, [16]), (17, [16, 1]), (33, [16, 16, 1])],
)
def test_entries_are_scored_in_batches_of_16(
    tmp_path: Path, count: int, expected_batches: list[int]
) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        ids = [(await pin(ledger)).entry_id for _ in range(count)]
        scorer = Scorer()
        await ledger.on_user_turn("turn", scorer)
        assert [len(b) for _, b in scorer.calls] == expected_batches
        assert sorted(i for _, b in scorer.calls for i in b) == sorted(ids)
        await ledger.close()

    run(go())


def test_supersession_across_batches(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        entries = [await pin(ledger) for _ in range(20)]
        scores = {e.entry_id: 0.95 for e in entries[::2]}
        changed = await ledger.on_user_turn("turn", Scorer(scores))
        assert {e.entry_id for e in changed} == set(scores)
        for e in entries:
            s = await ledger.get(e.entry_id)
            assert s is not None
            want = LedgerStatus.SUPERSEDED if e.entry_id in scores else LedgerStatus.PINNED_UNRESOLVED
            assert s.status == want
        await ledger.close()

    run(go())


def test_missing_score_counts_as_zero(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        entry = await pin(ledger)

        async def empty(turn_text: str, entries: Sequence[LedgerEntry]) -> dict[UUID, float]:
            return {}

        assert await ledger.on_user_turn("turn", empty) == []
        s = await ledger.get(entry.entry_id)
        assert s is not None and s.status == LedgerStatus.PINNED_UNRESOLVED
        await ledger.close()

    run(go())


def test_superseded_entry_is_not_superseded_again_on_next_turn(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        entry = await pin(ledger)
        await ledger.on_user_turn("one", Scorer(default=1.0))
        first = await ledger.get(entry.entry_id)
        scorer = Scorer(default=1.0)
        assert await ledger.on_user_turn("two", scorer) == []
        assert scorer.calls == []
        assert await ledger.get(entry.entry_id) == first
        await ledger.close()

    run(go())


def test_supersession_sends_ledger_update(tmp_path: Path) -> None:
    async def go() -> None:
        updates: list[LedgerEntry] = []
        ledger = ContinuityLedger(tmp_path / "capme_l3.db", on_update=updates.append)
        entry = await pin(ledger)
        updates.clear()
        await ledger.on_user_turn("turn", Scorer({entry.entry_id: 0.99}))
        assert [(u.entry_id, u.status) for u in updates] == [(entry.entry_id, LedgerStatus.SUPERSEDED)]
        await ledger.close()

    run(go())


# --------------------------------------------------------------------------- Jev call sites


def test_site_name_is_pin_superseded_by_turn() -> None:
    assert SUPERSEDED_SITE == "pin_superseded_by_turn"


def test_no_classifier_gives_zero_scores_and_supersedes_nothing(tmp_path: Path) -> None:
    async def go() -> None:
        callsites.configure(None, "test", environ={})
        ledger = new_ledger(tmp_path)
        entry = await pin(ledger, voice_note_transcript=None)
        assert await score_pin_memo("remember this") == 0.0
        scores = await score_supersession("turn", [entry])
        assert scores == {entry.entry_id: 0.0}
        assert await score_supersession("turn", []) == {}
        assert await ledger.on_user_turn("turn") == []
        s = await ledger.get(entry.entry_id)
        assert s is not None and s.status == LedgerStatus.PINNED_UNRESOLVED
        await ledger.close()

    run(go())


@pytest.mark.skipif(not _ollama_up(), reason="local Ollama is not reachable")
def test_tev1_scores_one_value_per_entry(tmp_path: Path) -> None:
    from capme.jev.ollama import OllamaJevClient

    async def go() -> None:
        client = OllamaJevClient(OLLAMA)
        await client.warm_up()
        try:
            if not client.ready:
                pytest.skip(f"tev1 not ready: {client.not_ready_reason}")
            callsites.configure(client, "test", environ={})
            ledger = new_ledger(tmp_path)
            a = await pin(ledger, headline="Approve the database migration")
            b = await pin(ledger, headline="Book a dentist appointment")
            scores = await score_supersession("I approved the database migration just now.", [a, b])
            assert set(scores) == {a.entry_id, b.entry_id}
            assert all(0.0 <= v <= 1.0 for v in scores.values())
            memo = await score_pin_memo("pin this, I need to check the migration rollback plan with Dana")
            assert 0.0 <= memo <= 1.0
            await ledger.close()
        finally:
            callsites.configure(None, "test", environ={})
            await client.aclose()

    run(go())
