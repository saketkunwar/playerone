"""Task 34.3 finding: an agent request is routed from the Render_Cell of the client that sent the prompt.

Before the fix the engine gate always routed agent proposals as from DEEP_AUDIT_DESKTOP, so a HIGH_CRITICAL
request was never deferred for a KINETIC phone (engine Req 13.8; design sequence "kinetic voice prompt,
HIGH_CRITICAL action deferred to the desk"). Same fake backend and fixed classifier as
``test_agent_stack_engine_unit``; no child process, no model.
"""
from __future__ import annotations

import asyncio
from typing import Any
from uuid import UUID, uuid4

import pytest

from capme.bridge.agent_events import AgentPrompt
from capme.bridge.events import CognitiveMode
from capme.agent.sessions import MAX_QUEUED_PROMPTS
from capme.agent.voice import ReadBackController
from capme.agent.wire import PromptOrigin
from capme.csp.models import RenderCell, RiskTier
from capme.ledger.ledger import DeferReason

from test_agent_stack_engine_unit import DESK, Env, FakeWs, answer, make  # noqa: F401  (make is a fixture)
from test_agent_wiring_orchestrator_unit import FakeBackend, emit, end, permission
from capme.agent.models import AgentEventKind

pytestmark = pytest.mark.asyncio

CRITICAL = {"path": ".git/config", "text": "x"}  # a fixed Critical_Scope: floored to HIGH_CRITICAL


async def open_entries(env: Env) -> list[Any]:
    for _ in range(400):
        entries = await env.ledger.unresolved_for_hydration()
        if entries:
            return list(entries)
        await asyncio.sleep(0.01)
    raise AssertionError("no ledger entry")


async def prompt_from(env: Env, conn: Any, rid: int) -> None:
    async def turn(be: FakeBackend, sink: Any, text: str) -> None:
        await emit(sink, AgentEventKind.PERMISSION_REQUEST, permission(rid, f"t{rid}", "edit", CRITICAL))
        await be.event_for(rid).wait()
        await end(sink)

    env.be.behaviours.append(turn)
    await env.stack.wire.on_prompt(conn, AgentPrompt(agent_session_id=UUID(env.sid), text="go", input="TEXT"))


async def test_high_critical_from_a_kinetic_phone_is_deferred_and_the_desk_approves_it(make: Any) -> None:  # noqa: F811
    env: Env = await make(RiskTier.LOW)
    bridge = env.stack.wire._bridge
    phone = await bridge.on_connect(FakeWs(), uuid4(), "android")
    phone.cognitive_mode = CognitiveMode.MODE_1_KINETIC
    await prompt_from(env, phone, 7)
    entries = await open_entries(env)
    assert len(env.frames("hitl.request")) == 1  # the held request is given to the desk, not to the phone
    assert [(e.defer_reason, str(e.status)) for e in entries] == [(DeferReason.HIGH_CRITICAL_DEFERRED, "PINNED_UNRESOLVED")]
    assert env.be.answers == []  # the agent's request is held
    pid = str(entries[0].proposal_id)
    await env.desk.gate.on_answer(answer(pid, surface="DESKTOP_DIFF", step=1), DESK)
    assert env.be.answers == []
    await env.desk.gate.on_answer(answer(pid, surface="DESKTOP_DIFF", step=2), DESK)
    await env.idle()
    assert env.be.kinds() == ["allow_once"]


async def test_the_same_request_from_the_desk_is_put_to_the_desk(make: Any) -> None:  # noqa: F811
    env: Env = await make(RiskTier.LOW)
    desk = env.stack.wire._bridge.connections()[0]
    assert desk.client_type == "desktop"
    await prompt_from(env, desk, 8)
    await env.until(lambda: env.frames("hitl.request"))
    assert env.frames("hitl.request")[0]["payload"]["risk_tier"] == "HIGH_CRITICAL"
    assert await env.ledger.unresolved_for_hydration() == []
    await env.stack.gateway.cancel(env.sid)
    await env.idle()


def gated(rid: int, release: asyncio.Event) -> Any:
    """A turn that waits for ``release``, then asks for the CRITICAL write and waits for the answer."""

    async def turn(be: FakeBackend, sink: Any, text: str) -> None:
        await release.wait()
        await emit(sink, AgentEventKind.PERMISSION_REQUEST, permission(rid, f"t{rid}", "edit", CRITICAL))
        await be.event_for(rid).wait()
        await end(sink)

    return turn


async def add_phone(env: Env, mode: CognitiveMode = CognitiveMode.MODE_1_KINETIC) -> Any:
    phone = await env.stack.wire._bridge.on_connect(FakeWs(), uuid4(), "android")
    phone.cognitive_mode = mode
    return phone


def text_prompt(env: Env, text: str = "go") -> AgentPrompt:
    return AgentPrompt(agent_session_id=UUID(env.sid), text=text, input="TEXT")


async def running_origin(env: Env) -> Any:
    await env.until(lambda: env.stack.gateway.origin_of(env.sid) is not None)
    return env.stack.gateway.origin_of(env.sid)


async def test_a_queued_desk_prompt_does_not_reroute_the_running_phone_turn(make: Any) -> None:  # noqa: F811
    env: Env = await make(RiskTier.LOW)
    desk = env.stack.wire._bridge.connections()[0]
    phone = await add_phone(env)
    release_phone, release_desk = asyncio.Event(), asyncio.Event()
    release_desk.set()
    env.be.behaviours += [gated(7, release_phone), gated(8, release_desk)]
    await env.stack.wire.on_prompt(phone, text_prompt(env, "phone"))
    assert (await running_origin(env)).client_id == phone.client_id
    await env.stack.wire.on_prompt(desk, text_prompt(env, "desk"))  # queued behind the phone turn
    assert list(env.stack.gateway._runtimes[env.sid].queue) == ["desk"]
    assert env.stack.gateway.origin_of(env.sid).client_id == phone.client_id
    assert env.stack.wire.origin_cell(env.sid) is RenderCell.KINETIC_MOBILE
    release_phone.set()
    entries = await open_entries(env)  # the phone turn's request is held and given to the desk
    assert len(env.frames("hitl.request")) == 1
    assert [e.defer_reason for e in entries] == [DeferReason.HIGH_CRITICAL_DEFERRED]
    pid = str(entries[0].proposal_id)
    await env.desk.gate.on_answer(answer(pid, surface="DESKTOP_DIFF", step=1), DESK)
    await env.desk.gate.on_answer(answer(pid, surface="DESKTOP_DIFF", step=2), DESK)
    # the queued desk turn starts: its origin is the desk and its request is put to the desk (the second one)
    await env.until(lambda: len(env.frames("hitl.request")) == 2)
    assert env.stack.gateway.origin_of(env.sid).client_id == desk.client_id
    assert env.stack.wire.origin_cell(env.sid) is RenderCell.DEEP_AUDIT_DESKTOP
    assert env.frames("hitl.request")[1]["payload"]["risk_tier"] == "HIGH_CRITICAL"
    await env.stack.gateway.cancel(env.sid)
    await env.idle()
    assert env.stack.gateway.origin_of(env.sid) is None  # no turn, no origin


async def test_a_refused_prompt_does_not_change_the_origin(make: Any) -> None:  # noqa: F811
    env: Env = await make(RiskTier.LOW)
    desk = env.stack.wire._bridge.connections()[0]
    phone = await add_phone(env)
    env.be.behaviours.append(gated(7, asyncio.Event()))
    await env.stack.wire.on_prompt(phone, text_prompt(env, "phone"))
    await running_origin(env)
    for i in range(MAX_QUEUED_PROMPTS):
        await env.stack.wire.on_prompt(phone, text_prompt(env, f"q{i}"))
    before = len(env.ws.frames)
    await env.stack.wire.on_prompt(desk, text_prompt(env, "desk"))  # PROMPT_QUEUE_FULL
    assert any(f["payload"].get("code") == "PROMPT_QUEUE_FULL" for f in env.ws.frames[before:] if f["type"] == "notice")
    assert env.stack.gateway.origin_of(env.sid).client_id == phone.client_id
    assert env.stack.wire.origin_cell(env.sid) is RenderCell.KINETIC_MOBILE
    await env.stack.gateway.close_session(env.sid)
    await env.stack.wire.on_prompt(desk, text_prompt(env, "late"))  # SESSION_CLOSED
    assert env.stack.gateway.origin_of(env.sid) is None


async def test_a_voice_prompt_carries_its_origin(make: Any) -> None:  # noqa: F811
    env: Env = await make(RiskTier.LOW)
    desk = env.stack.wire._bridge.connections()[0]
    phone = await add_phone(env)
    await env.stack.wire.on_prompt(desk, text_prompt(env, "earlier"))  # a finished desk turn: no leftover origin
    await env.idle()
    release = asyncio.Event()
    env.be.behaviours.append(gated(9, release))
    said: list[str] = []

    async def say(text: str, **kw: Any) -> None:
        said.append(text)

    async def no_sleep(_: float) -> None:
        return None

    voice = ReadBackController(
        say=say,
        submit_prompt=env.stack.wire.voice_submitter(phone, env.sid),
        session_id=env.sid,
        sleep=no_sleep,
    )
    assert await voice.on_transcript("change the config") == "sent"
    origin = await running_origin(env)
    assert origin == PromptOrigin(phone.client_id, RenderCell.KINETIC_MOBILE)
    release.set()
    entries = await open_entries(env)
    assert len(env.frames("hitl.request")) == 1  # held for the desk: the desk is given it
    assert [e.defer_reason for e in entries] == [DeferReason.HIGH_CRITICAL_DEFERRED]
    await env.stack.gateway.cancel(env.sid)
    await env.idle()


async def test_a_phone_that_left_keeps_the_cell_it_prompted_from(make: Any) -> None:  # noqa: F811
    env: Env = await make(RiskTier.LOW)
    bridge = env.stack.wire._bridge
    phone = await add_phone(env)
    assert env.stack.wire.origin_cell(env.sid) is None  # no turn yet
    release = asyncio.Event()
    env.be.behaviours.append(gated(9, release))
    await env.stack.wire.on_prompt(phone, text_prompt(env))
    await running_origin(env)
    await bridge.on_disconnect(phone)
    again = await add_phone(env, CognitiveMode.MODE_3_DEEP_AUDIT)  # reconnects under a new client id
    assert again.client_id != phone.client_id
    assert env.stack.wire.origin_cell(env.sid) is RenderCell.KINETIC_MOBILE
    release.set()
    entries = await open_entries(env)
    assert len(env.frames("hitl.request")) == 1  # held for the desk: the desk is given it
    assert [e.defer_reason for e in entries] == [DeferReason.HIGH_CRITICAL_DEFERRED]
    await env.stack.gateway.cancel(env.sid)
    await env.idle()


@pytest.mark.parametrize(
    ("at_prompt", "at_request", "deferred", "cell"),
    [
        (CognitiveMode.MODE_1_KINETIC, CognitiveMode.MODE_3_DEEP_AUDIT, False, RenderCell.DEEP_AUDIT_MOBILE),
        (CognitiveMode.MODE_3_DEEP_AUDIT, CognitiveMode.MODE_1_KINETIC, True, RenderCell.KINETIC_MOBILE),
        (CognitiveMode.MODE_3_DEEP_AUDIT, CognitiveMode.MODE_2_GLANCEABLE, True, RenderCell.GLANCEABLE_MOBILE),
    ],
)
async def test_the_mode_at_request_time_decides_while_the_phone_is_connected(  # noqa: F811
    make: Any, at_prompt: CognitiveMode, at_request: CognitiveMode, deferred: bool, cell: RenderCell
) -> None:
    """Engine Req 13.8 defers WHILE the Cognitive_Mode is KINETIC or GLANCEABLE when the request arrives."""
    env: Env = await make(RiskTier.LOW)
    phone = await add_phone(env, at_prompt)
    release = asyncio.Event()
    env.be.behaviours.append(gated(7, release))
    await env.stack.wire.on_prompt(phone, text_prompt(env))
    await running_origin(env)
    phone.cognitive_mode = at_request
    assert env.stack.wire.origin_cell(env.sid) is cell
    release.set()
    if deferred:
        assert [e.defer_reason for e in await open_entries(env)] == [DeferReason.HIGH_CRITICAL_DEFERRED]
        assert len(env.frames("hitl.request")) == 1  # held for the desk: the desk is given it
    else:
        await env.until(lambda: env.frames("hitl.request"))
        assert await env.ledger.unresolved_for_hydration() == []
    await env.stack.gateway.cancel(env.sid)
    await env.idle()


async def test_origin_state_is_dropped_when_the_session_closes_or_is_deleted(make: Any) -> None:  # noqa: F811
    env: Env = await make(RiskTier.LOW)
    gw = env.stack.gateway
    phone = await add_phone(env)
    env.be.behaviours.append(gated(7, asyncio.Event()))
    await env.stack.wire.on_prompt(phone, text_prompt(env))
    await running_origin(env)
    await gw.close_session(env.sid)
    assert gw.origin_of(env.sid) is None and gw._runtimes[env.sid].origin is None
    await gw.delete_session(env.sid)
    assert env.sid not in gw._runtimes and gw.origin_of(env.sid) is None
    assert not hasattr(env.stack.wire, "_prompt_client")  # the wire keeps no per-session origin map
