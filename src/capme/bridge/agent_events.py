"""Agent events on the Wire_Protocol (capme-agent-frontend component A13; Req 6, 9.11, 16.3).

Payload models for the agent events, the registry that maps event names to them,
``agent.subscribe`` replay from L3, the MESSAGE_CHUNK/THOUGHT_CHUNK coalescer,
``hitl.request.withdrawn`` fan-out and ``desk.open.request`` to ``desk.open`` fan-out.

The envelope, ack, journal and deduplication rules are those of ``capme.bridge.envelope``
and ``capme.bridge.journal``; this module adds only event types (protocol version unchanged).
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import json
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from enum import Enum
from typing import Annotated, Any, Literal, Protocol, Self
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StringConstraints,
    model_validator,
)

from capme.agent.models import AgentEvent, AgentEventKind
from capme.agent.projects import Backend
from capme.csp.models import RiskTierName, Surface
from capme.memory.l3 import L3Store

NonEmpty = Annotated[str, StringConstraints(min_length=1)]

MAX_CHUNK_ENVELOPES_PER_SECOND = 10
CHUNK_KINDS: frozenset[str] = frozenset({"MESSAGE_CHUNK", "THOUGHT_CHUNK"})


class _Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- backend to client (Req 6.2) ---------------------------------------------------------


class ProjectListEvent(_Payload):
    projects: list[dict[str, JsonValue]]


class AgentSessionEvent(_Payload):
    session: dict[str, JsonValue]


class AgentEventEnvelope(_Payload):
    """``agent.event``: one stored Agent_Event; ``event`` is its JSON form."""

    agent_session_id: UUID
    seq: Annotated[int, Field(ge=1)]
    event: dict[str, JsonValue]


class AgentFactsEvent(_Payload):
    agent_session_id: UUID
    turn_index: Annotated[int, Field(ge=0)]
    facts: dict[str, JsonValue]


class DeskOpen(_Payload):
    agent_session_id: UUID
    turn_index: Annotated[int, Field(ge=0)]


# --- client to backend (Req 6.3) ---------------------------------------------------------


class AgentPrompt(_Payload):
    agent_session_id: UUID
    text: str
    input: Literal["TEXT", "VOICE"]


ControlAction = Literal["start", "cancel", "cancel_and_clear", "set_mode", "resume", "close"]


class AgentControl(_Payload):
    """``agent.control``.

    The model rejects combinations that are never valid: a session id on ``start``,
    ``project_id`` or ``backend`` on any other action, and ``set_mode`` without a ``mode``.
    ``project_id`` for ``start`` and ``agent_session_id`` for the other actions are enforced by
    ``require_complete``, which the dispatcher calls before acting.
    """

    action: ControlAction
    agent_session_id: UUID | None = None
    project_id: NonEmpty | None = None
    backend: Backend | None = None
    mode: NonEmpty | None  # required on the wire; null unless action is set_mode

    @model_validator(mode="after")
    def _fields_match_action(self) -> Self:
        if self.action == "start":
            if self.agent_session_id is not None:
                raise ValueError("agent_session_id must be null for start")
        elif self.project_id is not None or self.backend is not None:
            raise ValueError("project_id and backend are only allowed for start")
        if self.action == "set_mode" and self.mode is None:
            raise ValueError("mode is required for set_mode")
        return self

    def require_complete(self) -> Self:
        """Raise ValueError unless the fields the action needs are all present."""
        if self.action == "start":
            if self.project_id is None:
                raise ValueError("project_id is required for start")
        elif self.agent_session_id is None:
            raise ValueError(f"agent_session_id is required for {self.action}")
        return self


class AgentSubscribe(_Payload):
    agent_session_id: UUID
    from_seq: Annotated[int, Field(ge=1)]


class DeskOpenRequest(_Payload):
    agent_session_id: UUID
    turn_index: Annotated[int, Field(ge=0)]


# --- HITL extensions (Req 6.4, 9.11) -----------------------------------------------------


class HitlRequestEvent(_Payload):
    """``hitl.request`` with the optional ``agent_session_id`` and ``action`` (Req 6.4).

    ``message_id`` is always on the wire; it may be null only when ``agent_session_id`` is set.
    """

    proposal_id: UUID
    message_id: UUID | None
    risk_tier: RiskTierName
    reversible: Annotated[float, Field(ge=0, le=1)]
    summary: str
    allowed_surfaces: list[Surface]
    agent_session_id: UUID | None = None
    action: dict[str, JsonValue] | None = None  # {kind, target_resource, target_scope, view}

    @model_validator(mode="after")
    def _null_message_id_needs_agent_session(self) -> Self:
        if self.message_id is None and self.agent_session_id is None:
            raise ValueError("message_id may be null only when agent_session_id is present")
        return self


class HitlRequestWithdrawn(_Payload):
    proposal_id: UUID
    agent_session_id: UUID | None = None


EVENT_REGISTRY: dict[str, type[_Payload]] = {
    "project.list": ProjectListEvent,
    "agent.session": AgentSessionEvent,
    "agent.event": AgentEventEnvelope,
    "agent.facts": AgentFactsEvent,
    "desk.open": DeskOpen,
    "agent.prompt": AgentPrompt,
    "agent.control": AgentControl,
    "agent.subscribe": AgentSubscribe,
    "desk.open.request": DeskOpenRequest,
    "hitl.request": HitlRequestEvent,
    "hitl.request.withdrawn": HitlRequestWithdrawn,
}

AGENT_INBOUND_TYPES: frozenset[str] = frozenset(
    {"agent.prompt", "agent.control", "agent.subscribe", "desk.open.request"}
)

# --- replay and coalescing ---------------------------------------------------------------

StoredEvent = AgentEvent | Mapping[str, Any]


def _seq_of(event: StoredEvent) -> int:
    if isinstance(event, Mapping):
        return int(event["seq"])
    return event.seq


def _kind_of(event: StoredEvent) -> str:
    raw = event["kind"] if isinstance(event, Mapping) else event.kind
    return str(raw.value if isinstance(raw, Enum) else raw)


def _payload_of(event: StoredEvent) -> dict[str, Any]:
    raw = event["payload"] if isinstance(event, Mapping) else event.payload
    return dict(raw)


def _with_payload(event: StoredEvent, payload: dict[str, Any]) -> StoredEvent:
    if isinstance(event, Mapping):
        return {**event, "payload": payload}
    return event.model_copy(update={"payload": payload})


def replay_agent_events(events: Iterable[StoredEvent], from_seq: int) -> list[StoredEvent]:
    """Every event with ``seq >= from_seq``, once each, in ``seq`` order (Req 6.5)."""
    unique: dict[int, StoredEvent] = {}
    for event in events:
        seq = _seq_of(event)
        if seq >= from_seq:
            unique.setdefault(seq, event)
    return [unique[seq] for seq in sorted(unique)]


#: Payload of the RAW placeholder sent for a ``seq`` that was never stored.
MISSING_EVENT_PAYLOAD: dict[str, Any] = {"message": {"method": "_capme/missing_event"}}


def fill_seq_holes(events: Sequence[StoredEvent], from_seq: int = 1) -> list[StoredEvent]:
    """Insert a RAW placeholder for every ``seq`` from ``from_seq`` on that was never stored.

    Clients ask for a replay when ``seq`` jumps (Req 6.6). A ``seq`` that was never stored would
    make them ask again for ever, so the replay is made contiguous: the holes before the first
    stored event (down to ``from_seq``) and between stored events are filled. Only ``AgentEvent``
    rows from L3 are filled; a placeholder copies the session, turn and time of a neighbour.
    """
    out: list[StoredEvent] = []
    expected = from_seq
    for event in events:
        if isinstance(event, AgentEvent):
            like = out[-1] if out and isinstance(out[-1], AgentEvent) else event
            for missing in range(expected, event.seq):
                out.append(
                    AgentEvent(
                        agent_session_id=like.agent_session_id,
                        turn_index=like.turn_index,
                        seq=missing,
                        received_at=like.received_at,
                        kind=AgentEventKind.RAW,
                        payload=copy.deepcopy(MISSING_EVENT_PAYLOAD),
                    )
                )
            expected = max(expected, event.seq + 1)
        out.append(event)
    return out


def coalesce_agent_events(events: Sequence[StoredEvent]) -> list[StoredEvent]:
    """Merge runs of consecutive same-kind chunk events; never merge any other kind (Req 6.7).

    The merged event keeps the first event's fields, concatenates ``payload.text`` in order and
    records ``payload.merged_seq_to`` (the last merged ``seq``) when more than one was merged.
    """
    out: list[StoredEvent] = []
    run: list[StoredEvent] = []

    def flush() -> None:
        if not run:
            return
        if len(run) == 1:
            out.append(run[0])
        else:
            payload = _payload_of(run[0])
            payload["text"] = "".join(str(_payload_of(item).get("text", "")) for item in run)
            payload["merged_seq_to"] = _seq_of(run[-1])
            out.append(_with_payload(run[0], payload))
        run.clear()

    for event in events:
        kind = _kind_of(event)
        if kind not in CHUNK_KINDS:
            flush()
            out.append(event)
        else:
            if run and _kind_of(run[0]) != kind:
                flush()
            run.append(event)
    flush()
    return out


Send = Callable[[str, dict[str, Any]], Awaitable[None]]


class ChunkCoalescer:
    """Live coalescer for one client and one session: at most 10 chunk envelopes per second.

    ``push`` sends non-chunk events at once, after first flushing any buffered chunk so order is
    kept. Chunk events are buffered and merged; the buffer is sent when the minimum interval since
    the last chunk envelope has passed, or by a timer at that moment.
    """

    def __init__(
        self,
        send: Callable[[StoredEvent], Awaitable[None]],
        *,
        interval: float = 1.0 / MAX_CHUNK_ENVELOPES_PER_SECOND,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._send = send
        self._interval = interval
        self._clock = clock
        self._buffer: list[StoredEvent] = []
        self._last_chunk_sent = float("-inf")
        self._timer: asyncio.TimerHandle | None = None
        self._pending: set[asyncio.Task[None]] = set()
        self._lock = asyncio.Lock()

    async def push(self, event: StoredEvent) -> None:
        async with self._lock:
            kind = _kind_of(event)
            if kind not in CHUNK_KINDS:
                await self._flush_locked()
                await self._send(event)
                return
            if self._buffer and _kind_of(self._buffer[0]) != kind:
                await self._flush_locked()
            self._buffer.append(event)
            wait = self._last_chunk_sent + self._interval - self._clock()
            if wait <= 0:
                await self._flush_locked()
            elif self._timer is None:
                loop = asyncio.get_running_loop()
                self._timer = loop.call_later(wait, self._on_timer)

    def _on_timer(self) -> None:
        self._timer = None
        task = asyncio.get_running_loop().create_task(self.flush())
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

    async def flush(self) -> None:
        async with self._lock:
            await self._flush_locked()

    async def _flush_locked(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        if not self._buffer:
            return
        merged = coalesce_agent_events(self._buffer)
        self._buffer = []
        self._last_chunk_sent = self._clock()
        for item in merged:
            await self._send(item)

    async def aclose(self) -> None:
        await self.flush()


# --- replay from L3 and live subscription (Req 6.5) --------------------------------------


async def load_stored_events(l3: L3Store, agent_session_id: str, from_seq: int) -> list[AgentEvent]:
    rows = await l3.fetchall(
        "SELECT seq, turn_index, kind, received_at, payload_json FROM agent_events "
        "WHERE agent_session_id = ? AND seq >= ? ORDER BY seq",
        (agent_session_id, from_seq),
    )
    return [
        AgentEvent(
            agent_session_id=UUID(agent_session_id),
            seq=int(seq),
            turn_index=int(turn_index),
            kind=AgentEventKind(kind),
            received_at=int(received_at),
            payload=json.loads(payload_json),
        )
        for seq, turn_index, kind, received_at, payload_json in rows
    ]


def agent_event_payload(event: StoredEvent) -> dict[str, Any]:
    """The ``agent.event`` payload for a stored or live event."""
    if isinstance(event, Mapping):
        body: dict[str, Any] = dict(event)
        session_id = str(body["agent_session_id"])
        body["kind"] = _kind_of(event)
    else:
        body = event.model_dump(mode="json")
        session_id = str(event.agent_session_id)
    return {"agent_session_id": session_id, "seq": _seq_of(event), "event": body}


class Subscribable(Protocol):
    def subscribe(
        self, session_id: str, subscriber: Callable[[AgentEvent], Awaitable[None]]
    ) -> Callable[[], None]: ...


async def subscribe_agent_session(
    *,
    l3: L3Store,
    gateway: Subscribable,
    send: Send,
    agent_session_id: str,
    from_seq: int,
) -> tuple[Callable[[], Awaitable[None]], ChunkCoalescer]:
    """Handle ``agent.subscribe``: stored events with ``seq >= from_seq`` in order, then live.

    Live events that arrive during replay are held and sent afterwards, skipping any ``seq``
    already sent. Returns ``(unsubscribe, coalescer)``; ``unsubscribe`` also flushes the coalescer.
    """

    async def emit(event: StoredEvent) -> None:
        await send("agent.event", agent_event_payload(event))

    coalescer = ChunkCoalescer(emit)
    last_seq = from_seq - 1
    replaying = True
    held: list[AgentEvent] = []

    async def deliver(event: AgentEvent) -> None:
        nonlocal last_seq
        if event.seq <= last_seq:
            return
        last_seq = event.seq
        await coalescer.push(event)

    async def live(event: AgentEvent) -> None:
        if replaying:
            held.append(event)
        else:
            await deliver(event)

    unsubscribe_live = gateway.subscribe(agent_session_id, live)
    stored = await load_stored_events(l3, agent_session_id, from_seq)
    for event in fill_seq_holes(replay_agent_events(stored, from_seq), from_seq):
        await deliver(event)  # type: ignore[arg-type]
    replaying = False
    for event in held:
        await deliver(event)
    held.clear()

    async def unsubscribe() -> None:
        unsubscribe_live()
        await coalescer.aclose()

    return unsubscribe, coalescer


# --- HITL withdrawal and desk.open (Req 9.11, 16.3) --------------------------------------


class ClientConnection(Protocol):
    client_type: str  # "DESKTOP" or "ANDROID"

    async def send_event(self, type_: str, payload: dict[str, Any]) -> None: ...


async def withdraw_hitl_request(
    clients: Iterable[ClientConnection],
    *,
    answered_by: ClientConnection | None,
    proposal_id: UUID | str,
    agent_session_id: UUID | str | None,
) -> int:
    """Send ``hitl.request.withdrawn`` to every client of the session except the answerer.

    ``answered_by=None`` sends it to all: a client that answered by voice has not dropped its own card."""
    payload = HitlRequestWithdrawn(
        proposal_id=UUID(str(proposal_id)),
        agent_session_id=None if agent_session_id is None else UUID(str(agent_session_id)),
    ).model_dump(mode="json")
    sent = 0
    for client in clients:
        if client is answered_by:
            continue
        with contextlib.suppress(Exception):
            await client.send_event("hitl.request.withdrawn", dict(payload))
            sent += 1
    return sent


async def open_on_desk(
    clients: Iterable[ClientConnection], request: DeskOpenRequest, desktop_type: str = "DESKTOP"
) -> int:
    """``desk.open.request`` becomes ``desk.open`` on every connected Desktop_Client."""
    payload = DeskOpen(
        agent_session_id=request.agent_session_id, turn_index=request.turn_index
    ).model_dump(mode="json")
    sent = 0
    for client in clients:
        if client.client_type != desktop_type:
            continue
        with contextlib.suppress(Exception):
            await client.send_event("desk.open", dict(payload))
            sent += 1
    return sent
