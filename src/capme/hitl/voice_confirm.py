"""Voice approval of a MEDIUM proposal (Req 13.11, 13.12): the engine's Double_Confirmation_Dialogue, connected.

The request has already been shown and read as the approval CSP, so a dialogue starts at AWAIT_FIRST_YES.
The first spoken approve makes the dialogue read the change back (``say``); the read-back reaches the
client as a ``notice``; and an approve in a LATER user turn (a later ``voice.transcript``, so a higher
``turn_seq``) is the second yes that executes. A decline never reaches this class: the gate declines first.

The client speaks with its own engine and listens only once it has finished, so "the read-back ended" is
taken as soon as it has been sent. ``say`` is a callable, so the class does not know the transport.
"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from typing import Any
from uuid import UUID

from capme.hitl.dialogue import Decision, DialogueState, DoubleConfirmation

__all__ = ["VOICE_CONFIRM_CODE", "VoiceConfirmations"]

VOICE_CONFIRM_CODE = "VOICE_CONFIRM"

Say = Callable[[str, str], Awaitable[None]]


class _Clock:
    def monotonic(self) -> float:
        return time.monotonic()


class _Audio:
    """The ``DialogueAudio`` of a client that speaks for itself."""

    def __init__(self, say: Say, seq: Callable[[], int]) -> None:
        self._say = say
        self._seq = seq

    async def say(self, text: str, key: str) -> None:
        if key.endswith(":req"):
            return  # the request was already presented as the approval CSP
        await self._say(text, key)

    def is_bot_speaking(self) -> bool:
        return False

    def current_turn_seq(self) -> int:
        return self._seq()


class VoiceConfirmations:
    def __init__(self, say: Say, seq: Callable[[], int]) -> None:
        self._audio = _Audio(say, seq)
        self._seq = seq
        self._what: dict[UUID, tuple[Any, str]] = {}
        self._dialogues: dict[UUID, DoubleConfirmation] = {}

    async def register(self, proposal: Any, what: str) -> None:
        """Start the dialogue of ``proposal``; ``what`` is the plain gist that is read back."""
        pid: UUID = proposal.proposal_id
        self._what[pid] = (proposal, what)
        await self._start(pid)

    async def _start(self, pid: UUID) -> DoubleConfirmation:
        proposal, what = self._what[pid]
        dialogue = DoubleConfirmation(proposal, self._audio, _Clock(), describe=lambda _p: what)
        self._dialogues[pid] = dialogue
        await dialogue.start()  # the request text is not sent (see _Audio.say) ...
        await dialogue.on_bot_stopped(dialogue.request_key)  # ... and counts as read
        return dialogue

    def pending_readback(self, pid: UUID | None) -> str | None:
        """The read-back the next spoken yes confirms, or None when no read-back has been given."""
        dialogue = self._dialogues.get(pid) if pid is not None else None
        if dialogue is None or dialogue.state is not DialogueState.AWAIT_SECOND_YES:
            return None
        return f"Confirm: {self._what[dialogue.proposal.proposal_id][1]}. Say yes again to apply."

    def has(self, pid: UUID | None) -> bool:
        return pid is not None and pid in self._what

    async def approve(self, pid: UUID) -> bool:
        """A spoken approve. True when it was the second yes, so the change may be executed."""
        dialogue = self._dialogues.get(pid)
        if dialogue is None or dialogue.terminal:
            dialogue = await self._start(pid)  # a lapsed or finished dialogue starts over
        await dialogue.on_transcript_answer(Decision.APPROVE, SimpleNamespace(during_bot=False, turn_seq=self._seq()))
        if dialogue.state is DialogueState.READING_BACK:
            await dialogue.on_bot_stopped(dialogue.readback_key)
            return False
        if dialogue.state is DialogueState.EXECUTED:
            self.forget(pid)
            return True
        return False

    def forget(self, pid: UUID | None) -> None:
        if pid is not None:
            self._what.pop(pid, None)
            self._dialogues.pop(pid, None)
