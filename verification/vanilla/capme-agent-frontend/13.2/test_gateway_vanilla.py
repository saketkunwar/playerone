"""Conventional tests for the Agent_Gateway (task 13.2; Req 4, 16.2, 18.4 to 18.6, 19.6)."""

from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace

import pytest

from capme.agent.gateway import AgentGateway
from capme.agent.models import (
    AgentEventKind,
    Cancelled,
    Capabilities,
    SessionStatus,
    StartedSession,
)
from capme.agent.sessions import MAX_QUEUED_PROMPTS, GatewayNotice, clamp_idle_minutes

GIB = 1024**3

# Async tests run under the repo's default pytest configuration (no asyncio_mode flag).
pytestmark = pytest.mark.asyncio


class FakeBackend:
    def __init__(self, resume: bool = True) -> None:
        self.resume = resume
        self.started: list[StartedSession] = []
        self.loaded: list[str] = []
        self.closed: list[str] = []
        self.cancelled: list[str] = []
        self.prompts: list[str] = []
        self.gate: asyncio.Event | None = None
        self.fail_prompt = False
        self.running = 0
        self.max_running = 0
        self.sinks: list[object] = []
        self.answers: list[tuple[str, object, object]] = []

    async def capabilities(self) -> Capabilities:
        return Capabilities(
            tools=True, permissions=True, resume=self.resume, modes=False, usage=False
        )

    def _make(self, bsid: str) -> StartedSession:
        return StartedSession(agent_session_id=uuid.uuid4(), backend_session_id=bsid, backend="fake")

    async def start_session(self, project, sink):
        s = self._make(f"b-{len(self.started)}")
        self.sinks.append(sink)
        self.started.append(s)
        return s

    async def load_session(self, project, backend_session_id, sink):
        self.loaded.append(backend_session_id)
        return self._make(backend_session_id)

    async def prompt(self, session, text):
        self.running += 1
        self.max_running = max(self.max_running, self.running)
        try:
            self.prompts.append(text)
            if self.fail_prompt:
                raise RuntimeError("boom")
            if self.gate is not None:
                await self.gate.wait()
            else:
                await asyncio.sleep(0)
        finally:
            self.running -= 1

    async def cancel(self, session):
        self.cancelled.append(session.backend_session_id)
        if self.gate is not None:
            self.gate.set()

    async def answer_permission(self, session, request_id, outcome):
        self.answers.append((session.backend_session_id, request_id, outcome))

    async def set_mode(self, session, mode): ...

    async def close_session(self, session):
        self.closed.append(session.backend_session_id)


class MemStore:
    def __init__(self) -> None:
        self.rows: dict[str, object] = {}
        self.log: list[str] = []

    async def save_session(self, record):
        self.rows[record.agent_session_id] = record.model_copy()
        self.log.append("save")

    async def delete_session(self, agent_session_id):
        self.rows.pop(agent_session_id, None)
        self.log.append("delete")


def project(idle: int | None = None):
    return SimpleNamespace(project_id=str(uuid.uuid4()), idle_timeout_minutes=idle)


def gw(backend=None, store=None, **kw):
    kw.setdefault("available_bytes_fn", lambda: 100 * GIB)
    return AgentGateway(backend or FakeBackend(), store, **kw)


def FakeBackend_of(g):
    return g._backend


async def settle(n: int = 20) -> None:
    for _ in range(n):
        await asyncio.sleep(0)


async def wait_status(g, sid, status, tries=200):
    for _ in range(tries):
        if g.get(sid).status is status:
            return
        await asyncio.sleep(0.005)
    raise AssertionError(f"status {g.get(sid).status} != {status}")


async def turn_done(g, backend, sid, n):
    """Wait until n prompts reached the backend, then until the session is IDLE again."""
    for _ in range(400):
        if len(backend.prompts) >= n and backend.running == 0 and not g._runtimes[sid].running:
            break
        await asyncio.sleep(0.005)
    await wait_status(g, sid, SessionStatus.IDLE)


# ---- Req 4.1 ----


async def test_start_creates_record_with_all_fields_and_persists():
    store = MemStore()
    g = gw(store=store)
    p = project()
    rec = await g.start_session(p, mode="plan")
    assert rec.project_id == p.project_id
    assert rec.backend_session_id == "b-0"
    assert rec.mode == "plan"
    assert rec.status is SessionStatus.IDLE
    assert rec.created_at > 0 and rec.last_activity_at >= rec.created_at
    assert rec.agent_session_id in store.rows
    assert store.rows[rec.agent_session_id].status is SessionStatus.IDLE


async def test_record_stored_before_first_prompt():
    backend = FakeBackend()
    store = MemStore()
    g = gw(backend, store)
    rec = await g.start_session(project())
    assert store.log and not backend.prompts
    await g.submit_prompt(rec.agent_session_id, "hi")
    await settle()
    assert backend.prompts == ["hi"]


# ---- Req 4.2 ----


async def test_title_is_first_80_chars_of_first_prompt():
    g = gw()
    rec = await g.start_session(project())
    await g.submit_prompt(rec.agent_session_id, "x" * 200)
    await settle()
    assert g.get(rec.agent_session_id).title == "x" * 80
    await g.submit_prompt(rec.agent_session_id, "second")
    await settle()
    assert g.get(rec.agent_session_id).title == "x" * 80


async def test_backend_title_overrides_prompt_title():
    g = gw()
    rec = await g.start_session(project())
    await g.submit_prompt(rec.agent_session_id, "first prompt")
    g.set_backend_title(rec.agent_session_id, "Backend title")
    assert g.get(rec.agent_session_id).title == "Backend title"


async def test_empty_backend_title_is_ignored():
    g = gw()
    rec = await g.start_session(project())
    await g.submit_prompt(rec.agent_session_id, "first prompt")
    g.set_backend_title(rec.agent_session_id, "")
    assert g.get(rec.agent_session_id).title == "first prompt"


# ---- Req 4.4, 4.5, 4.12 ----


async def test_one_turn_at_a_time_and_fifo_order():
    backend = FakeBackend()
    backend.gate = asyncio.Event()
    g = gw(backend)
    sid = (await g.start_session(project())).agent_session_id
    for text in ["a", "b", "c"]:
        await g.submit_prompt(sid, text)
    await settle()
    assert backend.prompts == ["a"]
    assert g.get(sid).status is SessionStatus.RUNNING
    backend.gate.set()
    await wait_status(g, sid, SessionStatus.IDLE)
    assert backend.prompts == ["a", "b", "c"]
    assert backend.max_running == 1


async def test_queue_holds_five_and_sixth_is_rejected():
    backend = FakeBackend()
    backend.gate = asyncio.Event()
    g = gw(backend)
    sid = (await g.start_session(project())).agent_session_id
    await g.submit_prompt(sid, "running")
    await settle()
    for i in range(MAX_QUEUED_PROMPTS):
        await g.submit_prompt(sid, f"q{i}")
    with pytest.raises(GatewayNotice) as err:
        await g.submit_prompt(sid, "overflow")
    assert err.value.code == "PROMPT_QUEUE_FULL"
    assert err.value.notice["code"] == "PROMPT_QUEUE_FULL"
    backend.gate.set()
    await wait_status(g, sid, SessionStatus.IDLE)
    assert backend.prompts == ["running", "q0", "q1", "q2", "q3", "q4"]


async def test_queue_slot_frees_after_turn_ends():
    backend = FakeBackend()
    g = gw(backend)
    sid = (await g.start_session(project())).agent_session_id
    await g.submit_prompt(sid, "one")
    await turn_done(g, backend, sid, 1)
    await g.submit_prompt(sid, "two")
    await turn_done(g, backend, sid, 2)
    assert backend.prompts == ["one", "two"]


async def test_exclusivity_over_mixed_operations():
    backend = FakeBackend()
    g = gw(backend, max_agent_processes=1)
    sid = (await g.start_session(project())).agent_session_id
    for step in range(3):
        await g.submit_prompt(sid, f"p{step}")
        await g.submit_prompt(sid, f"q{step}")
        await settle()
        await g.cancel(sid)
        await wait_status(g, sid, SessionStatus.IDLE)
        assert await g.suspend(sid)
        await g.resume_session(sid)
        assert g._live <= 1
    assert backend.max_running <= 1
    await g.close_session(sid)
    assert g._live == 0


async def test_prompts_from_two_subscribed_clients_share_one_queue():
    backend = FakeBackend()
    backend.gate = asyncio.Event()
    g = gw(backend)
    sid = (await g.start_session(project())).agent_session_id
    await g.submit_prompt(sid, "from phone", client_id="phone", device_class="MOBILE_PORTRAIT_TOUCH")
    await g.submit_prompt(sid, "from desk", client_id="desk", device_class="DESKTOP_LANDSCAPE")
    await settle()
    backend.gate.set()
    await wait_status(g, sid, SessionStatus.IDLE)
    assert backend.prompts == ["from phone", "from desk"]


# ---- Req 4.6 ----


async def test_cancel_sends_backend_cancel_and_keeps_queue_by_default():
    backend = FakeBackend()
    backend.gate = asyncio.Event()
    g = gw(backend)
    sid = (await g.start_session(project())).agent_session_id
    await g.submit_prompt(sid, "a")
    await g.submit_prompt(sid, "b")
    await settle()
    await g.cancel(sid)
    await wait_status(g, sid, SessionStatus.IDLE)
    assert backend.cancelled == ["b-0"]
    assert backend.prompts == ["a", "b"]


async def test_stop_and_clear_drops_queue():
    backend = FakeBackend()
    backend.gate = asyncio.Event()
    g = gw(backend)
    sid = (await g.start_session(project())).agent_session_id
    await g.submit_prompt(sid, "a")
    await g.submit_prompt(sid, "b")
    await settle()
    await g.cancel(sid, clear=True)
    await wait_status(g, sid, SessionStatus.IDLE)
    assert backend.prompts == ["a"]


async def test_cancel_when_not_running_does_not_call_backend():
    backend = FakeBackend()
    g = gw(backend)
    sid = (await g.start_session(project())).agent_session_id
    await g.cancel(sid)
    assert backend.cancelled == []


async def _raise_permission(backend, request_id):
    await backend.sinks[-1].emit(
        1, AgentEventKind.PERMISSION_REQUEST, {"request_id": request_id}, 1
    )


async def test_cancel_answers_every_pending_permission_as_cancelled():
    backend = FakeBackend()
    backend.gate = asyncio.Event()
    g = gw(backend)
    sid = (await g.start_session(project())).agent_session_id
    await g.submit_prompt(sid, "a")
    await settle()
    await _raise_permission(backend, "r1")
    await _raise_permission(backend, "r2")
    await g.cancel(sid)
    await wait_status(g, sid, SessionStatus.IDLE)
    assert backend.cancelled == ["b-0"]
    answered = {rid: out for _, rid, out in backend.answers}
    assert set(answered) == {"r1", "r2"}
    assert all(isinstance(o, Cancelled) for o in answered.values())


async def test_cancel_without_pending_permissions_answers_nothing():
    backend = FakeBackend()
    backend.gate = asyncio.Event()
    g = gw(backend)
    sid = (await g.start_session(project())).agent_session_id
    await g.submit_prompt(sid, "a")
    await settle()
    await g.cancel(sid)
    await wait_status(g, sid, SessionStatus.IDLE)
    assert backend.answers == []


# ---- Req 4.7 resume ----


async def test_resume_loads_with_backend_session_id():
    backend = FakeBackend()
    g = gw(backend)
    sid = (await g.start_session(project())).agent_session_id
    assert await g.suspend(sid)
    rec = await g.resume_session(sid)
    assert backend.loaded == ["b-0"]
    assert rec.status is SessionStatus.IDLE


async def test_resume_unsupported_backend_refuses():
    backend = FakeBackend(resume=False)
    g = gw(backend)
    sid = (await g.start_session(project())).agent_session_id
    await g.suspend(sid)
    with pytest.raises(GatewayNotice) as err:
        await g.resume_session(sid)
    assert err.value.code == "RESUME_UNSUPPORTED"
    assert g._live == 0


async def test_resume_of_live_session_is_a_noop():
    backend = FakeBackend()
    g = gw(backend)
    sid = (await g.start_session(project())).agent_session_id
    await g.resume_session(sid)
    assert backend.loaded == []


async def test_resume_closed_session_refused():
    g = gw()
    sid = (await g.start_session(project())).agent_session_id
    await g.close_session(sid)
    with pytest.raises(GatewayNotice) as err:
        await g.resume_session(sid)
    assert err.value.code == "SESSION_CLOSED"


async def test_prompt_to_suspended_session_resumes_and_runs_it():
    backend = FakeBackend()
    g = gw(backend)
    sid = (await g.start_session(project())).agent_session_id
    await g.suspend(sid)
    await g.submit_prompt(sid, "wake up")
    await turn_done(g, backend, sid, 1)
    assert backend.loaded == ["b-0"]
    assert backend.prompts == ["wake up"]


async def test_failed_load_releases_slot():
    backend = FakeBackend()
    g = gw(backend, max_agent_processes=1)
    sid = (await g.start_session(project())).agent_session_id
    await g.suspend(sid)

    async def bad_load(*a, **k):
        raise RuntimeError("no")

    backend.load_session = bad_load
    with pytest.raises(RuntimeError):
        await g.resume_session(sid)
    assert g._live == 0


# ---- Req 4.8 idle suspension ----


async def test_clamp_idle_minutes():
    assert clamp_idle_minutes(None) == 15
    assert clamp_idle_minutes("5") == 15
    assert clamp_idle_minutes(True) == 15
    assert clamp_idle_minutes(0) == 1
    assert clamp_idle_minutes(-3) == 1
    assert clamp_idle_minutes(1) == 1
    assert clamp_idle_minutes(240) == 240
    assert clamp_idle_minutes(1000) == 240
    assert clamp_idle_minutes(30) == 30


async def test_idle_timer_armed_with_project_timeout():
    g = gw()
    sid = (await g.start_session(project(idle=7))).agent_session_id
    rt = g._runtimes[sid]
    assert rt.idle_handle is not None
    # timer is scheduled 7 minutes from now
    remaining = rt.idle_handle.when() - asyncio.get_running_loop().time()
    assert 6.9 * 60 < remaining <= 7 * 60


async def test_idle_timer_default_is_15_minutes():
    g = gw()
    sid = (await g.start_session(project())).agent_session_id
    rt = g._runtimes[sid]
    remaining = rt.idle_handle.when() - asyncio.get_running_loop().time()
    assert 14.9 * 60 < remaining <= 15 * 60


async def test_idle_timer_cancelled_while_running():
    backend = FakeBackend()
    backend.gate = asyncio.Event()
    g = gw(backend)
    sid = (await g.start_session(project())).agent_session_id
    await g.submit_prompt(sid, "go")
    await settle()
    assert g._runtimes[sid].idle_handle is None
    backend.gate.set()
    await wait_status(g, sid, SessionStatus.IDLE)
    assert g._runtimes[sid].idle_handle is not None


async def test_suspend_stops_child_frees_slot_keeps_record():
    backend = FakeBackend()
    store = MemStore()
    g = gw(backend, store)
    sid = (await g.start_session(project())).agent_session_id
    assert await g.suspend(sid, "idle-timeout")
    assert g.get(sid).status is SessionStatus.SUSPENDED
    assert backend.closed == ["b-0"]
    assert g._live == 0
    assert store.rows[sid].status is SessionStatus.SUSPENDED


async def test_suspend_refused_while_running():
    backend = FakeBackend()
    backend.gate = asyncio.Event()
    g = gw(backend)
    sid = (await g.start_session(project())).agent_session_id
    await g.submit_prompt(sid, "go")
    await settle()
    assert not await g.suspend(sid)
    assert backend.closed == []
    backend.gate.set()


async def test_suspend_twice_is_noop():
    g = gw()
    sid = (await g.start_session(project())).agent_session_id
    assert await g.suspend(sid)
    assert not await g.suspend(sid)


# ---- Req 4.9 close ----


async def test_close_cancels_running_turn_stops_child_keeps_record():
    backend = FakeBackend()
    backend.gate = asyncio.Event()
    store = MemStore()
    g = gw(backend, store)
    sid = (await g.start_session(project())).agent_session_id
    await g.submit_prompt(sid, "a")
    await g.submit_prompt(sid, "b")
    await settle()
    rec = await g.close_session(sid)
    assert rec.status is SessionStatus.CLOSED
    assert backend.cancelled == ["b-0"]
    assert backend.closed == ["b-0"]
    assert g._live == 0
    assert sid in store.rows
    assert g.get(sid).status is SessionStatus.CLOSED
    assert backend.prompts == ["a"]


async def test_prompt_after_close_is_refused():
    g = gw()
    sid = (await g.start_session(project())).agent_session_id
    await g.close_session(sid)
    with pytest.raises(GatewayNotice) as err:
        await g.submit_prompt(sid, "late")
    assert err.value.code == "SESSION_CLOSED"


async def test_closed_status_is_terminal():
    g = gw()
    sid = (await g.start_session(project())).agent_session_id
    await g.close_session(sid)
    assert not await g.suspend(sid)
    assert g.get(sid).status is SessionStatus.CLOSED


# ---- Req 4.10 delete ----


async def test_delete_removes_records_and_does_not_touch_kiro_by_default():
    deleted: list[str] = []

    async def kiro_delete(bsid: str) -> None:
        deleted.append(bsid)

    store = MemStore()
    g = gw(store=store, kiro_delete=kiro_delete)
    sid = (await g.start_session(project())).agent_session_id
    await g.delete_session(sid)
    assert sid not in store.rows
    assert deleted == []
    with pytest.raises(GatewayNotice) as err:
        g.get(sid)
    assert err.value.code == "SESSION_NOT_FOUND"


async def test_delete_with_kiro_option_deletes_kiro_session():
    deleted: list[str] = []

    async def kiro_delete(bsid: str) -> None:
        deleted.append(bsid)

    g = gw(kiro_delete=kiro_delete)
    sid = (await g.start_session(project())).agent_session_id
    await g.delete_session(sid, delete_in_kiro=True)
    assert deleted == ["b-0"]


async def test_delete_closes_a_live_session_first():
    backend = FakeBackend()
    g = gw(backend)
    sid = (await g.start_session(project())).agent_session_id
    await g.delete_session(sid)
    assert backend.closed == ["b-0"]
    assert g._live == 0


# ---- Req 4.11 listing ----


async def test_list_orders_newest_activity_first_and_filters_by_project():
    g = gw(max_agent_processes=4)
    p1, p2 = project(), project()
    a = (await g.start_session(p1)).agent_session_id
    b = (await g.start_session(p1)).agent_session_id
    c = (await g.start_session(p2)).agent_session_id
    g._runtimes[a].record.last_activity_at = 1000
    g._runtimes[b].record.last_activity_at = 3000
    g._runtimes[c].record.last_activity_at = 9000
    ids = [r.agent_session_id for r in g.list_sessions(p1.project_id)]
    assert ids == [b, a]
    assert [r.agent_session_id for r in g.list_sessions(p2.project_id)] == [c]
    assert g.list_sessions("nope") == []


# ---- Req 18.4, 18.6 ----


async def test_agent_limit_reached_on_start():
    g = gw(max_agent_processes=2)
    await g.start_session(project())
    await g.start_session(project())
    with pytest.raises(GatewayNotice) as err:
        await g.start_session(project())
    assert err.value.code == "AGENT_LIMIT_REACHED"


async def test_default_limit_is_two():
    g = gw()
    await g.start_session(project())
    await g.start_session(project())
    with pytest.raises(GatewayNotice):
        await g.start_session(project())


@pytest.mark.parametrize("configured,effective", [(0, 1), (-5, 1), (1, 1), (4, 4), (9, 4)])
async def test_limit_is_clamped_to_1_through_4(configured, effective):
    g = gw(max_agent_processes=configured)
    for _ in range(effective):
        await g.start_session(project())
    with pytest.raises(GatewayNotice) as err:
        await g.start_session(project())
    assert err.value.code == "AGENT_LIMIT_REACHED"


async def test_limit_applies_to_resume_too():
    g = gw(max_agent_processes=1)
    first = (await g.start_session(project())).agent_session_id
    await g.suspend(first)
    await g.start_session(project())
    with pytest.raises(GatewayNotice) as err:
        await g.resume_session(first)
    assert err.value.code == "AGENT_LIMIT_REACHED"
    assert g.get(first).status is SessionStatus.SUSPENDED


async def test_suspend_frees_slot_for_another_session():
    g = gw(max_agent_processes=1)
    first = (await g.start_session(project())).agent_session_id
    await g.suspend(first)
    await g.start_session(project())


async def test_low_memory_refuses_start_and_names_amount():
    backend = FakeBackend()
    g = gw(backend, available_bytes_fn=lambda: 1 * GIB, memory_floor=2 * GIB)
    with pytest.raises(GatewayNotice) as err:
        await g.start_session(project())
    assert err.value.code == "LOW_MEMORY"
    assert str(1 * GIB) in err.value.message
    assert backend.started == []
    assert g._live == 0


async def test_memory_exactly_at_floor_is_allowed():
    g = gw(available_bytes_fn=lambda: 2 * GIB, memory_floor=2 * GIB)
    await g.start_session(project())


async def test_low_memory_refuses_resume():
    mem = {"v": 100 * GIB}
    g = gw(available_bytes_fn=lambda: mem["v"])
    sid = (await g.start_session(project())).agent_session_id
    await g.suspend(sid)
    mem["v"] = 1
    with pytest.raises(GatewayNotice) as err:
        await g.resume_session(sid)
    assert err.value.code == "LOW_MEMORY"


async def test_failed_start_releases_slot():
    backend = FakeBackend()
    g = gw(backend, max_agent_processes=1)

    async def bad(*a, **k):
        raise RuntimeError("spawn failed")

    good = backend.start_session
    backend.start_session = bad
    with pytest.raises(RuntimeError):
        await g.start_session(project())
    backend.start_session = good
    await g.start_session(project())


# ---- failures and child exit ----


async def test_backend_prompt_error_marks_failed():
    backend = FakeBackend()
    backend.fail_prompt = True
    g = gw(backend)
    sid = (await g.start_session(project())).agent_session_id
    await g.submit_prompt(sid, "x")
    await wait_status(g, sid, SessionStatus.FAILED)
    with pytest.raises(GatewayNotice):
        await g.submit_prompt(sid, "again")


async def test_child_exit_marks_interrupted_frees_slot_and_can_resume():
    backend = FakeBackend()
    g = gw(backend, max_agent_processes=1)
    sid = (await g.start_session(project())).agent_session_id
    await g.child_exit(sid, 137)
    assert g.get(sid).status is SessionStatus.INTERRUPTED
    assert g._live == 0
    await g.resume_session(sid)
    assert g.get(sid).status is SessionStatus.IDLE


async def test_unknown_session_raises_not_found():
    g = gw()
    with pytest.raises(GatewayNotice) as err:
        await g.submit_prompt(str(uuid.uuid4()), "x")
    assert err.value.code == "SESSION_NOT_FOUND"


# ---- Req 16.1, 19.6 subscribers ----


async def test_status_events_reach_every_subscriber_with_increasing_seq():
    g = gw()
    sid = (await g.start_session(project())).agent_session_id
    got_a, got_b = [], []

    async def sub_a(e):
        got_a.append(e)

    async def sub_b(e):
        got_b.append(e)

    g.subscribe(sid, sub_a)
    g.subscribe(sid, sub_b)
    await g.submit_prompt(sid, "go")
    await turn_done(g, FakeBackend_of(g), sid, 1)
    assert got_a and [e.seq for e in got_a] == [e.seq for e in got_b]
    seqs = [e.seq for e in got_a]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
    assert all(e.kind is AgentEventKind.STATUS for e in got_a)
    assert [e.payload["status"] for e in got_a][:1] == ["RUNNING"]


async def test_unsubscribe_stops_delivery():
    g = gw()
    sid = (await g.start_session(project())).agent_session_id
    got = []

    async def sub(e):
        got.append(e)

    off = g.subscribe(sid, sub)
    off()
    await g.suspend(sid)
    assert got == []


async def test_failing_subscriber_does_not_break_others_or_the_session():
    g = gw()
    sid = (await g.start_session(project())).agent_session_id
    got = []

    async def bad(e):
        raise RuntimeError("client gone")

    async def good(e):
        got.append(e)

    g.subscribe(sid, bad)
    g.subscribe(sid, good)
    await g.submit_prompt(sid, "go")
    await turn_done(g, FakeBackend_of(g), sid, 1)
    assert got


async def test_session_continues_when_all_clients_disconnect():
    backend = FakeBackend()
    backend.gate = asyncio.Event()
    g = gw(backend)
    sid = (await g.start_session(project())).agent_session_id

    async def sub(e): ...

    off = g.subscribe(sid, sub)
    await g.submit_prompt(sid, "long")
    await settle()
    off()
    backend.gate.set()
    await wait_status(g, sid, SessionStatus.IDLE)
    assert backend.prompts == ["long"]
