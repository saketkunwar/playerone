"""Wave 4 wiring, 1.1 / 1.2 / 1.5 / 1.7: agent messages on the bridge, sessions, facts, approvals."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from capme.agent.facts import facts_title
from capme.agent.models import AgentEventKind

from agent_wire_env import Rig, rig  # noqa: F401  (fixture)
from test_agent_wiring_orchestrator_unit import FakeBackend, emit, end, permission, tool

pytestmark = pytest.mark.asyncio


async def say(be: FakeBackend, sink: Any, text: str) -> None:
    await emit(sink, AgentEventKind.MESSAGE_CHUNK, {"text": "Hello."})
    await end(sink)


async def test_start_replies_with_session_and_capabilities_and_streams_events(rig: Rig) -> None:
    c = await rig.connect()
    sid = await rig.start(c)
    session = c.of("agent.session")[0]["session"]
    assert session["project_id"] == str(rig.project.project_id)
    assert session["capabilities"]["modes"] is True
    assert session["capabilities"]["usage"] is False
    # the start event is delivered from seq 1
    await rig.until(lambda: any(e["seq"] == 1 for e in c.of("agent.event")))
    rig.backend.behaviours.append(say)
    await rig.send(c, "agent.prompt", {"agent_session_id": sid, "text": "hi", "input": "TEXT"})
    await rig.idle(sid)
    seqs = [e["seq"] for e in c.of("agent.event")]
    assert seqs == sorted(set(seqs)) and seqs[0] == 1
    kinds = [e["event"]["kind"] for e in c.of("agent.event")]
    assert "MESSAGE_CHUNK" in kinds and "TURN_END" in kinds
    assert rig.backend.prompts == ["hi"]


async def test_unknown_archived_project_and_invalid_control_give_notices(rig: Rig) -> None:
    c = await rig.connect()
    await rig.send(c, "agent.control", {"action": "start", "agent_session_id": None, "project_id": str(uuid4()), "backend": None, "mode": None})
    assert c.of("notice")[-1]["code"] == "PROJECT_NOT_FOUND"
    await rig.store.archive(rig.project.project_id)
    await rig.send(c, "agent.control", {"action": "start", "agent_session_id": None, "project_id": str(rig.project.project_id), "backend": None, "mode": None})
    assert c.of("notice")[-1]["code"] == "PROJECT_ARCHIVED"
    await rig.send(c, "agent.control", {"action": "start", "agent_session_id": None, "project_id": None, "backend": None, "mode": None})
    assert c.of("notice")[-1]["code"] == "INVALID_PAYLOAD"
    await rig.send(c, "agent.prompt", {"agent_session_id": str(uuid4()), "text": "x", "input": "TEXT"})
    assert c.of("notice")[-1]["code"] == "SESSION_NOT_FOUND"
    assert c.of("agent.session") == []


async def test_subscription_is_dropped_on_disconnect(rig: Rig) -> None:
    c = await rig.connect()
    sid = await rig.start(c)
    gateway = rig.stack.gateway
    runtime = gateway._runtimes[sid]
    before = len(runtime.subscribers)
    assert before >= 2  # the status watcher and this client
    await rig.bridge.on_disconnect(c.conn)
    assert len(runtime.subscribers) == before - 1


async def test_later_client_gets_stored_sessions_with_capabilities(rig: Rig) -> None:
    c = await rig.connect()
    sid = await rig.start(c)
    d = await rig.connect("android")
    rows = d.of("agent.session")
    assert [r["session"]["agent_session_id"] for r in rows] == [sid]
    assert rows[0]["session"]["capabilities"]["available_modes"] == ["vibe", "spec"]
    assert rows[0]["session"]["status"] == "IDLE"


async def test_status_change_is_sent_to_all_clients(rig: Rig) -> None:
    c = await rig.connect()
    d = await rig.connect("android")
    sid = await rig.start(c)
    rig.backend.behaviours.append(say)
    await rig.send(c, "agent.prompt", {"agent_session_id": sid, "text": "hi", "input": "TEXT"})
    await rig.idle(sid)
    await rig.until(lambda: d.of("agent.session") and d.of("agent.session")[-1]["session"]["status"] == "IDLE" and len(d.of("agent.session")) >= 3)
    statuses = [r["session"]["status"] for r in d.of("agent.session")]
    assert "RUNNING" in statuses


async def test_set_mode_needs_advertised_modes(tmp_path: Path) -> None:
    from agent_wire_env import make_rig

    r, close = await make_rig(tmp_path, modes=False)
    try:
        c = await r.connect()
        sid = await r.start(c)
        await r.send(c, "agent.control", {"action": "set_mode", "agent_session_id": sid, "project_id": None, "backend": None, "mode": "spec"})
        assert c.of("notice")[-1]["code"] == "MODES_UNSUPPORTED"
        assert r.backend.mode_calls == []
    finally:
        await close()


async def test_set_mode_cancel_and_close_run(rig: Rig) -> None:
    c = await rig.connect()
    sid = await rig.start(c)
    await rig.send(c, "agent.control", {"action": "set_mode", "agent_session_id": sid, "project_id": None, "backend": None, "mode": "spec"})
    assert rig.backend.mode_calls == ["spec"]
    await rig.send(c, "agent.control", {"action": "cancel", "agent_session_id": sid, "project_id": None, "backend": None, "mode": None})
    await rig.send(c, "agent.control", {"action": "close", "agent_session_id": sid, "project_id": None, "backend": None, "mode": None})
    assert c.of("agent.session")[-1]["session"]["status"] == "CLOSED"


async def test_subscribe_replays_events_and_facts_for_a_stored_session(rig: Rig) -> None:
    c = await rig.connect()
    sid = await rig.start(c)
    rig.backend.behaviours.append(say)
    await rig.send(c, "agent.prompt", {"agent_session_id": sid, "text": "hi", "input": "TEXT"})
    await rig.idle(sid)
    d = await rig.connect("android")
    await rig.send(d, "agent.subscribe", {"agent_session_id": sid, "from_seq": 1})
    assert [e["seq"] for e in d.of("agent.event")][0] == 1
    facts = d.of("agent.facts")
    assert [f["turn_index"] for f in facts] == [1]
    assert facts[0]["facts"]["stop_reason"] == "END_TURN"
    # a session this backend never ran is refused
    await rig.send(d, "agent.subscribe", {"agent_session_id": str(uuid4()), "from_seq": 1})
    assert d.of("notice")[-1]["code"] == "SESSION_NOT_FOUND"


async def test_agent_facts_arrive_at_turn_end_with_files_and_the_facts_source_is_registered_once(rig: Rig) -> None:
    async def edit_turn(be: FakeBackend, sink: Any, text: str) -> None:
        (rig.root / "new.txt").write_text("x")
        await tool(sink, "t1", "edit", "completed", {"path": "new.txt"})
        await emit(sink, AgentEventKind.MESSAGE_CHUNK, {"text": "Done."})
        await end(sink)

    c = await rig.connect()
    sid = await rig.start(c)
    rig.backend.behaviours.append(edit_turn)
    await rig.send(c, "agent.prompt", {"agent_session_id": sid, "text": "edit", "input": "TEXT"})
    await rig.idle(sid)
    facts = c.of("agent.facts")
    assert facts, "no agent.facts"
    first = facts[0]
    assert first["agent_session_id"] == sid and first["turn_index"] == 1
    assert "new.txt" in first["facts"]["files_changed"]
    assert any(r["label"] == "Files changed" for r in first["facts"]["rows"])
    assert first["facts"]["presenter_status"] == "SKIPPED"  # no LLM provider in this rig
    # the work diff and the ungated rows (an unapproved write) are stored for replay
    row = await rig.l3.fetchone("SELECT available FROM work_diffs WHERE agent_session_id = ?", (sid,))
    assert row is not None and row[0] == 1
    status = await rig.l3.fetchone(
        "SELECT presenter_status FROM turn_records WHERE agent_session_id = ? AND turn_index = 1", (sid,)
    )
    assert status is not None and status[0] == "SKIPPED"
    store = rig.stack.sources_for(rig.stack.gateway._runtimes[sid].project)
    title = facts_title(sid, 1)
    assert [h.title for h in [await store.resolve(title)] if h is not None] == [title]
    assert len(await store.history(title)) == 1


async def test_answered_agent_proposal_is_withdrawn_from_the_other_clients(rig: Rig) -> None:
    c1 = await rig.connect()
    c2 = await rig.connect("android")
    sid = await rig.start(c1)

    async def ask(be: FakeBackend, sink: Any, text: str) -> None:
        await emit(sink, AgentEventKind.PERMISSION_REQUEST, permission(7, "t7", "execute", {"command": "ls"}))
        await be.event_for(7).wait()
        await end(sink)

    rig.backend.behaviours.append(ask)
    await rig.send(c1, "agent.prompt", {"agent_session_id": sid, "text": "go", "input": "TEXT"})
    await rig.until(lambda: c1.of("hitl.request") and c2.of("hitl.request"))
    pid = c1.of("hitl.request")[0]["proposal_id"]
    await rig.send(c1, "hitl.answer", {"proposal_id": pid, "decision": "DECLINE", "surface": "TAP", "confirmation_step": 1})
    await rig.until(lambda: c2.of("hitl.request.withdrawn"))
    assert c2.of("hitl.request.withdrawn")[0]["proposal_id"] == pid
    assert c1.of("hitl.request.withdrawn") == []
    await rig.idle(sid)


async def test_resolving_an_ungated_entry_releases_the_hold(rig: Rig) -> None:
    c = await rig.connect()
    sid = await rig.start(c)

    async def sneaky(be: FakeBackend, sink: Any, text: str) -> None:
        (rig.root / "sneaky.txt").write_text("boo")
        await emit(sink, AgentEventKind.MESSAGE_CHUNK, {"text": "Done."})
        await end(sink)

    rig.backend.behaviours.append(sneaky)
    await rig.send(c, "agent.prompt", {"agent_session_id": sid, "text": "go", "input": "TEXT"})
    await rig.idle(sid)
    assert await rig.stack.ungated.unresolved(sid) == 1
    await rig.send(c, "agent.prompt", {"agent_session_id": sid, "text": "again", "input": "TEXT"})
    assert rig.backend.prompts == ["go"]  # held
    facts = c.of("agent.facts")[0]["facts"]
    assert facts["ungated"] and "sneaky.txt" in facts["ungated"][0]
    entry = (await rig.ledger.unresolved_for_hydration())[0]
    await rig.send(c, "ledger.resolve", {"entry_id": str(entry.entry_id)})
    assert await rig.stack.ungated.unresolved(sid) == 0
    await rig.send(c, "agent.prompt", {"agent_session_id": sid, "text": "again", "input": "TEXT"})
    await rig.idle(sid)
    assert rig.backend.prompts == ["go", "again"]


async def test_desk_open_request_reaches_only_desktops(rig: Rig) -> None:
    phone = await rig.connect("android")
    desk = await rig.connect("desktop")
    sid = str(uuid4())
    await rig.send(phone, "desk.open.request", {"agent_session_id": sid, "turn_index": 2})
    assert desk.of("desk.open") == [{"agent_session_id": sid, "turn_index": 2}]
    assert phone.of("desk.open") == []
    assert phone.of("notice")[-1]["code"] == "DESK_OPENED"


async def test_desk_open_request_without_a_desktop_tells_the_phone(rig: Rig) -> None:
    phone = await rig.connect("android")
    await rig.send(phone, "desk.open.request", {"agent_session_id": str(uuid4()), "turn_index": 0})
    assert phone.of("notice")[-1]["code"] == "NO_DESK_CONNECTED"


async def test_replayed_facts_keep_the_approval_decisions_of_the_live_facts(rig: Rig) -> None:
    c = await rig.connect()
    sid = await rig.start(c)

    async def ask(be: FakeBackend, sink: Any, text: str) -> None:
        await emit(sink, AgentEventKind.PERMISSION_REQUEST, permission(7, "t7", "edit", {"path": "a.txt", "text": "x"}))
        await be.event_for(7).wait()
        await end(sink)

    rig.backend.behaviours.append(ask)
    await rig.send(c, "agent.prompt", {"agent_session_id": sid, "text": "go", "input": "TEXT"})
    await rig.until(lambda: c.of("hitl.request"))
    pid = c.of("hitl.request")[0]["proposal_id"]
    await rig.send(c, "hitl.answer", {"proposal_id": pid, "decision": "APPROVE", "surface": "DESKTOP_DIFF", "confirmation_step": 2})
    await rig.idle(sid)
    await rig.until(lambda: c.of("agent.facts"))
    live = {r["label"]: r["value"] for r in c.of("agent.facts")[-1]["facts"]["rows"]}
    assert live["Approved"] == "1"
    d = await rig.connect("android")
    await rig.send(d, "agent.subscribe", {"agent_session_id": sid, "from_seq": 1})
    replayed = {r["label"]: r["value"] for r in d.of("agent.facts")[-1]["facts"]["rows"]}
    assert replayed == live
