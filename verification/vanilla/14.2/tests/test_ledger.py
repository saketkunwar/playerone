"""Vanilla tests for ContinuityLedger (Requirement 14, design component 13)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from conftest import new_ledger, pin, raw_sql, run

from capme.ledger.ledger import (
    LEDGER_WRITE_FAILED,
    ContinuityLedger,
    DeferReason,
    ExistingEntry,
    LedgerEntry,
    LedgerStatus,
    LedgerWriteFailed,
    TransitionRejected,
    memo_transcript,
)

TERMINAL = [LedgerStatus.RESOLVED, LedgerStatus.SUPERSEDED, LedgerStatus.DECLINED]


# --------------------------------------------------------------------------- creation (14.1, 14.2)


def test_create_stores_all_fields(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        mid, pid = uuid4(), uuid4()
        entry = await pin(ledger, mid, DeferReason.USER_PIN, pid, headline="Ship it?")
        assert entry.entry_id.version == 4
        assert entry.message_id == mid
        assert entry.proposal_id == pid
        assert entry.bluf_headline == "Ship it?"
        assert entry.csp_ref == "csp-ref"
        assert entry.status is LedgerStatus.PINNED_UNRESOLVED
        assert entry.defer_reason is DeferReason.USER_PIN
        assert entry.voice_note_transcript is None
        assert entry.resolved_at is None
        assert entry.created_at > 0
        assert await ledger.get(entry.entry_id) == entry
        await ledger.close()

    run(go())


def test_create_accepts_string_arguments(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        result = await ledger.create(
            message_id=uuid4(),
            proposal_id=None,
            bluf_headline="h",
            csp_ref="c",
            defer_reason="APPROVAL_TIMEOUT",
            status="PINNED_UNRESOLVED",
        )
        assert isinstance(result, LedgerEntry)
        assert result.defer_reason is DeferReason.APPROVAL_TIMEOUT
        await ledger.close()

    run(go())


def test_status_is_one_of_four_values() -> None:
    assert {s.value for s in LedgerStatus} == {
        "PINNED_UNRESOLVED",
        "RESOLVED",
        "SUPERSEDED",
        "DECLINED",
    }


def test_calibration_question_has_null_message_and_csp_ref(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        result = await ledger.create(
            message_id=None,
            proposal_id=None,
            bluf_headline="What unit do you prefer?",
            csp_ref=None,
            defer_reason=DeferReason.CALIBRATION_QUESTION,
        )
        assert isinstance(result, LedgerEntry)
        assert result.message_id is None
        assert result.csp_ref is None
        assert result.bluf_headline == "What unit do you prefer?"
        await ledger.close()

    run(go())


def test_null_message_id_only_allowed_for_calibration_question(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        with pytest.raises(ValueError):
            await ledger.create(
                message_id=None,
                proposal_id=None,
                bluf_headline="h",
                csp_ref="c",
                defer_reason=DeferReason.USER_PIN,
            )
        with pytest.raises(ValueError):
            await ledger.create(
                message_id=uuid4(),
                proposal_id=None,
                bluf_headline="h",
                csp_ref=None,
                defer_reason=DeferReason.USER_PIN,
            )
        with pytest.raises(ValueError):
            await ledger.create(
                message_id=uuid4(),
                proposal_id=None,
                bluf_headline="h",
                csp_ref=None,
                defer_reason=DeferReason.CALIBRATION_QUESTION,
            )
        assert await ledger.unresolved_for_hydration() == []
        await ledger.close()

    run(go())


def test_constructor_requires_path_or_store() -> None:
    with pytest.raises(ValueError):
        ContinuityLedger()


def test_entries_are_stored_in_l3_database(tmp_path: Path) -> None:
    async def go() -> UUID:
        ledger = new_ledger(tmp_path)
        entry = await pin(ledger)
        await ledger.close()
        return entry.entry_id

    entry_id = run(go())
    rows = raw_sql(
        tmp_path / "capme_l3.db",
        "SELECT status FROM ledger_entries WHERE entry_id = ?",
        (str(entry_id),),
    )
    assert rows == [("PINNED_UNRESOLVED",)]


# --------------------------------------------------------------------------- pin uniqueness (14.5-14.7)


@pytest.mark.parametrize(
    "reason",
    [
        DeferReason.USER_PIN,
        DeferReason.HIGH_CRITICAL_DEFERRED,
        DeferReason.APPROVAL_TIMEOUT,
        DeferReason.GATE_UNAVAILABLE,
    ],
)
def test_repeated_pin_returns_existing_entry_unchanged(tmp_path: Path, reason: DeferReason) -> None:
    async def go() -> None:
        updates: list[LedgerEntry] = []
        ledger = new_ledger(tmp_path, on_update=updates.append)
        mid = uuid4()
        first = await pin(ledger, mid, reason, headline="first")
        again = await ledger.create(
            message_id=mid,
            proposal_id=uuid4(),
            bluf_headline="second",
            csp_ref="other",
            defer_reason=reason,
        )
        assert isinstance(again, ExistingEntry)
        assert again.entry == first
        assert len(await ledger.unresolved_for_hydration()) == 1
        assert updates == [first]  # no ledger.update for the ignored request
        await ledger.close()

    run(go())


def test_repeat_with_different_reason_keeps_original_reason(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        mid = uuid4()
        first = await pin(ledger, mid, DeferReason.USER_PIN)
        again = await ledger.create(
            message_id=mid,
            proposal_id=None,
            bluf_headline="x",
            csp_ref="c",
            defer_reason=DeferReason.HIGH_CRITICAL_DEFERRED,
        )
        assert isinstance(again, ExistingEntry)
        assert again.entry.defer_reason is DeferReason.USER_PIN
        assert await ledger.get(first.entry_id) == first
        await ledger.close()

    run(go())


def test_different_messages_get_separate_entries(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        a, b = await pin(ledger), await pin(ledger)
        assert a.entry_id != b.entry_id
        assert len(await ledger.unresolved_for_hydration()) == 2
        await ledger.close()

    run(go())


def test_new_pin_allowed_after_earlier_entry_is_terminal(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        mid = uuid4()
        first = await pin(ledger, mid)
        await ledger.transition(first.entry_id, LedgerStatus.RESOLVED)
        second = await ledger.create(
            message_id=mid,
            proposal_id=None,
            bluf_headline="again",
            csp_ref="c",
            defer_reason=DeferReason.USER_PIN,
        )
        assert isinstance(second, LedgerEntry)
        assert second.entry_id != first.entry_id
        await ledger.close()

    run(go())


def test_concurrent_pins_for_one_message_make_one_entry(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        mid = uuid4()
        results = await asyncio.gather(
            *[
                ledger.create(
                    message_id=mid,
                    proposal_id=None,
                    bluf_headline="h",
                    csp_ref="c",
                    defer_reason=DeferReason.USER_PIN,
                )
                for _ in range(8)
            ]
        )
        assert sum(isinstance(r, LedgerEntry) for r in results) == 1
        assert sum(isinstance(r, ExistingEntry) for r in results) == 7
        assert len(await ledger.unresolved_for_hydration()) == 1
        await ledger.close()

    run(go())


def test_find_open_by_message_and_proposal(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        mid, pid = uuid4(), uuid4()
        entry = await pin(ledger, mid, proposal_id=pid)
        assert await ledger.find_open_by_message(mid) == entry
        assert await ledger.find_open_by_proposal(pid) == entry
        assert await ledger.find_open_by_message(uuid4()) is None
        assert await ledger.find_open_by_proposal(uuid4()) is None
        await ledger.transition(entry.entry_id, LedgerStatus.DECLINED)
        assert await ledger.find_open_by_message(mid) is None
        assert await ledger.find_open_by_proposal(pid) is None
        await ledger.close()

    run(go())


def test_get_unknown_entry_is_none(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        assert await ledger.get(uuid4()) is None
        await ledger.close()

    run(go())


# --------------------------------------------------------------------------- voice memo (14.8)


def test_memo_transcript_threshold() -> None:
    assert memo_transcript("remind me about the deploy", 0.70) == "remind me about the deploy"
    assert memo_transcript("remind me about the deploy", 0.99) == "remind me about the deploy"
    assert memo_transcript("remind me about the deploy", 0.699) is None
    assert memo_transcript("remind me about the deploy", 0.0) is None


def test_voice_note_transcript_is_stored(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        entry = await pin(ledger, voice_note_transcript="pin this for later")
        assert entry.voice_note_transcript == "pin this for later"
        stored = await ledger.get(entry.entry_id)
        assert stored is not None
        assert stored.voice_note_transcript == "pin this for later"
        await ledger.close()

    run(go())


# --------------------------------------------------------------------------- transitions (14.9-14.14, 14.17)


@pytest.mark.parametrize("target", TERMINAL)
def test_transition_from_pinned_to_terminal_sets_resolved_at(
    tmp_path: Path, target: LedgerStatus
) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        entry = await pin(ledger)
        result = await ledger.transition(entry.entry_id, target)
        assert isinstance(result, LedgerEntry)
        assert result.status is target
        assert result.resolved_at is not None
        assert result.entry_id == entry.entry_id
        assert result.bluf_headline == entry.bluf_headline
        assert result.created_at == entry.created_at
        assert await ledger.get(entry.entry_id) == result
        await ledger.close()

    run(go())


def test_transition_accepts_status_string(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        entry = await pin(ledger)
        result = await ledger.transition(entry.entry_id, "RESOLVED")
        assert isinstance(result, LedgerEntry)
        assert result.status is LedgerStatus.RESOLVED
        await ledger.close()

    run(go())


@pytest.mark.parametrize("first", TERMINAL)
@pytest.mark.parametrize("second", list(LedgerStatus))
def test_terminal_entry_rejects_every_further_change(
    tmp_path: Path, first: LedgerStatus, second: LedgerStatus
) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        entry = await pin(ledger)
        done = await ledger.transition(entry.entry_id, first)
        assert isinstance(done, LedgerEntry)
        before = await ledger.get(entry.entry_id)
        result = await ledger.transition(entry.entry_id, second)
        assert isinstance(result, TransitionRejected)
        assert result.entry_id == entry.entry_id
        assert await ledger.get(entry.entry_id) == before
        assert before is not None and before.status is first
        await ledger.close()

    run(go())


def test_pinned_cannot_transition_to_pinned(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        entry = await pin(ledger)
        result = await ledger.transition(entry.entry_id, LedgerStatus.PINNED_UNRESOLVED)
        assert isinstance(result, TransitionRejected)
        assert await ledger.get(entry.entry_id) == entry
        await ledger.close()

    run(go())


def test_unknown_status_is_rejected(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        entry = await pin(ledger)
        result = await ledger.transition(entry.entry_id, "ARCHIVED")
        assert isinstance(result, TransitionRejected)
        assert await ledger.get(entry.entry_id) == entry
        await ledger.close()

    run(go())


def test_transition_of_missing_entry_is_rejected(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        missing = uuid4()
        result = await ledger.transition(missing, LedgerStatus.RESOLVED)
        assert isinstance(result, TransitionRejected)
        assert result.entry_id == missing
        await ledger.close()

    run(go())


def test_concurrent_transitions_change_status_once(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        entry = await pin(ledger)
        results = await asyncio.gather(
            ledger.transition(entry.entry_id, LedgerStatus.RESOLVED),
            ledger.transition(entry.entry_id, LedgerStatus.DECLINED),
            ledger.transition(entry.entry_id, LedgerStatus.SUPERSEDED),
            ledger.transition(entry.entry_id, LedgerStatus.RESOLVED),
        )
        winners = [r for r in results if isinstance(r, LedgerEntry)]
        assert len(winners) == 1
        assert sum(isinstance(r, TransitionRejected) for r in results) == 3
        stored = await ledger.get(entry.entry_id)
        assert stored == winners[0]
        await ledger.close()

    run(go())


def test_rejected_transition_sends_no_update(tmp_path: Path) -> None:
    async def go() -> None:
        updates: list[LedgerEntry] = []
        ledger = new_ledger(tmp_path, on_update=updates.append)
        entry = await pin(ledger)
        await ledger.transition(entry.entry_id, LedgerStatus.RESOLVED)
        assert len(updates) == 2
        await ledger.transition(entry.entry_id, LedgerStatus.DECLINED)
        await ledger.transition(entry.entry_id, "bogus")
        assert len(updates) == 2
        await ledger.close()

    run(go())


# --------------------------------------------------------------------------- direct DECLINED (13.17)


def test_direct_declined_creation(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        mid = uuid4()
        entry = await ledger.create(
            message_id=mid,
            proposal_id=uuid4(),
            bluf_headline="h",
            csp_ref="c",
            defer_reason=None,
            status=LedgerStatus.DECLINED,
        )
        assert isinstance(entry, LedgerEntry)
        assert entry.status is LedgerStatus.DECLINED
        assert entry.resolved_at == entry.created_at
        assert entry.defer_reason is None
        assert await ledger.unresolved_for_hydration() == []
        # a DECLINED entry does not block a later pin for the same message
        later = await pin(ledger, mid)
        assert later.status is LedgerStatus.PINNED_UNRESOLVED
        await ledger.close()

    run(go())


# --------------------------------------------------------------------------- hydration (14.15)


def test_hydration_returns_only_pinned(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        keep = await pin(ledger)
        for target in TERMINAL:
            e = await pin(ledger)
            await ledger.transition(e.entry_id, target)
        assert await ledger.unresolved_for_hydration() == [keep]
        await ledger.close()

    run(go())


def test_hydration_order_high_critical_first_then_created_at(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        a = await pin(ledger, reason=DeferReason.USER_PIN)
        b = await pin(ledger, reason=DeferReason.HIGH_CRITICAL_DEFERRED)
        c = await pin(ledger, reason=DeferReason.APPROVAL_TIMEOUT)
        d = await pin(ledger, reason=DeferReason.HIGH_CRITICAL_DEFERRED)
        e = await pin(ledger, reason=DeferReason.GATE_UNAVAILABLE)
        q = await ledger.create(
            message_id=None,
            proposal_id=None,
            bluf_headline="question?",
            csp_ref=None,
            defer_reason=DeferReason.CALIBRATION_QUESTION,
        )
        assert isinstance(q, LedgerEntry)
        result = await ledger.unresolved_for_hydration()
        assert [x.entry_id for x in result] == [
            x.entry_id for x in (b, d, a, c, e, q)
        ]
        await ledger.close()

    run(go())


def test_hydration_orders_by_created_at_not_insertion_when_clock_differs(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        entries = [await pin(ledger) for _ in range(5)]
        created = [e.created_at for e in entries]
        assert created == sorted(created)
        assert len(set(created)) == 5  # ties inside one millisecond are broken
        result = await ledger.unresolved_for_hydration()
        assert [e.created_at for e in result] == sorted(e.created_at for e in result)
        await ledger.close()

    run(go())


def test_hydration_with_frozen_clock_keeps_creation_order(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path, clock=lambda: 1000)
        entries = [await pin(ledger) for _ in range(4)]
        result = await ledger.unresolved_for_hydration()
        assert [e.entry_id for e in result] == [e.entry_id for e in entries]
        await ledger.close()

    run(go())


def test_hydrate_sends_one_call_per_entry_in_order(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        a = await pin(ledger)
        b = await pin(ledger, reason=DeferReason.HIGH_CRITICAL_DEFERRED)
        sent: list[LedgerEntry] = []

        async def send(entry: LedgerEntry) -> None:
            sent.append(entry)

        count = await ledger.hydrate(send)
        assert count == 2
        assert [e.entry_id for e in sent] == [b.entry_id, a.entry_id]
        await ledger.close()

    run(go())


def test_hydrate_empty_ledger(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        sent: list[LedgerEntry] = []
        assert await ledger.hydrate(sent.append) == 0
        assert sent == []
        await ledger.close()

    run(go())


# --------------------------------------------------------------------------- persistence (14.12)


def test_pinned_entries_survive_restart(tmp_path: Path) -> None:
    async def first() -> tuple[LedgerEntry, LedgerEntry]:
        ledger = new_ledger(tmp_path)
        a = await pin(ledger, reason=DeferReason.HIGH_CRITICAL_DEFERRED)
        b = await pin(ledger)
        await ledger.close()
        return a, b

    a, b = run(first())

    async def second() -> None:
        ledger = new_ledger(tmp_path)
        assert await ledger.unresolved_for_hydration() == [a, b]
        # still open entries can be resolved after the restart
        result = await ledger.transition(a.entry_id, LedgerStatus.RESOLVED)
        assert isinstance(result, LedgerEntry)
        await ledger.close()

    run(second())

    async def third() -> None:
        ledger = new_ledger(tmp_path)
        assert [e.entry_id for e in await ledger.unresolved_for_hydration()] == [b.entry_id]
        stored = await ledger.get(a.entry_id)
        assert stored is not None and stored.status is LedgerStatus.RESOLVED
        await ledger.close()

    run(third())


# --------------------------------------------------------------------------- wire form / callbacks (14.16)


def test_to_wire_is_json_ready(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        pid = uuid4()
        entry = await pin(ledger, proposal_id=pid, voice_note_transcript="memo")
        wire = entry.to_wire()
        assert wire == {
            "entry_id": str(entry.entry_id),
            "message_id": str(entry.message_id),
            "proposal_id": str(pid),
            "bluf_headline": "headline",
            "csp_ref": "csp-ref",
            "status": "PINNED_UNRESOLVED",
            "defer_reason": "USER_PIN",
            "voice_note_transcript": "memo",
            "created_at": entry.created_at,
            "resolved_at": None,
        }
        await ledger.close()

    run(go())


def test_on_update_called_for_creation_and_change_sync_and_async(tmp_path: Path) -> None:
    async def go() -> None:
        sync_seen: list[LedgerEntry] = []
        async_seen: list[LedgerEntry] = []

        async def on_async(entry: LedgerEntry) -> None:
            async_seen.append(entry)

        (tmp_path / "a").mkdir()
        l1 = new_ledger(tmp_path / "a", on_update=sync_seen.append)
        e = await pin(l1)
        changed = await l1.transition(e.entry_id, LedgerStatus.RESOLVED)
        assert sync_seen == [e, changed]
        await l1.close()

        (tmp_path / "b").mkdir()
        l2 = new_ledger(tmp_path / "b", on_update=on_async)
        e2 = await pin(l2)
        assert async_seen == [e2]
        await l2.close()

    run(go())


# --------------------------------------------------------------------------- write failure (14.4)


def _break_inserts(db: Path) -> None:
    raw_sql(
        db,
        "CREATE TRIGGER fail_insert BEFORE INSERT ON ledger_entries "
        "BEGIN SELECT RAISE(ABORT, 'disk full'); END",
    )


def _break_updates(db: Path) -> None:
    raw_sql(
        db,
        "CREATE TRIGGER fail_update BEFORE UPDATE ON ledger_entries "
        "BEGIN SELECT RAISE(ABORT, 'disk full'); END",
    )


def test_failed_creation_rolls_back_and_reports(tmp_path: Path) -> None:
    async def go() -> None:
        updates: list[LedgerEntry] = []
        failures: list[tuple[str, str]] = []
        ledger = new_ledger(
            tmp_path,
            on_update=updates.append,
            on_write_failed=lambda code, text: failures.append((code, text)),
        )
        await ledger.initialize()
        _break_inserts(tmp_path / "capme_l3.db")
        with pytest.raises(LedgerWriteFailed):
            await pin(ledger)
        assert updates == []
        assert [code for code, _ in failures] == [LEDGER_WRITE_FAILED]
        assert await ledger.unresolved_for_hydration() == []
        await ledger.close()

    run(go())


def test_failed_status_change_leaves_entry_unchanged(tmp_path: Path) -> None:
    async def go() -> None:
        updates: list[LedgerEntry] = []
        failures: list[str] = []

        async def failed(code: str, text: str) -> None:
            failures.append(code)

        ledger = new_ledger(tmp_path, on_update=updates.append, on_write_failed=failed)
        entry = await pin(ledger)
        updates.clear()
        _break_updates(tmp_path / "capme_l3.db")
        with pytest.raises(LedgerWriteFailed):
            await ledger.transition(entry.entry_id, LedgerStatus.RESOLVED)
        assert updates == []
        assert failures == [LEDGER_WRITE_FAILED]
        assert await ledger.get(entry.entry_id) == entry
        await ledger.close()

    run(go())


def test_ledger_usable_after_failed_write(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        await ledger.initialize()
        db = tmp_path / "capme_l3.db"
        _break_inserts(db)
        with pytest.raises(LedgerWriteFailed):
            await pin(ledger)
        raw_sql(db, "DROP TRIGGER fail_insert")
        entry = await pin(ledger)
        assert await ledger.get(entry.entry_id) == entry
        await ledger.close()

    run(go())


# --------------------------------------------------------------------------- supersession (14.9)


def test_supersede_threshold_is_point_nine(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        low, edge, high = await pin(ledger), await pin(ledger), await pin(ledger)
        scores = {low.entry_id: 0.89, edge.entry_id: 0.90, high.entry_id: 1.0}

        async def scorer(turn: str, entries: object) -> dict[UUID, float]:
            assert turn == "never mind, I decided"
            return scores

        changed = await ledger.supersede_by_turn("never mind, I decided", scorer)
        assert {e.entry_id for e in changed} == {edge.entry_id, high.entry_id}
        for e in changed:
            assert e.status is LedgerStatus.SUPERSEDED
            assert e.resolved_at is not None
        assert await ledger.get(low.entry_id) == low
        assert [e.entry_id for e in await ledger.unresolved_for_hydration()] == [low.entry_id]
        await ledger.close()

    run(go())


def test_supersede_missing_score_leaves_entry_open(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        entry = await pin(ledger)

        async def scorer(turn: str, entries: object) -> dict[UUID, float]:
            return {}

        assert await ledger.supersede_by_turn("hi", scorer) == []
        assert await ledger.get(entry.entry_id) == entry
        await ledger.close()

    run(go())


def test_supersede_batches_sixteen_entries_per_call(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        for _ in range(37):
            await pin(ledger)
        sizes: list[int] = []

        async def scorer(turn: str, entries: object) -> dict[UUID, float]:
            batch = list(entries)  # type: ignore[call-overload]
            sizes.append(len(batch))
            return {e.entry_id: 0.0 for e in batch}

        await ledger.supersede_by_turn("turn", scorer)
        assert sizes == [16, 16, 5]
        await ledger.close()

    run(go())


def test_supersede_with_no_open_entries_makes_no_call(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        calls: list[int] = []

        async def scorer(turn: str, entries: object) -> dict[UUID, float]:
            calls.append(1)
            return {}

        assert await ledger.supersede_by_turn("turn", scorer) == []
        assert calls == []
        await ledger.close()

    run(go())


def test_supersede_ignores_terminal_entries(tmp_path: Path) -> None:
    async def go() -> None:
        ledger = new_ledger(tmp_path)
        done = await pin(ledger)
        await ledger.transition(done.entry_id, LedgerStatus.RESOLVED)
        seen: list[UUID] = []

        async def scorer(turn: str, entries: object) -> dict[UUID, float]:
            seen.extend(e.entry_id for e in entries)  # type: ignore[attr-defined]
            return {}

        await ledger.supersede_by_turn("turn", scorer)
        assert seen == []
        stored = await ledger.get(done.entry_id)
        assert stored is not None and stored.status is LedgerStatus.RESOLVED
        await ledger.close()

    run(go())
