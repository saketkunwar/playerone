"""Unit tests for Agent_Gateway criteria 4.1-4.12, 16.1-16.2, 19.6 and carried items (task 13.2)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from capme.agent.gateway import AgentGateway
from capme.agent.models import AgentEventKind, Cancelled
from capme.agent.projects import ProjectCreate, ProjectError, ProjectStore
from capme.agent.sessions import GatewayNotice, SessionRecord

pytestmark = pytest.mark.asyncio


class _Backend:
    def __init__(self) -> None:
        self.n = 0
        self.prompts: list[str] = []
        self.gate = asyncio.Event()
        self.block = False
        self.cancels = 0
        self.closed: list[str] = []
        self.loaded: list[str] = []
        self.answers: list[tuple[Any, Any]] = []
        self.sink: Any = None

    async def capabilities(self) -> Any:
        return SimpleNamespace(resume=True)

    async def start_session(self, project: Any, sink: Any) -> Any:
        self.n += 1
        self.sink = sink
        return SimpleNamespace(backend_session_id=f"b{self.n}", backend="fake")

    async def load_session(self, project: Any, bsid: str, sink: Any) -> Any:
        self.loaded.append(bsid)
        self.sink = sink
        return SimpleNamespace(backend_session_id=bsid, backend="fake")

    async def prompt(self, session: Any, text: str) -> None:
        self.prompts.append(text)
        if self.block:
            await self.gate.wait()

    async def cancel(self, session: Any) -> None:
        self.cancels += 1

    async def answer_permission(self, session: Any, request_id: Any, outcome: Any) -> None:
        self.answers.append((request_id, outcome))

    async def close_session(self, session: Any) -> None:
        self.closed.append(session.backend_session_id)


class _Store:
    def __init__(self) -> None:
        self.saved: list[SessionRecord] = []
        self.deleted: list[str] = []
        self.order: list[str] = []

    async def save_session(self, record: SessionRecord) -> None:
        self.order.append("save")
        self.saved.append(record.model_copy())

    async def delete_session(self, agent_session_id: str) -> None:
        self.deleted.append(agent_session_id)


def _project(n: int = 1, idle: int = 15) -> Any:
    return SimpleNamespace(project_id=f"p{n}", root=Path.cwd(), idle_timeout_minutes=idle)


async def _tick() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


async def test_record_fields_stored_before_first_prompt() -> None:
    be, store = _Backend(), _Store()
    gw = AgentGateway(be, store, memory_floor=0)
    rec = await gw.start_session(_project(), mode="vibe")
    assert store.saved and not be.prompts
    first = store.saved[0]
    assert first.backend_session_id == "b1" and first.project_id == "p1"
    assert first.mode == "vibe" and first.backend == "fake"
    assert first.created_at > 0 and first.last_activity_at >= first.created_at
    assert rec.agent_session_id == first.agent_session_id


async def test_backend_title_overrides_prompt_title() -> None:
    gw = AgentGateway(_Backend(), memory_floor=0)
    rec = await gw.start_session(_project())
    await gw.submit_prompt(rec.agent_session_id, "hello there")
    await _tick()
    assert rec.title == "hello there"
    gw.set_backend_title(rec.agent_session_id, "Backend title")
    assert rec.title == "Backend title"


async def test_fifo_queue_one_turn_at_a_time_and_queue_full() -> None:
    be = _Backend()
    be.block = True
    gw = AgentGateway(be, memory_floor=0)
    rec = await gw.start_session(_project())
    sid = rec.agent_session_id
    await gw.submit_prompt(sid, "p0")
    await _tick()
    for i in range(1, 6):
        await gw.submit_prompt(sid, f"p{i}")
    with pytest.raises(GatewayNotice) as err:
        await gw.submit_prompt(sid, "p6")
    assert err.value.code == "PROMPT_QUEUE_FULL"
    assert be.prompts == ["p0"]  # one turn at a time
    be.block = False
    be.gate.set()
    await asyncio.sleep(0.05)
    assert be.prompts == ["p0", "p1", "p2", "p3", "p4", "p5"]  # FIFO
    assert rec.status == "IDLE"


async def test_cancel_stop_versus_stop_and_clear_and_pending_permissions() -> None:
    be = _Backend()
    be.block = True
    gw = AgentGateway(be, memory_floor=0)
    rec = await gw.start_session(_project())
    sid = rec.agent_session_id
    await gw.submit_prompt(sid, "run")
    await _tick()
    await gw.submit_prompt(sid, "next")
    await be.sink.emit(1, AgentEventKind.PERMISSION_REQUEST, {"request_id": 7}, 0)
    await be.sink.emit(1, AgentEventKind.PERMISSION_REQUEST, {"request_id": "x"}, 0)
    await gw.cancel(sid, clear=False)
    assert be.cancels == 1
    assert gw._runtime(sid).queue  # plain stop keeps the queue
    assert {a[0] for a in be.answers} == {7, "x"}
    assert all(isinstance(a[1], Cancelled) for a in be.answers)
    await gw.cancel(sid, clear=True)
    assert not gw._runtime(sid).queue
    assert len(be.answers) == 2  # nothing pending the second time
    be.gate.set()


async def test_answered_permission_is_not_cancelled_again() -> None:
    be = _Backend()
    gw = AgentGateway(be, memory_floor=0)
    rec = await gw.start_session(_project())
    sid = rec.agent_session_id
    await be.sink.emit(1, AgentEventKind.PERMISSION_REQUEST, {"request_id": 1}, 0)
    await gw.answer_permission(sid, 1, Cancelled())
    n = len(be.answers)
    await gw.cancel(sid)
    assert len(be.answers) == n


async def test_resume_suspended_does_not_append_replay() -> None:
    be = _Backend()
    gw = AgentGateway(be, memory_floor=0)
    rec = await gw.start_session(_project())
    assert await gw.suspend(rec.agent_session_id)
    await gw.resume_session(rec.agent_session_id)
    assert be.loaded == ["b1"] and be.prompts == []
    assert rec.status == "IDLE"


async def test_idle_timeout_suspends_session() -> None:
    be = _Backend()
    gw = AgentGateway(be, memory_floor=0)
    rec = await gw.start_session(_project(idle=1))
    rt = gw._runtime(rec.agent_session_id)
    assert rt.idle_handle is not None
    handle = rt.idle_handle
    assert handle.when() - asyncio.get_running_loop().time() == pytest.approx(60, abs=2)
    handle.cancel()
    rt.idle_handle = None
    # fire the same callback the timer would run
    await gw.suspend(rec.agent_session_id, "idle-timeout")
    assert rec.status == "SUSPENDED" and be.closed == ["b1"]


async def test_close_cancels_running_turn_and_keeps_record() -> None:
    be = _Backend()
    be.block = True
    store = _Store()
    gw = AgentGateway(be, store, memory_floor=0)
    rec = await gw.start_session(_project())
    await gw.submit_prompt(rec.agent_session_id, "go")
    await _tick()
    await gw.close_session(rec.agent_session_id)
    assert be.cancels == 1 and be.closed == ["b1"]
    assert rec.status == "CLOSED"
    assert gw.get(rec.agent_session_id) is rec
    assert not store.deleted


async def test_delete_removes_records_and_kiro_flag_is_honoured() -> None:
    be, store = _Backend(), _Store()
    kiro: list[str] = []

    async def kiro_delete(bsid: str) -> None:
        kiro.append(bsid)

    gw = AgentGateway(be, store, memory_floor=0, kiro_delete=kiro_delete)
    a = await gw.start_session(_project())
    b = await gw.start_session(_project())
    await gw.delete_session(a.agent_session_id)
    assert store.deleted == [a.agent_session_id] and kiro == []
    await gw.delete_session(b.agent_session_id, delete_in_kiro=True)
    assert kiro == [b.backend_session_id]
    with pytest.raises(GatewayNotice):
        gw.get(a.agent_session_id)


async def test_list_sessions_newest_first() -> None:
    gw = AgentGateway(_Backend(), max_agent_processes=3, memory_floor=0)
    a = await gw.start_session(_project())
    b = await gw.start_session(_project())
    c = await gw.start_session(_project())
    a.last_activity_at, b.last_activity_at, c.last_activity_at = 100, 300, 200
    assert gw.list_sessions("p1") == [b, c, a]


async def test_exclusivity_over_operation_sequences() -> None:
    be = _Backend()
    be.block = True
    gw = AgentGateway(be, max_agent_processes=1, memory_floor=0)
    rec = await gw.start_session(_project())
    sid = rec.agent_session_id
    for op in ("prompt", "prompt", "cancel", "suspend", "resume", "prompt", "close"):
        if op == "prompt":
            await gw.submit_prompt(sid, "t")
        elif op == "cancel":
            await gw.cancel(sid)
        elif op == "suspend":
            await gw.suspend(sid)
        elif op == "resume":
            await gw.resume_session(sid)
        else:
            await gw.close_session(sid)
        await _tick()
        assert gw._live <= 1
        rt = gw._runtime(sid)
        assert (1 if rt.running else 0) <= 1
    assert gw._live == 0


async def test_fanout_to_subscribers_and_prompts_from_several_clients() -> None:
    be = _Backend()
    gw = AgentGateway(be, memory_floor=0)
    rec = await gw.start_session(_project())
    sid = rec.agent_session_id
    got1: list[Any] = []
    got2: list[Any] = []

    async def s1(e: Any) -> None:
        got1.append(e)

    async def s2(e: Any) -> None:
        got2.append(e)

    gw.subscribe(sid, s1)
    unsub = gw.subscribe(sid, s2)
    await be.sink.emit(1, AgentEventKind.RAW, {"m": 1}, 0)
    assert len(got1) == 1 and len(got2) == 1
    unsub()
    await be.sink.emit(1, AgentEventKind.RAW, {"m": 2}, 0)
    assert len(got1) == 2 and len(got2) == 1
    be.block = True
    await gw.submit_prompt(sid, "phone", client_id="phone")
    await _tick()
    await gw.submit_prompt(sid, "desk", client_id="desk")
    be.block = False
    be.gate.set()
    await asyncio.sleep(0.05)
    assert be.prompts == ["phone", "desk"]


async def test_session_continues_after_subscriber_disconnect() -> None:
    be = _Backend()
    gw = AgentGateway(be, memory_floor=0)
    rec = await gw.start_session(_project())
    sid = rec.agent_session_id

    async def broken(e: Any) -> None:
        raise ConnectionError("gone")

    gw.subscribe(sid, broken)
    await be.sink.emit(1, AgentEventKind.RAW, {}, 0)
    await gw.submit_prompt(sid, "still works")
    await asyncio.sleep(0.02)
    assert be.prompts == ["still works"] and rec.status == "IDLE"


async def test_trusted_tools_outside_table_rejected_at_save(tmp_path: Path) -> None:
    store = ProjectStore(tmp_path / "l3.db")
    try:
        spec = ProjectCreate(name="p", root=str(tmp_path), trusted_tools=["bash"])
        with pytest.raises(ProjectError):
            await store.create(spec)
        ok = await store.create(
            ProjectCreate(name="p", root=str(tmp_path), trusted_tools=["@capme-sources/read_span"])
        )
        from capme.agent.projects import ProjectPatch

        with pytest.raises(ProjectError):
            await store.edit(ok.project_id, ProjectPatch(trusted_tools=["write"]))
    finally:
        await store.close()
