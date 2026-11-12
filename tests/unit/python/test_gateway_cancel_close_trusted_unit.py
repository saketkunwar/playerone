"""Unit tests for Agent_Gateway permission handling on cancel/close/suspend and trusted_tools.

Task 13.2 follow-up: Req 4.6, 4.7, 4.8, 4.9, 9.9 (gateway side) and Req 3.4.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from capme.agent import gateway as gateway_module
from capme.agent.gateway import AgentGateway
from capme.agent.models import AgentEventKind, Cancelled
from capme.agent.projects import ProjectCreate, ProjectError, ProjectPatch, ProjectStore
from capme.agent.sessions import GatewayNotice

pytestmark = pytest.mark.asyncio


class _FakeBackend:
    def __init__(self, resume: bool = True) -> None:
        self.resume = resume
        self.n = 0
        self.block = asyncio.Event()
        self.hold = False
        self.cancels = 0
        self.closed: list[str] = []
        self.answers: list[tuple[Any, Any]] = []
        self.sink: Any = None

    async def capabilities(self) -> Any:
        return SimpleNamespace(resume=self.resume)

    async def start_session(self, project: Any, sink: Any) -> Any:
        self.n += 1
        self.sink = sink
        return SimpleNamespace(backend_session_id=f"b{self.n}", backend="fake")

    async def load_session(self, project: Any, bsid: str, sink: Any) -> Any:
        self.sink = sink
        return SimpleNamespace(backend_session_id=bsid, backend="fake")

    async def prompt(self, session: Any, text: str) -> None:
        if self.hold:
            await self.block.wait()

    async def cancel(self, session: Any) -> None:
        self.cancels += 1

    async def answer_permission(self, session: Any, request_id: Any, outcome: Any) -> None:
        self.answers.append((request_id, outcome))

    async def close_session(self, session: Any) -> None:
        self.closed.append(session.backend_session_id)


def _project(trusted: list[str] | None = None, idle: int = 15) -> Any:
    return SimpleNamespace(
        project_id="p1",
        root=Path.cwd(),
        idle_timeout_minutes=idle,
        trusted_tools=trusted or [],
    )


async def _settle() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


async def _ask(be: _FakeBackend, request_id: Any) -> None:
    await be.sink.emit(1, AgentEventKind.PERMISSION_REQUEST, {"request_id": request_id}, 0)


async def test_close_answers_pending_permissions_cancelled_and_clears_state() -> None:
    be = _FakeBackend()
    be.hold = True
    gw = AgentGateway(be, memory_floor=0)
    rec = await gw.start_session(_project())
    sid = rec.agent_session_id
    await gw.submit_prompt(sid, "work")
    await _settle()
    await gw.submit_prompt(sid, "queued")
    await _ask(be, 11)
    await _ask(be, "r2")
    await gw.close_session(sid)
    assert {a[0] for a in be.answers} == {11, "r2"}
    assert all(isinstance(a[1], Cancelled) for a in be.answers)
    rt = gw._runtime(sid)
    assert rt.pending_permissions == set()
    assert not rt.queue
    assert rec.status == "CLOSED"
    assert be.closed == ["b1"]


async def test_cancel_without_running_turn_sends_no_session_cancel_but_answers_pending() -> None:
    be = _FakeBackend()
    gw = AgentGateway(be, memory_floor=0)
    rec = await gw.start_session(_project())
    await _ask(be, 5)
    await gw.cancel(rec.agent_session_id)
    assert be.cancels == 0
    assert [a[0] for a in be.answers] == [5]


async def test_child_exit_clears_pending_without_answering() -> None:
    be = _FakeBackend()
    gw = AgentGateway(be, memory_floor=0)
    rec = await gw.start_session(_project())
    await _ask(be, 9)
    await gw.child_exit(rec.agent_session_id, 1)
    assert be.answers == []  # the process is not alive: nothing to answer (Req 9.9)
    assert gw._runtime(rec.agent_session_id).pending_permissions == set()
    assert rec.status == "INTERRUPTED"


async def test_suspend_clears_pending_permissions() -> None:
    be = _FakeBackend()
    gw = AgentGateway(be, memory_floor=0)
    rec = await gw.start_session(_project())
    await _ask(be, 3)
    assert await gw.suspend(rec.agent_session_id)
    assert gw._runtime(rec.agent_session_id).pending_permissions == set()


async def test_idle_timer_fires_and_suspends(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gateway_module, "clamp_idle_minutes", lambda _v: 0.001)
    be = _FakeBackend()
    gw = AgentGateway(be, memory_floor=0)
    rec = await gw.start_session(_project())
    await asyncio.sleep(0.2)
    assert rec.status == "SUSPENDED"
    assert be.closed == ["b1"]
    assert gw._live == 0


async def test_resume_refused_when_backend_cannot_resume() -> None:
    be = _FakeBackend(resume=False)
    gw = AgentGateway(be, memory_floor=0)
    rec = await gw.start_session(_project())
    assert await gw.suspend(rec.agent_session_id)
    with pytest.raises(GatewayNotice) as err:
        await gw.resume_session(rec.agent_session_id)
    assert err.value.code == "RESUME_UNSUPPORTED"
    assert rec.status == "SUSPENDED"


async def test_resume_refused_at_process_limit() -> None:
    be = _FakeBackend()
    gw = AgentGateway(be, max_agent_processes=1, memory_floor=0)
    a = await gw.start_session(_project())
    assert await gw.suspend(a.agent_session_id)
    await gw.start_session(_project())  # takes the only slot
    with pytest.raises(GatewayNotice) as err:
        await gw.resume_session(a.agent_session_id)
    assert err.value.code == "AGENT_LIMIT_REACHED"


async def test_gateway_start_refuses_trusted_tool_outside_table() -> None:
    be = _FakeBackend()
    gw = AgentGateway(be, memory_floor=0)
    with pytest.raises(GatewayNotice) as err:
        await gw.start_session(_project(trusted=["@capme-sources/read_span", "bash"]))
    assert err.value.code == "TRUSTED_TOOL_REJECTED"
    assert "bash" in err.value.message
    assert be.n == 0  # no child started
    assert gw._live == 0  # no slot kept


async def test_gateway_start_accepts_read_only_trusted_tools() -> None:
    gw = AgentGateway(_FakeBackend(), memory_floor=0)
    rec = await gw.start_session(_project(trusted=["@capme-sources/list_sources"]))
    assert rec.status == "IDLE"


async def test_project_save_rejects_and_names_the_bad_tool(tmp_path: Path) -> None:
    store = ProjectStore(tmp_path / "l3.db")
    try:
        with pytest.raises(ProjectError) as err:
            await store.create(
                ProjectCreate(name="a", root=str(tmp_path), trusted_tools=["@x/write_file"])
            )
        assert "@x/write_file" in err.value.reason
        assert await store.list() == []  # nothing was saved
        ok = await store.create(
            ProjectCreate(name="a", root=str(tmp_path), trusted_tools=["@capme-sources/read_span"])
        )
        with pytest.raises(ProjectError):
            await store.edit(ok.project_id, ProjectPatch(trusted_tools=["execute_bash"]))
        kept = await store.get(ok.project_id)
        assert kept.trusted_tools == ("@capme-sources/read_span",)
        # an edit that does not touch trusted_tools is not blocked
        await store.edit(ok.project_id, ProjectPatch(name="b"))
    finally:
        await store.close()
