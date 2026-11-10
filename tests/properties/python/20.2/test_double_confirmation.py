"""Locked Hypothesis harness for task 20.2, Property 26.

Property IR, derived from Requirements 13.11, 13.12, and 13.16:

* A medium voice approval starts in READING_REQUEST, advances to
  AWAIT_FIRST_YES only after the request utterance stops, and starts the
  read-back only after an accepted first yes.
* A transcript marked during_bot, or any transcript received while the audio
  adapter reports bot speech, is an observational no-op in every dialogue
  state.
* The read-back stop records the adapter's current turn sequence.  A second
  yes is accepted only from a later turn, with turn_seq greater than that
  recorded value, and only after the read-back has stopped.
* A deadline in either waiting phase reaches TIMED_OUT and cannot execute the
  proposal.  No second yes accepted after the read-back deadline is valid.

The tests use only the public dialogue protocol from design component 12.  The
fake audio adapter is deliberately small and supplies no classifier behavior.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

from hypothesis import given, settings, strategies as st

from capme.hitl import dialogue as dialogue_module


DoubleConfirmation = dialogue_module.DoubleConfirmation
DialogueState = dialogue_module.DialogueState


@dataclass
class _Proposal:
    proposal_id: str = "proposal-20-2"
    target_resource: str = "prod/db/users"
    state_before: str = "before-summary"
    state_after: str = "after-summary"
    target_scope: str = "prod/db/users"


class _Audio:
    def __init__(self) -> None:
        self.speaking = False
        self.turn_seq = 0
        self.utterances: list[tuple[str, str]] = []

    async def say(self, text: str, key: str) -> bool:
        self.utterances.append((key, text))
        return True

    def is_bot_speaking(self) -> bool:
        return self.speaking

    def current_turn_seq(self) -> int:
        return self.turn_seq


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    def time(self) -> float:
        return self.now


def _new_dialogue() -> tuple[Any, _Audio, _Clock]:
    audio = _Audio()
    clock = _Clock()
    dialogue = DoubleConfirmation(_Proposal(), audio, clock)
    return dialogue, audio, clock


def _state(dialogue: Any) -> Any:
    return getattr(dialogue, "state")


def _state_value(dialogue: Any) -> str:
    value = _state(dialogue)
    return str(getattr(value, "value", value))


def _decision(*names: str) -> Any:
    """Use the implementation's public decision enum when it exposes one."""
    for enum_name in ("Decision", "AnswerDecision"):
        enum = getattr(dialogue_module, enum_name, None)
        if enum is None:
            continue
        for name in names:
            member = getattr(enum, name, None)
            if member is not None:
                return member
    return names[0]


_APPROVE = _decision("APPROVE", "YES", "ACCEPT")
_DECLINE = _decision("DECLINE", "NO", "REJECT")
_OTHER = _decision("OTHER", "UNKNOWN", "NO_MATCH")


def _transcript(*, turn_seq: int, during_bot: bool = False) -> Any:
    return SimpleNamespace(turn_seq=turn_seq, during_bot=during_bot)


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


@settings(max_examples=80, deadline=None)
@given(
    st.lists(
        st.fixed_dictionaries(
            {
                "turn_seq": st.integers(min_value=-10, max_value=30),
                "during_bot": st.booleans(),
            }
        ),
        min_size=1,
        max_size=30,
    )
)
def test_bot_time_transcripts_are_ignored_in_every_waiting_phase(
    transcript_data: list[dict[str, Any]],
) -> None:
    """Req 13.12: bot-time speech cannot advance the dialogue."""

    async def scenario() -> None:
        dialogue, audio, _clock = _new_dialogue()
        await dialogue.start()
        assert _state_value(dialogue) == "READING_REQUEST"

        audio.speaking = True
        for item in transcript_data:
            before = _state(dialogue)
            await dialogue.on_transcript_answer(
                _APPROVE,
                _transcript(
                    turn_seq=item["turn_seq"],
                    during_bot=item["during_bot"],
                ),
            )
            assert _state(dialogue) is before
        assert _state_value(dialogue) == "READING_REQUEST"

        audio.speaking = False
        await dialogue.on_bot_stopped("proposal-20-2:req")
        assert _state_value(dialogue) == "AWAIT_FIRST_YES"

        await dialogue.on_transcript_answer(
            _APPROVE,
            _transcript(turn_seq=1),
        )
        assert _state_value(dialogue) == "READING_BACK"

        audio.speaking = True
        for item in transcript_data:
            before = _state(dialogue)
            await dialogue.on_transcript_answer(
                _APPROVE,
                _transcript(
                    turn_seq=item["turn_seq"],
                    during_bot=item["during_bot"],
                ),
            )
            assert _state(dialogue) is before
        assert _state_value(dialogue) == "READING_BACK"

    _run(scenario())


@settings(max_examples=100, deadline=None)
@given(
    first_turn=st.integers(min_value=-20, max_value=20),
    readback_turn=st.integers(min_value=-20, max_value=20),
    events=st.lists(
        st.fixed_dictionaries(
            {
                "decision": st.sampled_from(("approve", "decline", "other")),
                "turn_seq": st.integers(min_value=-30, max_value=40),
                "during_bot": st.booleans(),
                "speaking": st.booleans(),
            }
        ),
        min_size=1,
        max_size=35,
    ),
)
def test_second_yes_requires_a_later_turn_after_readback(
    first_turn: int,
    readback_turn: int,
    events: list[dict[str, Any]],
) -> None:
    """Req 13.11/13.16: only a later, post-read-back yes executes."""

    async def scenario() -> None:
        dialogue, audio, _clock = _new_dialogue()
        await dialogue.start()
        await dialogue.on_bot_stopped("proposal-20-2:req")
        assert _state_value(dialogue) == "AWAIT_FIRST_YES"

        await dialogue.on_transcript_answer(
            _APPROVE,
            _transcript(turn_seq=first_turn),
        )
        assert _state_value(dialogue) == "READING_BACK"

        audio.turn_seq = readback_turn
        await dialogue.on_bot_stopped("proposal-20-2:readback")
        assert _state_value(dialogue) == "AWAIT_SECOND_YES"
        assert getattr(dialogue, "turn_seq_at_end") == readback_turn

        executed = False
        for event in events:
            audio.speaking = event["speaking"]
            decision = {
                "approve": _APPROVE,
                "decline": _DECLINE,
                "other": _OTHER,
            }[event["decision"]]
            await dialogue.on_transcript_answer(
                decision,
                _transcript(
                    turn_seq=event["turn_seq"],
                    during_bot=event["during_bot"],
                ),
            )

            if (
                not executed
                and event["decision"] == "approve"
                and not event["during_bot"]
                and not event["speaking"]
                and event["turn_seq"] > readback_turn
            ):
                executed = True
                assert _state_value(dialogue) == "EXECUTED"
            elif not executed:
                assert _state_value(dialogue) == "AWAIT_SECOND_YES"
            else:
                assert _state_value(dialogue) == "EXECUTED"

    _run(scenario())


@settings(max_examples=60, deadline=None)
@given(
    first_turn=st.integers(min_value=-20, max_value=20),
    readback_turn=st.integers(min_value=-20, max_value=20),
)
def test_deadline_in_each_confirmation_waiting_phase_times_out(
    first_turn: int,
    readback_turn: int,
) -> None:
    """Req 13.16: a missed first or second answer is deferred, not executed."""

    async def scenario() -> None:
        dialogue, audio, _clock = _new_dialogue()
        await dialogue.start()
        await dialogue.on_deadline()
        assert _state_value(dialogue) == "TIMED_OUT"

        dialogue, audio, _clock = _new_dialogue()
        await dialogue.start()
        await dialogue.on_bot_stopped("proposal-20-2:req")
        await dialogue.on_transcript_answer(
            _APPROVE,
            _transcript(turn_seq=first_turn),
        )
        audio.turn_seq = readback_turn
        await dialogue.on_bot_stopped("proposal-20-2:readback")
        assert _state_value(dialogue) == "AWAIT_SECOND_YES"

        await dialogue.on_deadline()
        assert _state_value(dialogue) == "TIMED_OUT"
        await dialogue.on_transcript_answer(
            _APPROVE,
            _transcript(turn_seq=readback_turn + 1),
        )
        assert _state_value(dialogue) == "TIMED_OUT"

    _run(scenario())


def test_dialogue_uses_distinct_request_and_readback_utterance_keys() -> None:
    """Req 13.11: request and read-back are separate bot utterances."""

    async def scenario() -> None:
        dialogue, audio, _clock = _new_dialogue()
        await dialogue.start()
        assert audio.utterances[0][0] == "proposal-20-2:req"

        await dialogue.on_bot_stopped("proposal-20-2:req")
        await dialogue.on_transcript_answer(
            _APPROVE,
            _transcript(turn_seq=1),
        )
        assert audio.utterances[1][0] == "proposal-20-2:readback"
        assert audio.utterances[1][0] != audio.utterances[0][0]
        assert "prod/db/users" in audio.utterances[1][1]

    _run(scenario())
