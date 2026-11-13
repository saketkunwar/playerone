"""Unit tests for task 17.1: Turn_Record and Span_Tool wired into the Agent_Gateway turn loop.

Uses a scripted in-process backend, so there is no child process and no kiro-cli.
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import tempfile
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import pytest_asyncio

from capme.agent import gateway as gateway_module
from capme.agent.gateway import AgentGateway
from capme.agent.models import AgentEventKind, Selected, SessionStatus
from capme.agent.turn_record import ZERO_HASH, verify_hash_chain
from capme.memory.l3 import L3Store
from capme.memory.l4 import L4Store
from capme.sources.store import LocalFileSourceStore

pytestmark = pytest.mark.asyncio

SOURCE_ID = "b" * 64
Behaviour = Callable[["ScriptedBackend", Any, str], Awaitable[None]]


class ScriptedBackend:
    """Backend whose turns are async functions; it keeps the sink the gateway gave it."""

    def __init__(self) -> None:
        self.sink: Any = None
        self.behaviours: list[Behaviour] = []
        self.release = asyncio.Event()
        self.entered = asyncio.Event()
        self.answers: list[Any] = []
        self.started_kwargs: list[dict[str, Any]] = []
        self.load_kwargs: list[dict[str, Any]] = []
        self.on_load: Callable[[Any], Awaitable[None]] | None = None
        self.n = 0

    async def capabilities(self) -> Any:
        return SimpleNamespace(resume=True)

    async def start_session(self, project: Any, sink: Any, **kw: Any) -> Any:
        self.n += 1
        self.sink = sink
        self.started_kwargs.append(kw)
        return SimpleNamespace(backend_session_id=f"b{self.n}", backend="fake")

    async def load_session(self, project: Any, bsid: str, sink: Any, **kw: Any) -> Any:
        self.sink = sink
        self.load_kwargs.append(kw)
        if self.on_load is not None:
            await self.on_load(sink)
        return SimpleNamespace(backend_session_id=bsid, backend="fake")

    async def prompt(self, session: Any, text: str) -> None:
        behaviour = self.behaviours.pop(0) if self.behaviours else normal_turn
        await behaviour(self, self.sink, text)

    async def cancel(self, session: Any) -> None:
        self.release.set()

    async def answer_permission(self, session: Any, request_id: Any, outcome: Any) -> None:
        self.answers.append((request_id, outcome))
        self.release.set()

    async def close_session(self, session: Any) -> None: ...


async def emit(sink: Any, kind: AgentEventKind, payload: dict[str, Any]) -> None:
    await sink.emit(0, kind, payload, 1_700_000_000_000)


async def normal_turn(be: ScriptedBackend, sink: Any, text: str) -> None:
    await emit(sink, AgentEventKind.MESSAGE_CHUNK, {"text": f"answer to {text}"})
    sink.raw_message({"jsonrpc": "2.0", "method": "session/update", "params": {"tag": "live"}})
    await emit(sink, AgentEventKind.USAGE, {"credits": 0.5, "input_tokens": 10, "output_tokens": 4, "context_percent": None})
    await emit(sink, AgentEventKind.TURN_END, {"stop_reason": "END_TURN"})


async def blocking_turn(be: ScriptedBackend, sink: Any, text: str) -> None:
    await emit(sink, AgentEventKind.MESSAGE_CHUNK, {"text": "started"})
    be.entered.set()
    await be.release.wait()


async def cancellable_turn(be: ScriptedBackend, sink: Any, text: str) -> None:
    await blocking_turn(be, sink, text)
    await emit(sink, AgentEventKind.TURN_END, {"stop_reason": "CANCELLED"})


async def failing_turn(be: ScriptedBackend, sink: Any, text: str) -> None:
    await emit(sink, AgentEventKind.MESSAGE_CHUNK, {"text": "partial"})
    raise RuntimeError("boom")


def _project() -> Any:
    return SimpleNamespace(project_id="p1", root=Path.cwd(), idle_timeout_minutes=15, trusted_tools=[])


@pytest_asyncio.fixture
async def stores(tmp_path: Path) -> AsyncIterator[tuple[L3Store, LocalFileSourceStore]]:
    l3 = await L3Store.open(tmp_path / "l3.db")
    l4 = await L4Store.open(tmp_path / "l4.db")
    sources = LocalFileSourceStore("p1", tmp_path / "snap", tmp_path / "l4.db", l4=l4, l3=l3)
    try:
        yield l3, sources
    finally:
        await l3.close()
        await l4.close()


@pytest.fixture
def sink_dir() -> Any:
    path = Path(tempfile.mkdtemp(prefix="cs", dir="/tmp"))
    yield path
    shutil.rmtree(path, ignore_errors=True)


def _gateway(
    backend: ScriptedBackend,
    stores: tuple[L3Store, LocalFileSourceStore],
    sink_dir: Path | None = None,
) -> AgentGateway:
    l3, sources = stores
    return AgentGateway(
        backend, memory_floor=0, turn_db=l3, turn_sources=lambda project: sources,
        span_socket_dir=sink_dir, data_dir=Path("/tmp/capme-data") if sink_dir else None,
    )


async def _idle(gw: AgentGateway, sid: str, timeout: float = 5.0) -> None:
    async def poll() -> None:
        while gw.get(sid).status is not SessionStatus.IDLE or gw._runtimes[sid].running:
            await asyncio.sleep(0.01)

    await asyncio.wait_for(poll(), timeout)


async def _until(predicate: Callable[[], bool], timeout: float = 5.0) -> None:
    async def poll() -> None:
        while not predicate():
            await asyncio.sleep(0.01)

    await asyncio.wait_for(poll(), timeout)


async def _lines(l3: L3Store, sid: str, index: int) -> list[dict[str, Any]]:
    rows = await l3.fetchall(
        "SELECT line FROM turn_record_lines WHERE agent_session_id = ? AND turn_index = ? ORDER BY line_no",
        (sid, index),
    )
    return [json.loads(r[0]) for r in rows]


async def _row(l3: L3Store, sid: str, index: int) -> tuple[Any, ...] | None:
    row = await l3.fetchone(
        "SELECT record_sha256, prev_record_sha256 FROM turn_records WHERE agent_session_id = ? AND turn_index = ?",
        (sid, index),
    )
    return tuple(row) if row is not None else None


# --------------------------------------------------------------------------- Req 7.1, 7.2, 7.3, 7.5, 7.8
async def test_record_is_opened_filled_and_stored_per_turn(stores: Any) -> None:
    l3, sources = stores
    be = ScriptedBackend()
    gw = _gateway(be, stores)
    rec = await gw.start_session(_project())
    sid = rec.agent_session_id
    await gw.submit_prompt(sid, "findableprompt", input_kind="voice", device_class="MOBILE_PORTRAIT_TOUCH")
    await _idle(gw, sid)

    lines = await _lines(l3, sid, 1)
    header, footer = lines[0], lines[-1]
    assert header["type"] == "header" and header["turn_index"] == 1
    assert header["agent_session_id"] == sid
    assert header["prompt"] == "findableprompt"
    assert header["input"] == "voice"
    assert header["device_class"] == "MOBILE_PORTRAIT_TOUCH"
    assert header["started_at"] and header["prev_record_sha256"] == ZERO_HASH
    kinds = [(x["kind"]) for x in lines if x["type"] == "event"]
    assert "MESSAGE_CHUNK" in kinds and kinds[-1] == "TURN_END"
    seqs = [x["seq"] for x in lines if x["type"] == "event"]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
    assert any(x["type"] == "raw" and x["message"]["params"] == {"tag": "live"} for x in lines)
    assert footer["type"] == "footer" and footer["stop_reason"] == "END_TURN" and footer["ended_at"]
    assert footer["usage"] == {"credits": 0.5, "input_tokens": 10, "output_tokens": 4}

    stored = await _row(l3, sid, 1)
    assert stored is not None and stored[1] == ZERO_HASH
    assert await sources.resolve(f"turn/{sid}/1") is not None
    assert await sources.search("answer to findableprompt")
    assert gw._runtimes[sid].turn is None
    await gw.close_session(sid)


async def test_hash_chain_runs_across_turns_and_suspend_resume(stores: Any) -> None:
    l3, _ = stores
    be = ScriptedBackend()
    gw = _gateway(be, stores)
    sid = (await gw.start_session(_project())).agent_session_id
    await gw.submit_prompt(sid, "one")
    await _idle(gw, sid)
    assert await gw.suspend(sid)
    await gw.resume_session(sid)
    await gw.submit_prompt(sid, "two")
    await _idle(gw, sid)
    await gw.submit_prompt(sid, "three")
    await _idle(gw, sid)

    rows = [await _row(l3, sid, i) for i in (1, 2, 3)]
    assert all(r is not None for r in rows)
    assert rows[0][1] == ZERO_HASH  # type: ignore[index]
    assert rows[1][1] == rows[0][0] and rows[2][1] == rows[1][0]  # type: ignore[index]
    texts = []
    for i in (1, 2, 3):
        texts.append("".join(json.dumps(x, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n" for x in await _lines(l3, sid, i)))
    assert verify_hash_chain(texts)
    await gw.close_session(sid)


async def test_queued_prompts_each_get_their_own_record(stores: Any) -> None:
    l3, _ = stores
    be = ScriptedBackend()
    be.behaviours = [cancellable_turn]
    gw = _gateway(be, stores)
    sid = (await gw.start_session(_project())).agent_session_id
    await gw.submit_prompt(sid, "first", device_class="DESKTOP_LANDSCAPE")
    await asyncio.wait_for(be.entered.wait(), 5)
    await gw.submit_prompt(sid, "second", input_kind="voice", device_class="MOBILE_PORTRAIT_TOUCH")
    be.release.set()
    await _idle(gw, sid)
    h1, h2 = (await _lines(l3, sid, 1))[0], (await _lines(l3, sid, 2))[0]
    assert (h1["prompt"], h1["device_class"], h1["input"]) == ("first", "DESKTOP_LANDSCAPE", "text")
    assert (h2["prompt"], h2["device_class"], h2["input"]) == ("second", "MOBILE_PORTRAIT_TOUCH", "voice")
    assert (await _row(l3, sid, 2))[1] == (await _row(l3, sid, 1))[0]  # type: ignore[index]
    await gw.close_session(sid)


async def test_lines_reach_l3_while_the_turn_runs(stores: Any) -> None:
    l3, _ = stores
    be = ScriptedBackend()
    be.behaviours = [blocking_turn]
    gw = _gateway(be, stores)
    sid = (await gw.start_session(_project())).agent_session_id
    await gw.submit_prompt(sid, "long")
    await asyncio.wait_for(be.entered.wait(), 5)
    mid = await _lines(l3, sid, 1)
    assert mid[0]["type"] == "header"
    assert await _row(l3, sid, 1) is None  # not closed yet
    flags = await l3.fetchall("SELECT final FROM turn_record_lines WHERE agent_session_id = ?", (sid,))
    assert flags and all(f[0] == 0 for f in flags)
    await gw.cancel(sid)
    await _idle(gw, sid)
    flags = await l3.fetchall("SELECT final FROM turn_record_lines WHERE agent_session_id = ?", (sid,))
    assert all(f[0] == 1 for f in flags)
    await gw.close_session(sid)


async def test_without_l3_nothing_is_recorded_and_old_behaviour_holds() -> None:
    be = ScriptedBackend()
    gw = AgentGateway(be, memory_floor=0)
    sid = (await gw.start_session(_project())).agent_session_id
    await gw.submit_prompt(sid, "x")
    await _idle(gw, sid)
    assert gw._runtimes[sid].turn is None
    assert be.started_kwargs == [{}]  # no sink dir: the backend is not asked to take a session id
    await gw.close_session(sid)


# --------------------------------------------------------------------------- end of turn without TURN_END
async def test_cancelled_turn_closes_with_cancelled(stores: Any) -> None:
    l3, _ = stores
    be = ScriptedBackend()
    be.behaviours = [cancellable_turn]
    gw = _gateway(be, stores)
    sid = (await gw.start_session(_project())).agent_session_id
    await gw.submit_prompt(sid, "stop me")
    await asyncio.wait_for(be.entered.wait(), 5)
    await gw.cancel(sid)
    await _idle(gw, sid)
    footer = (await _lines(l3, sid, 1))[-1]
    assert footer["type"] == "footer" and footer["stop_reason"] == "CANCELLED"
    assert await _row(l3, sid, 1) is not None
    await gw.close_session(sid)


async def test_close_session_during_a_turn_closes_the_record(stores: Any) -> None:
    l3, _ = stores
    be = ScriptedBackend()
    be.behaviours = [blocking_turn]
    gw = _gateway(be, stores)
    sid = (await gw.start_session(_project())).agent_session_id
    await gw.submit_prompt(sid, "close me")
    await asyncio.wait_for(be.entered.wait(), 5)
    await gw.close_session(sid)
    footer = (await _lines(l3, sid, 1))[-1]
    assert footer["type"] == "footer" and footer["stop_reason"] == "CANCELLED"
    assert await _row(l3, sid, 1) is not None
    assert gw._runtimes[sid].turn is None


async def test_child_death_closes_the_record_as_backend_crashed(stores: Any) -> None:
    l3, sources = stores
    be = ScriptedBackend()
    be.behaviours = [blocking_turn]
    gw = _gateway(be, stores)
    sid = (await gw.start_session(_project())).agent_session_id
    await gw.submit_prompt(sid, "die")
    await asyncio.wait_for(be.entered.wait(), 5)
    await gw.child_exit(sid, returncode=137)
    assert gw.get(sid).status is SessionStatus.INTERRUPTED
    footer = (await _lines(l3, sid, 1))[-1]
    assert footer["type"] == "footer" and footer["stop_reason"] == "BACKEND_CRASHED"
    assert await _row(l3, sid, 1) is not None
    assert await sources.resolve(f"turn/{sid}/1") is not None
    assert gw._runtimes[sid].turn is None
    flags = await l3.fetchall("SELECT final FROM turn_record_lines WHERE agent_session_id = ?", (sid,))
    assert all(f[0] == 1 for f in flags)  # no open record left behind


async def test_backend_error_closes_the_record_and_fails_the_session(stores: Any) -> None:
    l3, _ = stores
    be = ScriptedBackend()
    be.behaviours = [failing_turn]
    gw = _gateway(be, stores)
    sid = (await gw.start_session(_project())).agent_session_id
    await gw.submit_prompt(sid, "err")
    await _until(lambda: gw.get(sid).status is SessionStatus.FAILED and not gw._runtimes[sid].running)
    lines = await _lines(l3, sid, 1)
    assert lines[-1]["type"] == "footer" and lines[-1]["stop_reason"] == "BACKEND_ERROR"
    assert any(x["type"] == "event" and x["payload"] == {"text": "partial"} for x in lines)
    assert await _row(l3, sid, 1) is not None
    await gw.close_session(sid)


# --------------------------------------------------------------------------- Req 4.7
async def test_replayed_messages_are_not_appended_to_any_record(stores: Any) -> None:
    l3, _ = stores
    be = ScriptedBackend()
    gw = _gateway(be, stores)
    sid = (await gw.start_session(_project())).agent_session_id
    await gw.submit_prompt(sid, "before")
    await _idle(gw, sid)
    assert await gw.suspend(sid)

    async def replay(sink: Any) -> None:
        marked = {"sessionUpdate": "agent_message_chunk", "_meta": {"kiro": {"replay": True}}, "content": {"text": "REPLAYED"}}
        sink.raw_message({"method": "session/update", "params": {"update": marked}})
        await emit(sink, AgentEventKind.RAW, {"message": {"method": "session/update", "params": {"update": marked}}})

    be.on_load = replay

    async def turn_with_stray_replay(be_: ScriptedBackend, sink: Any, text: str) -> None:
        marked = {"sessionUpdate": "plan", "_meta": {"kiro": {"replay": True}}}
        await emit(sink, AgentEventKind.RAW, {"message": {"method": "session/update", "params": {"update": marked}}})
        await normal_turn(be_, sink, text)

    be.behaviours = [turn_with_stray_replay]
    await gw.resume_session(sid)
    await gw.submit_prompt(sid, "after")
    await _idle(gw, sid)
    for index in (1, 2):
        text = json.dumps(await _lines(l3, sid, index))
        assert "REPLAYED" not in text and '"replay": true' not in text
    live = await _lines(l3, sid, 2)
    assert any(x["type"] == "raw" for x in live)  # live raw messages are still kept
    await gw.close_session(sid)


# --------------------------------------------------------------------------- Req 7.2 decisions
async def test_permission_decisions_are_recorded_before_the_answer(stores: Any) -> None:
    l3, _ = stores
    be = ScriptedBackend()

    async def ask(be_: ScriptedBackend, sink: Any, text: str) -> None:
        await emit(sink, AgentEventKind.PERMISSION_REQUEST, {"request_id": 7, "tool_call": {}, "options": [], "_meta": None})
        be_.entered.set()
        await be_.release.wait()
        await emit(sink, AgentEventKind.TURN_END, {"stop_reason": "END_TURN"})

    be.behaviours = [ask]
    gw = _gateway(be, stores)
    sid = (await gw.start_session(_project())).agent_session_id
    await gw.submit_prompt(sid, "write")
    await asyncio.wait_for(be.entered.wait(), 5)
    await gw.answer_permission(sid, 7, Selected(option_kind="allow_once"), proposal_id="prop-1", surface="DESK")
    await _idle(gw, sid)
    decisions = [x for x in await _lines(l3, sid, 1) if x["type"] == "decision"]
    assert len(decisions) == 1
    assert decisions[0]["proposal_id"] == "prop-1" and decisions[0]["surface"] == "DESK"
    assert decisions[0]["option_kind"] == "allow_once" and decisions[0]["request_id"] == "7"
    await gw.close_session(sid)


async def test_cancel_records_cancelled_decisions_for_pending_requests(stores: Any) -> None:
    l3, _ = stores
    be = ScriptedBackend()

    async def ask(be_: ScriptedBackend, sink: Any, text: str) -> None:
        await emit(sink, AgentEventKind.PERMISSION_REQUEST, {"request_id": 3, "tool_call": {}, "options": [], "_meta": None})
        be_.entered.set()
        await be_.release.wait()
        await emit(sink, AgentEventKind.TURN_END, {"stop_reason": "CANCELLED"})

    be.behaviours = [ask]
    gw = _gateway(be, stores)
    sid = (await gw.start_session(_project())).agent_session_id
    await gw.submit_prompt(sid, "write")
    await asyncio.wait_for(be.entered.wait(), 5)
    await gw.cancel(sid)
    await _idle(gw, sid)
    decisions = [x for x in await _lines(l3, sid, 1) if x["type"] == "decision"]
    assert [(d["request_id"], d["option_kind"], d["proposal_id"]) for d in decisions] == [("3", "cancelled", None)]
    await gw.close_session(sid)


# --------------------------------------------------------------------------- Req 13.5 and sink lifecycle
async def _send(path: Path, **over: Any) -> None:
    report = {"source_title": "notes.md", "source_id": SOURCE_ID, "byte_start": 4, "byte_end": 20}
    report.update(over)
    _, writer = await asyncio.open_unix_connection(str(path))
    writer.write(json.dumps(report).encode() + b"\n")
    await writer.drain()
    writer.close()


async def test_span_report_is_recorded_in_the_open_turn(stores: Any, sink_dir: Path) -> None:
    l3, _ = stores
    be = ScriptedBackend()
    be.behaviours = [cancellable_turn]
    gw = _gateway(be, stores, sink_dir)
    sid = (await gw.start_session(_project())).agent_session_id
    path = gw.span_sink_path(sid)
    await gw.submit_prompt(sid, "cite")
    await asyncio.wait_for(be.entered.wait(), 5)
    await _send(path)
    await _until(lambda: gw._runtimes[sid].turn is not None and any('"span"' in ln for ln in gw._runtimes[sid].turn.record.lines))
    await gw.cancel(sid)
    await _idle(gw, sid)
    spans = [x for x in await _lines(l3, sid, 1) if x["type"] == "span"]
    assert spans == [{"type": "span", "source_title": "notes.md", "source_id": SOURCE_ID, "byte_start": 4, "byte_end": 20}]
    await gw.close_session(sid)


async def test_span_report_outside_a_turn_is_dropped_with_a_log_line(
    stores: Any, sink_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    l3, _ = stores
    be = ScriptedBackend()
    gw = _gateway(be, stores, sink_dir)
    sid = (await gw.start_session(_project())).agent_session_id
    path = gw.span_sink_path(sid)
    with caplog.at_level(logging.INFO, logger="capme.agent.turns"):
        await _send(path)
        await _until(lambda: any("no open turn" in r.getMessage() for r in caplog.records))
    assert await l3.fetchall("SELECT 1 FROM turn_record_lines WHERE agent_session_id = ?", (sid,)) == []
    await gw.submit_prompt(sid, "later")
    await _idle(gw, sid)
    assert not [x for x in await _lines(l3, sid, 1) if x["type"] == "span"]
    await gw.close_session(sid)


async def test_sink_socket_follows_the_session(stores: Any, sink_dir: Path) -> None:
    be = ScriptedBackend()
    gw = _gateway(be, stores, sink_dir)
    rec = await gw.start_session(_project())
    sid = rec.agent_session_id
    path = gw.span_sink_path(sid)
    assert path.exists() and path.stat().st_mode & 0o777 == 0o600
    assert be.started_kwargs == [{"agent_session_id": uuid.UUID(sid)}]
    assert await gw.suspend(sid)
    assert not path.exists()
    await gw.resume_session(sid)
    assert path.exists()
    assert be.load_kwargs == [{"agent_session_id": uuid.UUID(sid)}]
    await gw.child_exit(sid)
    assert not path.exists()
    await gw.resume_session(sid)
    assert path.exists()
    await gw.close_session(sid)
    assert not path.exists()
    await gw.delete_session(sid)
    assert not path.exists()
    assert list(sink_dir.iterdir()) == []


async def test_sink_is_removed_when_the_backend_fails_to_start(stores: Any, sink_dir: Path) -> None:
    class Broken(ScriptedBackend):
        async def start_session(self, project: Any, sink: Any, **kw: Any) -> Any:
            raise RuntimeError("no child")

    gw = _gateway(Broken(), stores, sink_dir)
    with pytest.raises(RuntimeError):
        await gw.start_session(_project())
    assert list(sink_dir.iterdir()) == []


async def test_span_tool_entry_names_the_session_socket(stores: Any, sink_dir: Path) -> None:
    gw = _gateway(ScriptedBackend(), stores, sink_dir)
    sid = str(uuid.uuid4())
    entry = gw.span_tool_entry(_project(), uuid.UUID(sid))
    assert entry["name"] == "capme-sources"
    assert str(gw.span_sink_path(sid)) in entry["args"]


async def test_long_sink_dir_and_half_configured_stores_are_refused(stores: Any) -> None:
    with pytest.raises(ValueError):
        AgentGateway(ScriptedBackend(), span_socket_dir=Path("/tmp/" + "x" * 100))
    with pytest.raises(ValueError):
        AgentGateway(ScriptedBackend(), turn_db=stores[0])


# --------------------------------------------------------------------------- restart
async def test_turn_index_continues_after_a_gateway_restart(
    stores: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    l3, _ = stores
    fixed = uuid.uuid4()
    monkeypatch.setattr(gateway_module, "uuid", SimpleNamespace(uuid4=lambda: fixed, UUID=uuid.UUID))
    sid = str(fixed)

    first = _gateway(ScriptedBackend(), stores)
    await first.start_session(_project())
    await first.submit_prompt(sid, "one")
    await _idle(first, sid)
    await first.submit_prompt(sid, "two")
    await _idle(first, sid)
    await first.close_session(sid)
    last = await _row(l3, sid, 2)
    assert last is not None
    # A turn that never closed: non-final lines for turn 3 are left in L3.
    await l3.execute(
        "INSERT INTO turn_record_lines (agent_session_id, turn_index, line_no, line, final) VALUES (?, 3, 1, ?, 0)",
        (sid, '{"type":"header","stale":true}\n'),
    )

    second = _gateway(ScriptedBackend(), stores)  # new gateway process, same L3
    await second.start_session(_project())
    await second.submit_prompt(sid, "three")
    await _idle(second, sid)
    header = (await _lines(l3, sid, 3))[0]
    assert header["turn_index"] == 3 and header["prompt"] == "three"
    assert header["prev_record_sha256"] == last[0]
    assert "stale" not in json.dumps(await _lines(l3, sid, 3))
    assert (await _row(l3, sid, 3))[1] == last[0]  # type: ignore[index]
    await second.close_session(sid)
