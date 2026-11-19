"""Double_Confirmation_Dialogue (design component 12; Req 13.11, 13.12, 13.16).

A MEDIUM proposal answered by voice needs two yes answers. The request is read, a first yes is
received, the change is read back, and a second yes must arrive in a later user turn that began
after the read-back ended. Transcripts with ``during_bot`` set, or received while the bot is
speaking, are ignored. A DECLINE is handled by the gate before the dialogue is consulted, so the
dialogue acts only on APPROVE.
"""

from __future__ import annotations

from collections.abc import Callable
from enum import StrEnum
from typing import Any, Protocol

DEADLINE_S = 60.0


class Decision(StrEnum):
    APPROVE = "APPROVE"
    DECLINE = "DECLINE"
    OTHER = "OTHER"


class DialogueState(StrEnum):
    READING_REQUEST = "READING_REQUEST"
    AWAIT_FIRST_YES = "AWAIT_FIRST_YES"
    READING_BACK = "READING_BACK"
    AWAIT_SECOND_YES = "AWAIT_SECOND_YES"
    EXECUTED = "EXECUTED"
    DECLINED = "DECLINED"
    TIMED_OUT = "TIMED_OUT"


class DialogueAudio(Protocol):
    async def say(self, text: str, key: str) -> Any: ...
    def is_bot_speaking(self) -> bool: ...
    def current_turn_seq(self) -> int: ...


class Clock(Protocol):
    def monotonic(self) -> float: ...


class DoubleConfirmation:
    def __init__(
        self, p: Any, audio: DialogueAudio, clock: Clock, describe: Callable[[Any], str] | None = None
    ) -> None:
        self.proposal = p
        self._audio = audio
        self._clock = clock
        #: What is read out for the change. The default is the raw before and after of the proposal; an
        #: agent proposal passes its plain gist instead (its before and after are digests).
        self._describe = describe
        self.state = DialogueState.READING_REQUEST
        self.turn_seq_at_end: int | None = None
        self.readback_end_at: float | None = None

    @property
    def request_key(self) -> str:
        return f"{self.proposal.proposal_id}:req"

    @property
    def readback_key(self) -> str:
        return f"{self.proposal.proposal_id}:readback"

    @property
    def terminal(self) -> bool:
        return self.state in {
            DialogueState.EXECUTED,
            DialogueState.DECLINED,
            DialogueState.TIMED_OUT,
        }

    async def start(self) -> None:
        p = self.proposal
        what = self._describe(p) if self._describe is not None else f"{p.target_resource}: {p.state_before} to {p.state_after}"
        await self._audio.say(f"{what}. Say yes to continue.", self.request_key)

    async def on_transcript_answer(self, decision: Decision, t: Any) -> None:
        if self.terminal:
            return
        if t.during_bot or self._audio.is_bot_speaking():
            return
        if decision != Decision.APPROVE:
            return
        if self.state is DialogueState.AWAIT_FIRST_YES:
            self.state = DialogueState.READING_BACK
            p = self.proposal
            what = (
                self._describe(p)
                if self._describe is not None
                else f"{p.target_resource} from {p.state_before} to {p.state_after}"
            )
            await self._audio.say(f"Confirm: {what}. Say yes again to apply.", self.readback_key)
        elif self.state is DialogueState.AWAIT_SECOND_YES:
            if self._second_window_expired():
                self.state = DialogueState.TIMED_OUT
                return
            if self.turn_seq_at_end is not None and t.turn_seq > self.turn_seq_at_end:
                self.state = DialogueState.EXECUTED

    async def on_bot_stopped(self, key: str) -> None:
        if self.terminal:
            return
        if key == self.request_key and self.state is DialogueState.READING_REQUEST:
            self.state = DialogueState.AWAIT_FIRST_YES
        elif key == self.readback_key and self.state is DialogueState.READING_BACK:
            self.turn_seq_at_end = self._audio.current_turn_seq()
            self.readback_end_at = self._clock.monotonic()
            self.state = DialogueState.AWAIT_SECOND_YES

    async def on_deadline(self) -> None:
        if not self.terminal:
            self.state = DialogueState.TIMED_OUT

    def _second_window_expired(self) -> bool:
        if self.readback_end_at is None:
            return False
        return self._clock.monotonic() - self.readback_end_at > DEADLINE_S
