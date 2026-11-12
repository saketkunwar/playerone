"""Direct_Backend (component A20; Req 2.6, 5.1, 15.7).

A prompt runs one engine turn through ``CspPipeline.run_turn`` with the Project's source view.
Retrieval is project-scoped. Events emitted: STATUS, USAGE, TURN_END (and BACKEND_ERROR for a
failed turn); the released CSP itself goes out through the pipeline's bridge as ``csp.ready``.
There is no child process, so resume is trivial.
"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol
from uuid import UUID, uuid4

from capme.agent.backend import EventSink
from capme.agent.models import (
    AgentEventKind,
    Capabilities,
    JsonRpcId,
    PermissionOutcome,
    SessionStatus,
    StartedSession,
    StopReason,
)
from capme.agent.projects import Project
from capme.csp.prompts import SourceSegment

BACKEND_NAME = "DIRECT"


class DirectPipeline(Protocol):
    """The part of ``CspPipeline`` the Direct_Backend uses."""

    async def run_turn(
        self, session_id: UUID, origin_client_id: UUID, text: str, *, history: Sequence[Any] = ()
    ) -> None: ...


class BudgetGuardUsage(Protocol):
    """The Budget_Guard interface the Direct_Backend reports Muse usage to (Req 18)."""

    async def record_muse_usage(
        self, project_id: UUID, input_tokens: int, output_tokens: int
    ) -> None: ...


#: ``(project, query) -> segment table`` for spans retrieved from that Project's SourceStore only.
Retrieve = Callable[[Project, str], Awaitable[Sequence[SourceSegment]]]
#: ``(project, table getter) -> pipeline`` whose sources and segment table belong to the Project.
PipelineFactory = Callable[[Project, Callable[[], Sequence[SourceSegment]]], DirectPipeline]
#: Token counts of the last provider call, ``(input, output)``, or None when not reported.
UsageReader = Callable[[], tuple[int, int] | None]


def _now_ms() -> int:
    return int(time.time() * 1000)


@dataclass
class _State:
    session: StartedSession
    project: Project
    sink: EventSink
    pipeline: DirectPipeline
    turn_index: int = 0
    table: Sequence[SourceSegment] = field(default_factory=tuple)


class DirectBackend:
    def __init__(
        self,
        *,
        pipeline_for: PipelineFactory,
        retrieve: Retrieve,
        budget: BudgetGuardUsage | None = None,
        usage: UsageReader = lambda: None,
        client_id_of: Callable[[UUID], UUID] = lambda session_id: session_id,
    ) -> None:
        self._pipeline_for = pipeline_for
        self._retrieve = retrieve
        self._budget = budget
        self._usage = usage
        self._client_id_of = client_id_of
        self._states: dict[UUID, _State] = {}

    async def capabilities(self) -> Capabilities:
        return Capabilities(tools=False, permissions=False, resume=True, modes=False, usage=True)

    async def start_session(
        self, project: Project, sink: EventSink, *, agent_session_id: UUID | None = None
    ) -> StartedSession:
        return await self._open(project, sink, uuid4().hex, agent_session_id or uuid4())

    async def load_session(
        self,
        project: Project,
        backend_session_id: str,
        sink: EventSink,
        *,
        agent_session_id: UUID | None = None,
    ) -> StartedSession:
        return await self._open(project, sink, backend_session_id, agent_session_id or uuid4())

    async def prompt(self, session: StartedSession, text: str) -> None:
        st = self._state(session)
        st.turn_index += 1
        stop = StopReason.END_TURN
        await self._emit(st, AgentEventKind.STATUS, {"status": SessionStatus.RUNNING.value})
        try:
            st.table = tuple(await self._retrieve(st.project, text))
            await st.pipeline.run_turn(
                session.agent_session_id, self._client_id_of(session.agent_session_id), text
            )
        except Exception as exc:  # the turn ends; the session stays usable
            stop = StopReason.BACKEND_ERROR
            await self._emit(
                st,
                AgentEventKind.BACKEND_ERROR,
                {"code": "AGENT_ERROR", "message": type(exc).__name__},
            )
        counts = self._usage()
        if counts is not None:
            input_tokens, output_tokens = counts
            if self._budget is not None:
                await self._budget.record_muse_usage(
                    st.project.project_id, input_tokens, output_tokens
                )
            await self._emit(
                st,
                AgentEventKind.USAGE,
                {
                    "credits": None,
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "context_percent": None,
                },
            )
        await self._emit(st, AgentEventKind.STATUS, {"status": SessionStatus.IDLE.value})
        await self._emit(st, AgentEventKind.TURN_END, {"stop_reason": stop.value})

    async def cancel(self, session: StartedSession) -> None:
        return None  # a Direct turn has no cancellable child; it ends on its own

    async def answer_permission(
        self, session: StartedSession, request_id: JsonRpcId, outcome: PermissionOutcome
    ) -> None:
        raise ValueError("the Direct_Backend raises no permission requests")

    async def set_mode(self, session: StartedSession, mode: str) -> None:
        raise ValueError("the Direct_Backend has no modes")

    async def close_session(self, session: StartedSession) -> None:
        self._states.pop(session.agent_session_id, None)

    # ------------------------------------------------------------------ helpers
    async def _open(
        self, project: Project, sink: EventSink, backend_session_id: str, agent_session_id: UUID
    ) -> StartedSession:
        session = StartedSession(
            agent_session_id=agent_session_id,
            backend_session_id=backend_session_id,
            backend=BACKEND_NAME,
        )
        holder: list[_State] = []
        pipeline = self._pipeline_for(project, lambda: holder[0].table)
        st = _State(session=session, project=project, sink=sink, pipeline=pipeline)
        holder.append(st)
        self._states[agent_session_id] = st
        await self._emit(st, AgentEventKind.STATUS, {"status": SessionStatus.IDLE.value}, 0)
        return session

    def _state(self, session: StartedSession) -> _State:
        try:
            return self._states[session.agent_session_id]
        except KeyError:
            raise KeyError("session is not open on the Direct backend") from None

    async def _emit(
        self,
        st: _State,
        kind: AgentEventKind,
        payload: dict[str, Any],
        turn: int | None = None,
    ) -> None:
        await st.sink.emit(st.turn_index if turn is None else turn, kind, payload, _now_ms())
