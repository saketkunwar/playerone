"""Unit tests for task 15: Direct_Backend (A20; Req 2.6, 5.1, 15.7)."""
from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest

from capme.agent.backends.direct import DirectBackend
from capme.agent.models import AgentEventKind, StartedSession
from capme.agent.projects import Project
from capme.csp.prompts import SourceSegment

pytestmark = pytest.mark.asyncio


class Sink:
    def __init__(self) -> None:
        self.events: list[tuple[int, AgentEventKind, dict[str, Any]]] = []

    async def emit(self, turn_index: int, kind: AgentEventKind, payload: dict[str, Any], received_at: int) -> Any:
        self.events.append((turn_index, kind, payload))

    def kinds(self) -> list[AgentEventKind]:
        return [k for _, k, _ in self.events]


class FakePipeline:
    def __init__(self, table: Callable[[], Sequence[SourceSegment]], fail: bool = False) -> None:
        self.table = table
        self.fail = fail
        self.calls: list[tuple[UUID, UUID, str, list[SourceSegment]]] = []

    async def run_turn(self, session_id: UUID, origin_client_id: UUID, text: str, *, history: Sequence[Any] = ()) -> None:
        self.calls.append((session_id, origin_client_id, text, list(self.table())))
        if self.fail:
            raise RuntimeError("boom")


class Budget:
    def __init__(self) -> None:
        self.records: list[tuple[UUID, int, int]] = []

    async def record_muse_usage(self, project_id: UUID, input_tokens: int, output_tokens: int) -> None:
        self.records.append((project_id, input_tokens, output_tokens))


def _project(tmp_path: Path) -> Project:
    return Project(project_id=uuid4(), name="p", root=str(tmp_path), created_at=1, updated_at=1)


def _make(
    fail: bool = False, usage: tuple[int, int] | None = (7, 3), budget: Budget | None = None
) -> tuple[DirectBackend, list[FakePipeline], list[Project]]:
    pipes: list[FakePipeline] = []
    asked: list[Project] = []

    def factory(project: Project, table: Callable[[], Sequence[SourceSegment]]) -> FakePipeline:
        pipes.append(FakePipeline(table, fail))
        return pipes[-1]

    async def retrieve(project: Project, query: str) -> Sequence[SourceSegment]:
        asked.append(project)
        return [SourceSegment(title=f"doc-for-{query}", length=5)]

    return DirectBackend(pipeline_for=factory, retrieve=retrieve, budget=budget, usage=lambda: usage), pipes, asked


async def test_capabilities_match_a20() -> None:
    backend, _, _ = _make()
    caps = await backend.capabilities()
    assert (caps.tools, caps.permissions, caps.resume, caps.modes, caps.usage) == (False, False, True, False, True)
    assert caps.available_modes == []


async def test_prompt_runs_pipeline_with_project_scoped_retrieval(tmp_path: Path) -> None:
    backend, pipes, asked = _make()
    project, sink = _project(tmp_path), Sink()
    session = await backend.start_session(project, sink)
    assert session.backend == "DIRECT"
    await backend.prompt(session, "q1")
    assert asked == [project]
    sid, _client, text, table = pipes[0].calls[0]
    assert sid == session.agent_session_id and text == "q1"
    assert table == [SourceSegment(title="doc-for-q1", length=5)]


async def test_events_are_status_usage_turn_end_and_usage_reaches_budget(tmp_path: Path) -> None:
    budget = Budget()
    backend, _, _ = _make(budget=budget)
    project, sink = _project(tmp_path), Sink()
    session = await backend.start_session(project, sink)
    await backend.prompt(session, "q")
    assert sink.kinds() == [
        AgentEventKind.STATUS, AgentEventKind.STATUS, AgentEventKind.USAGE,
        AgentEventKind.STATUS, AgentEventKind.TURN_END,
    ]  # fmt: skip
    usage = next(p for _, k, p in sink.events if k is AgentEventKind.USAGE)
    assert usage["input_tokens"] == 7 and usage["output_tokens"] == 3
    assert sink.events[-1][2] == {"stop_reason": "END_TURN"}
    assert budget.records == [(project.project_id, 7, 3)]


async def test_no_usage_means_no_usage_event(tmp_path: Path) -> None:
    budget = Budget()
    backend, _, _ = _make(usage=None, budget=budget)
    sink = Sink()
    session = await backend.start_session(_project(tmp_path), sink)
    await backend.prompt(session, "q")
    assert AgentEventKind.USAGE not in sink.kinds() and budget.records == []


async def test_pipeline_failure_ends_turn_with_backend_error(tmp_path: Path) -> None:
    backend, _, _ = _make(fail=True)
    sink = Sink()
    session = await backend.start_session(_project(tmp_path), sink)
    await backend.prompt(session, "q")
    assert AgentEventKind.BACKEND_ERROR in sink.kinds()
    assert sink.events[-1][1] is AgentEventKind.TURN_END
    assert sink.events[-1][2] == {"stop_reason": "BACKEND_ERROR"}
    await backend.prompt(session, "again")  # session still usable


async def test_turn_index_rises_and_load_session_resumes(tmp_path: Path) -> None:
    backend, _, _ = _make()
    project, sink = _project(tmp_path), Sink()
    session = await backend.start_session(project, sink)
    await backend.prompt(session, "a")
    await backend.prompt(session, "b")
    assert [t for t, k, _ in sink.events if k is AgentEventKind.TURN_END] == [1, 2]
    await backend.close_session(session)
    loaded: StartedSession = await backend.load_session(project, session.backend_session_id, sink)
    assert loaded.backend_session_id == session.backend_session_id
    await backend.prompt(loaded, "c")


async def test_unsupported_operations_and_closed_session(tmp_path: Path) -> None:
    backend, _, _ = _make()
    session = await backend.start_session(_project(tmp_path), Sink())
    await backend.cancel(session)
    with pytest.raises(ValueError):
        await backend.set_mode(session, "vibe")
    await backend.close_session(session)
    with pytest.raises(KeyError):
        await backend.prompt(session, "x")
