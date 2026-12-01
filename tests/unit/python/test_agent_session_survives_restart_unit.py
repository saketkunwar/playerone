"""A session stored by an earlier backend process can be prompted, resumed and closed (Req 4.7, 19.3).

Before this, the gateway kept its sessions in memory only: after a restart every stored session answered
SESSION_NOT_FOUND to a prompt or a Resume, so no work could go on in it.
"""

from __future__ import annotations

import pytest

from capme.agent.models import AgentEventKind

from agent_wire_env import Rig, rig  # noqa: F401  (fixture)
from test_agent_wiring_orchestrator_unit import emit, end

pytestmark = pytest.mark.asyncio


async def say(be: object, sink: object, text: str) -> None:
    await emit(sink, AgentEventKind.MESSAGE_CHUNK, {"text": "Hello."})
    await end(sink)


def restart(rig: Rig) -> None:
    """What a new backend process has: the stored records and no runtime in the gateway."""
    rig.stack.gateway._runtimes.clear()


async def test_a_stored_session_takes_a_prompt_after_a_restart(rig: Rig) -> None:
    c = await rig.connect()
    sid = await rig.start(c)
    rig.backend.behaviours.append(say)
    await rig.send(c, "agent.prompt", {"agent_session_id": sid, "text": "first", "input": "TEXT"})
    await rig.idle(sid)
    last_before = max(e["seq"] for e in c.of("agent.event"))

    restart(rig)
    assert not rig.stack.gateway.knows(sid)
    rig.backend.behaviours.append(say)
    d = await rig.connect()
    await rig.send(d, "agent.prompt", {"agent_session_id": sid, "text": "second", "input": "TEXT"})
    await rig.idle(sid)

    assert rig.backend.prompts == ["first", "second"]
    assert not [n for n in d.of("notice") if n["code"] == "SESSION_NOT_FOUND"]
    # New events continue after the stored ones; none reuses a stored seq.
    row = await rig.l3.fetchone("SELECT COUNT(*), COUNT(DISTINCT seq) FROM agent_events WHERE agent_session_id = ?", (sid,))
    assert row is not None and row[0] == row[1]
    row = await rig.l3.fetchone("SELECT MAX(seq) FROM agent_events WHERE agent_session_id = ?", (sid,))
    assert row is not None and row[0] > last_before


async def test_resume_and_close_work_for_a_stored_session(rig: Rig) -> None:
    c = await rig.connect()
    sid = await rig.start(c)
    restart(rig)
    await rig.send(c, "agent.control", {"action": "resume", "agent_session_id": sid, "project_id": None, "backend": None, "mode": None})
    assert not [n for n in c.of("notice") if n["code"] == "SESSION_NOT_FOUND"]
    assert rig.stack.gateway.knows(sid)
    assert c.of("agent.session")[-1]["session"]["status"] == "IDLE"

    restart(rig)
    await rig.send(c, "agent.control", {"action": "close", "agent_session_id": sid, "project_id": None, "backend": None, "mode": None})
    assert c.of("agent.session")[-1]["session"]["status"] == "CLOSED"


async def test_an_unknown_session_is_still_not_found(rig: Rig) -> None:
    c = await rig.connect()
    await rig.send(c, "agent.prompt", {"agent_session_id": "00000000-0000-4000-8000-000000000000", "text": "x", "input": "TEXT"})
    assert c.of("notice")[-1]["code"] == "SESSION_NOT_FOUND"
    assert not rig.stack.gateway.knows("00000000-0000-4000-8000-000000000000")


async def test_the_session_message_carries_the_hold(rig: Rig) -> None:
    c = await rig.connect()
    sid = await rig.start(c)
    assert c.of("agent.session")[-1]["session"]["hold"] == 0
    entry = await rig.ledger.create(
        message_id=None, proposal_id=None, bluf_headline="Unapproved execute tool call", csp_ref=None,
        defer_reason="UNGATED_ACTION", status="PINNED_UNRESOLVED", agent_session_id=sid,
    )
    await rig.until(lambda: c.of("agent.session")[-1]["session"]["hold"] == 1)
    await rig.ledger.transition(entry.entry_id, "RESOLVED")
    await rig.until(lambda: c.of("agent.session")[-1]["session"]["hold"] == 0)
