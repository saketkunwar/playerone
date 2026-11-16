"""Task 34.3 finding: a prompt submitted while the gateway sends the IDLE status was queued and never run.

``_drain`` read the queue, left its loop, then awaited the IDLE status. A prompt arriving in that await saw a running
drain, joined the queue, and nobody drained it (the session showed IDLE and the prompt vanished). Seen in the live
run when a client sends its next prompt as soon as it sees TURN_END.
"""
from __future__ import annotations

import asyncio
from typing import Any

import pytest

from capme.agent.models import AgentEvent, AgentEventKind

from test_agent_stack_engine_unit import Env, make  # noqa: F401  (make is a fixture)

pytestmark = pytest.mark.asyncio


async def test_a_prompt_sent_during_the_idle_status_still_runs(make: Any) -> None:  # noqa: F811
    env: Env = await make(None)
    sent: list[str] = []

    async def on_event(event: AgentEvent) -> None:
        if event.kind is AgentEventKind.STATUS and event.payload.get("status") == "IDLE" and not sent:
            sent.append("second")
            await env.stack.gateway.submit_prompt(env.sid, "second")

    env.stack.gateway.subscribe(env.sid, on_event)
    await env.stack.gateway.submit_prompt(env.sid, "first")
    for _ in range(500):
        if env.be.prompts == ["first", "second"] and not env.stack.gateway._runtimes[env.sid].running:
            break
        await asyncio.sleep(0.01)
    assert env.be.prompts == ["first", "second"]
    assert not env.stack.gateway._runtimes[env.sid].running
