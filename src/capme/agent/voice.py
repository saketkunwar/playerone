"""Agent voice: read-back controller, fixed acknowledgements, intents and
the kinetic milestone scheduler (A14; Req 15.1 to 15.5, 15.7; Property A21).

No model call is made here. Every spoken string comes from a fixed template.
Streamed agent text (MESSAGE_CHUNK) is never passed to ``say``.
"""

from __future__ import annotations

import asyncio
import inspect
import time
from collections.abc import Awaitable, Callable
from typing import Any

from capme.agent.facts import TurnFacts

__all__ = [
    "ACKS",
    "MILESTONE_SPACING_S",
    "PRESENTER_WAIT_S",
    "READBACK_DELAY_S",
    "MilestoneScheduler",
    "ReadBackController",
    "ack_for_turn",
    "agent_intent",
    "direct_backend_fallback",
    "facts_sentence",
    "permission_text",
    "status_sentence",
    "turn_end_text",
]

READBACK_DELAY_S = 2.0
MILESTONE_SPACING_S = 15.0
PRESENTER_WAIT_S = 20.0
ACKS: tuple[str, ...] = ("On it.", "Working on it.", "Started.")

PRIORITY_KINDS = frozenset({"PERMISSION_REQUEST", "UNGATED"})
ORDINARY_KINDS = frozenset(
    {"TURN_END", "STALLED", "FAILED", "BUDGET_WARNING", "BUDGET_EXHAUSTED"}
)

_APPROVE = frozenset({"approve", "yes approve", "approve it"})
_DECLINE = frozenset({"decline", "deny", "reject"})
_PIN = frozenset({"pin for desk", "pin it for desk", "pin this for desk"})


def ack_for_turn(turn_index: int) -> str:
    """Deterministic acknowledgement (Req 15.2)."""
    return ACKS[turn_index % len(ACKS)]


def _plural(n: int, noun: str) -> str:
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def facts_sentence(facts: TurnFacts) -> str:
    """Fixed-template Turn_Facts sentence."""
    files = _plural(len(facts.files), "file") + " changed"
    approvals = _plural(
        sum(1 for a in facts.actions if a.outcome == "ALLOWED"), "approval"
    )
    if not facts.checks:
        tests = "tests not run"
    elif any(c.exit_code not in (0, None) or c.stale for c in facts.checks):
        tests = "tests failing"
    else:
        tests = "tests passing"
    return f"Turn done. {files}, {approvals}, {tests}."


def status_sentence(session_status: str, facts: TurnFacts | None) -> str:
    status = str(getattr(session_status, "value", session_status)).lower()
    base = f"Session {status}."
    return base if facts is None else f"{base} {facts_sentence(facts)}"


def permission_text(tier: str, summary: str) -> str:
    return f"{tier} approval: {summary}"


def turn_end_text(
    bluf_headline: str | None,
    facts: TurnFacts,
    *,
    seconds_since_turn_end: float,
) -> str:
    """Presenter headline if released within 20 s, else the facts template."""
    if bluf_headline and seconds_since_turn_end <= PRESENTER_WAIT_S:
        return bluf_headline
    return facts_sentence(facts)


def agent_intent(text: str) -> str | None:
    """Map an utterance to an agent intent while a session is open (Req 15.5)."""
    from capme.voice.intent import is_stop_phrase

    norm = " ".join(text.lower().strip(" .!?,").split())
    if is_stop_phrase(text):
        return "cancel"
    if norm == "status":
        return "status"
    if norm in _APPROVE:
        return "approve"
    if norm in _DECLINE:
        return "decline"
    if norm in _PIN:
        return "pin"
    return None


async def _await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


def _field(event: Any, *names: str) -> Any:
    for name in names:
        value = getattr(event, name, None)
        if value is not None:
            return value
    return None


class MilestoneScheduler:
    """Kinetic milestone spacing (Req 15.3, 15.4; Property A21).

    PERMISSION_REQUEST and UNGATED are spoken at once, in arrival order.
    Other milestones are spaced at least 15 s apart; only the latest pending
    one is kept. Anything else (including MESSAGE_CHUNK) is dropped.
    ``say`` may be sync or async; ``flush``/``tick`` releases a due pending
    milestone.
    """

    def __init__(
        self,
        say: Callable[..., Any] | None = None,
        clock: Callable[[], float] | None = None,
        *,
        voice_gateway: Any = None,
        gateway: Any = None,
    ) -> None:
        sink = voice_gateway if voice_gateway is not None else gateway
        if say is None and sink is None:
            raise TypeError("MilestoneScheduler needs a say callable or gateway")
        if say is None and not hasattr(sink, "say"):
            # A bare callable passed positionally as the gateway.
            say = sink
            sink = None
        self._say: Callable[..., Any] = say if say is not None else sink.say
        self._clock: Callable[[], float] = clock if clock is not None else time.monotonic
        self._last_ordinary: float | None = None
        self._pending: str | None = None
        self._outbox: list[str] = []

    @property
    def pending(self) -> str | None:
        return self._pending

    @property
    def next_due_at(self) -> float | None:
        if self._pending is None or self._last_ordinary is None:
            return None
        return self._last_ordinary + MILESTONE_SPACING_S

    def enqueue(self, event: Any, now: float | None = None) -> None:
        """Accept a milestone. Speech is released by ``flush``-style calls
        and immediately for priority kinds."""
        t = self._clock() if now is None else now
        kind = str(_field(event, "kind", "event_type", "type", "milestone_type"))
        text = str(_field(event, "text", "content") or "")
        self._release_due(t)
        if kind in PRIORITY_KINDS:
            self._outbox.append(text)
        elif kind in ORDINARY_KINDS:
            if self._last_ordinary is None or t - self._last_ordinary >= MILESTONE_SPACING_S:
                self._outbox.append(text)
                self._last_ordinary = t
                self._pending = None
            else:
                self._pending = text
        self._drain()

    schedule = submit = enqueue

    def flush(self, now: float | None = None) -> None:
        t = self._clock() if now is None else now
        self._release_due(t)
        self._drain()

    tick = flush

    def _release_due(self, t: float) -> None:
        due = self.next_due_at
        if due is not None and t >= due and self._pending is not None:
            self._outbox.append(self._pending)
            self._pending = None
            self._last_ordinary = t

    def _drain(self) -> None:
        while self._outbox:
            text = self._outbox.pop(0)
            result = self._say(text)
            if inspect.isawaitable(result):
                try:
                    loop = asyncio.get_running_loop()
                except RuntimeError:
                    asyncio.run(_await(result))
                else:
                    loop.create_task(_await(result))


class ReadBackController:
    """Read-back and delayed send of a voice prompt (Req 15.1, 15.2)."""

    def __init__(
        self,
        *,
        say: Callable[..., Awaitable[Any] | Any],
        submit_prompt: Callable[[str], Awaitable[Any] | Any],
        session_id: str,
        turn_index: Callable[[], int] = lambda: 0,
        delay_s: float = READBACK_DELAY_S,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    ) -> None:
        self._say = say
        self._submit = submit_prompt
        self._sid = session_id
        self._turn_index = turn_index
        self._delay = delay_s
        self._sleep = sleep
        self.pending: str | None = None
        self._generation = 0

    async def on_transcript(self, text: str) -> str:
        """Returns "cancelled", "sent" or "superseded"."""
        from capme.voice.intent import is_stop_phrase

        if self.pending is not None and is_stop_phrase(text):
            self.pending = None
            self._generation += 1
            await _await(self._say("Cancelled."))
            return "cancelled"
        self._generation += 1
        gen = self._generation
        self.pending = text
        await _await(self._say(f"Sending: {text}", key=f"readback:{self._sid}"))
        await self._sleep(self._delay)
        if self.pending is None or gen != self._generation:
            return "superseded" if self.pending is not None else "cancelled"
        prompt, self.pending = self.pending, None
        await _await(self._submit(prompt))
        await _await(self._say(ack_for_turn(self._turn_index()), key="ack"))
        return "sent"


async def direct_backend_fallback(
    text: str,
    *,
    session_open: bool,
    last_project: Any,
    direct_turn: Callable[[Any, str], Awaitable[Any] | Any],
) -> Any:
    """With no Agent_Session open, answer through the last-used Project's
    Direct_Backend (Req 15.7). Returns None if a session is open."""
    if session_open or last_project is None:
        return None
    return await _await(direct_turn(last_project, text))
