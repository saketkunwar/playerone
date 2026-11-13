"""Agent_Backend protocol and EventSink (capme-agent-frontend component A1; Req 2.1)."""

from __future__ import annotations

from typing import Protocol
from uuid import UUID

from pydantic import JsonValue

from capme.agent.models import (
    AgentEvent,
    AgentEventKind,
    Capabilities,
    JsonRpcId,
    PermissionOutcome,
    StartedSession,
)
from capme.agent.projects import Project

#: The eight operations every backend provides (Req 2.1).
BACKEND_OPERATIONS: tuple[str, ...] = (
    "capabilities",
    "start_session",
    "load_session",
    "prompt",
    "cancel",
    "answer_permission",
    "set_mode",
    "close_session",
)


class EventSink(Protocol):
    async def emit(
        self,
        turn_index: int,
        kind: AgentEventKind,
        payload: dict[str, JsonValue],
        received_at: int,
    ) -> AgentEvent:
        """Store the event, assign ``seq`` and fan it out."""
        ...


class AgentBackend(Protocol):
    async def capabilities(self) -> Capabilities: ...

    async def start_session(
        self, project: Project, sink: EventSink, *, agent_session_id: UUID | None = None
    ) -> StartedSession:
        """``agent_session_id`` lets the gateway name the session (the Span_Tool sink path uses it)."""
        ...

    async def load_session(
        self,
        project: Project,
        backend_session_id: str,
        sink: EventSink,
        *,
        agent_session_id: UUID | None = None,
    ) -> StartedSession: ...

    async def prompt(self, session: StartedSession, text: str) -> None:
        """Return when the turn ends."""
        ...

    async def cancel(self, session: StartedSession) -> None: ...

    async def answer_permission(
        self, session: StartedSession, request_id: JsonRpcId, outcome: PermissionOutcome
    ) -> None: ...

    async def set_mode(self, session: StartedSession, mode: str) -> None: ...

    async def close_session(self, session: StartedSession) -> None: ...
