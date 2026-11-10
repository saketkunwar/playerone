"""Vanilla tests for the Double_Confirmation_Dialogue (task 20.2; Req 13.11, 13.12, 13.16)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

from capme.hitl.dialogue import (
    DEADLINE_S,
    Decision,
    DialogueState,
    DoubleConfirmation,
)


class FakeAudio:
    def __init__(self) -> None:
        self.said: list[tuple[str, str]] = []
        self.speaking = False
        self.turn_seq = 0

    async def say(self, text: str, key: str) -> None:
        self.said.append((text, key))

    def is_bot_speaking(self) -> bool:
        return self.speaking

    def current_turn_seq(self) -> int:
        return self.turn_seq


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now


def make() -> tuple[DoubleConfirmation, FakeAudio, FakeClock]:
    p = SimpleNamespace(
        proposal_id="p1", target_resource="svc/x", state_before="off", state_after="on"
    )
    audio, clock = FakeAudio(), FakeClock()
    return DoubleConfirmation(p, audio, clock), audio, clock


def tr(seq: int, during_bot: bool = False) -> Any:
    return SimpleNamespace(turn_seq=seq, during_bot=during_bot)


def run(coro: Any) -> Any:
    return asyncio.run(coro)


async def to_first_yes(d: DoubleConfirmation) -> None:
    await d.start()
    await d.on_bot_stopped(d.request_key)


async def to_await_second(d: DoubleConfirmation, audio: FakeAudio, seq_end: int = 2) -> None:
    await to_first_yes(d)
    await d.on_transcript_answer(Decision.APPROVE, tr(1))
    audio.turn_seq = seq_end
    await d.on_bot_stopped(d.readback_key)


def test_start_reads_request() -> None:
    d, audio, _ = make()
    run(d.start())
    assert audio.said[0][1] == "p1:req"
    assert d.state is DialogueState.READING_REQUEST


def test_request_end_awaits_first_yes() -> None:
    d, _, _ = make()
    run(to_first_yes(d))
    assert d.state is DialogueState.AWAIT_FIRST_YES


def test_first_yes_triggers_readback() -> None:
    d, audio, _ = make()

    async def go() -> None:
        await to_first_yes(d)
        await d.on_transcript_answer(Decision.APPROVE, tr(1))

    run(go())
    assert d.state is DialogueState.READING_BACK
    text, key = audio.said[-1]
    assert key == "p1:readback"
    assert text == "Confirm: svc/x from off to on. Say yes again to apply."


def test_readback_end_records_turn_seq() -> None:
    d, audio, _ = make()
    run(to_await_second(d, audio, seq_end=5))
    assert d.state is DialogueState.AWAIT_SECOND_YES
    assert d.turn_seq_at_end == 5


def test_full_flow_executes() -> None:
    d, audio, _ = make()

    async def go() -> None:
        await to_await_second(d, audio, seq_end=2)
        await d.on_transcript_answer(Decision.APPROVE, tr(3))

    run(go())
    assert d.state is DialogueState.EXECUTED


def test_second_yes_same_or_earlier_turn_rejected() -> None:
    for seq in (1, 2):
        d, audio, _ = make()

        async def go() -> None:
            await to_await_second(d, audio, seq_end=2)
            await d.on_transcript_answer(Decision.APPROVE, tr(seq))

        run(go())
        assert d.state is DialogueState.AWAIT_SECOND_YES


def test_during_bot_transcript_ignored() -> None:
    d, _, _ = make()

    async def go() -> None:
        await to_first_yes(d)
        await d.on_transcript_answer(Decision.APPROVE, tr(1, during_bot=True))

    run(go())
    assert d.state is DialogueState.AWAIT_FIRST_YES


def test_transcript_while_bot_speaking_ignored() -> None:
    d, audio, _ = make()

    async def go() -> None:
        await to_first_yes(d)
        audio.speaking = True
        await d.on_transcript_answer(Decision.APPROVE, tr(1))

    run(go())
    assert d.state is DialogueState.AWAIT_FIRST_YES


def test_bot_time_second_yes_ignored() -> None:
    d, audio, _ = make()

    async def go() -> None:
        await to_await_second(d, audio)
        await d.on_transcript_answer(Decision.APPROVE, tr(9, during_bot=True))
        audio.speaking = True
        await d.on_transcript_answer(Decision.APPROVE, tr(9))

    run(go())
    assert d.state is DialogueState.AWAIT_SECOND_YES


def test_non_approve_answers_do_not_advance() -> None:
    d, _, _ = make()

    async def go() -> None:
        await to_first_yes(d)
        await d.on_transcript_answer(Decision.OTHER, tr(1))
        await d.on_transcript_answer(Decision.DECLINE, tr(2))

    run(go())
    assert d.state is DialogueState.AWAIT_FIRST_YES


def test_yes_before_request_finished_ignored() -> None:
    d, _, _ = make()

    async def go() -> None:
        await d.start()
        await d.on_transcript_answer(Decision.APPROVE, tr(1))

    run(go())
    assert d.state is DialogueState.READING_REQUEST


def test_second_yes_within_deadline_ok() -> None:
    d, audio, clock = make()

    async def go() -> None:
        await to_await_second(d, audio)
        clock.now += DEADLINE_S
        await d.on_transcript_answer(Decision.APPROVE, tr(3))

    run(go())
    assert d.state is DialogueState.EXECUTED


def test_second_yes_after_deadline_times_out() -> None:
    d, audio, clock = make()

    async def go() -> None:
        await to_await_second(d, audio)
        clock.now += DEADLINE_S + 0.1
        await d.on_transcript_answer(Decision.APPROVE, tr(3))

    run(go())
    assert d.state is DialogueState.TIMED_OUT


def test_on_deadline_times_out() -> None:
    d, _, _ = make()
    run(to_first_yes(d))
    run(d.on_deadline())
    assert d.state is DialogueState.TIMED_OUT


def test_terminal_state_is_sticky() -> None:
    d, audio, _ = make()

    async def go() -> None:
        await to_await_second(d, audio)
        await d.on_transcript_answer(Decision.APPROVE, tr(3))
        await d.on_deadline()
        await d.on_transcript_answer(Decision.APPROVE, tr(4))
        await d.on_bot_stopped(d.readback_key)

    run(go())
    assert d.state is DialogueState.EXECUTED


def test_wrong_key_does_not_advance() -> None:
    d, _, _ = make()

    async def go() -> None:
        await d.start()
        await d.on_bot_stopped("other:req")

    run(go())
    assert d.state is DialogueState.READING_REQUEST
