"""Agent session records, notices and per-session runtime state (component A3; Req 4)."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Annotated, Any, Protocol

from pydantic import BaseModel, ConfigDict, Field

from capme.agent.models import AgentEvent, SessionStatus, StartedSession

#: Waiting prompts, not counting the running turn (Req 4.4, 4.5).
MAX_QUEUED_PROMPTS = 5
TITLE_MAX_CHARS = 80
DEFAULT_IDLE_MINUTES = 15
MIN_IDLE_MINUTES = 1
MAX_IDLE_MINUTES = 240


class GatewayNotice(Exception):
    """A refusal carried as a ``notice`` with a stable ``code`` (Req 4.5, 18.4, 18.6)."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code
        self.message = message
        self.notice: dict[str, str] = {"code": code, "message": message}


class SessionRecord(BaseModel):
    """Session record kept in Memory_Tier L3 (Req 4.1)."""

    model_config = ConfigDict(extra="forbid")

    agent_session_id: str
    backend_session_id: str
    project_id: str
    backend: str
    mode: str | None = None
    title: str = ""
    status: SessionStatus = SessionStatus.STARTING
    created_at: Annotated[int, Field(ge=0)]
    last_activity_at: Annotated[int, Field(ge=0)]


class SessionStore(Protocol):
    """L3 adapter used for session records."""

    async def save_session(self, record: SessionRecord) -> None: ...

    async def delete_session(self, agent_session_id: str) -> None: ...


Subscriber = Callable[[AgentEvent], Awaitable[None]]


class QueuedPrompt(str):
    """A queued prompt text that remembers its input kind, the prompting Device_Class and its origin.

    ``origin`` is an opaque value the caller attached (the wire stores a ``PromptOrigin``). The gateway
    copies it to ``SessionRuntime.origin`` when this prompt's turn starts, not when it is submitted.
    """

    input_kind: str | None
    device_class: str | None
    origin: Any

    def __new__(
        cls,
        text: str,
        input_kind: str | None = None,
        device_class: str | None = None,
        origin: Any = None,
    ) -> QueuedPrompt:
        obj = super().__new__(cls, text)
        obj.input_kind = input_kind
        obj.device_class = device_class
        obj.origin = origin
        return obj


def clamp_idle_minutes(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return DEFAULT_IDLE_MINUTES
    return max(MIN_IDLE_MINUTES, min(MAX_IDLE_MINUTES, value))


@dataclass
class SessionRuntime:
    record: SessionRecord
    project: Any
    sink: Any
    started: StartedSession | None = None
    has_slot: bool = False  # holds one process slot (reserved or live)
    queue: deque[str] = field(default_factory=deque)
    drain: asyncio.Task[None] | None = None
    idle_handle: asyncio.TimerHandle | None = None
    subscribers: set[Subscriber] = field(default_factory=set)
    seq: int = 0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    cancelled: bool = False
    pending_permissions: set[Any] = field(default_factory=set)  # request ids awaiting an answer
    turn: Any = None  # the open TurnContext (agent/turns.py), or None between turns
    emit_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    emit_owner: asyncio.Task[Any] | None = None  # task inside emit_lock (re-entrancy)
    span_sink: Any = None  # the session's SpanSink while the session has a child
    abort_reason: str | None = None  # stop reason for a drain cancelled from outside
    crashed: bool = False  # the open turn ended with BACKEND_CRASHED (Req 19.1)
    guard: Any = None  # per-turn state of the AgentOrchestrator (agent/orchestrator.py), or None
    origin: Any = None  # origin of the prompt whose turn is running, or None between turns

    @property
    def running(self) -> bool:
        return self.drain is not None and not self.drain.done()
