"""Unit tests for task 17.1 against the fake ACP agent (no kiro-cli).

* the project's ``kiro_model`` is applied after ``session/load`` as well as ``session/new``;
* the gateway records raw upstream messages and keeps replayed history out of Turn_Records;
* each session gets its own ``mcpServers`` entry pointing at its Span_Tool sink.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import sys
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
import pytest_asyncio

from capme.agent.backends.kiro.backend import KiroAcpBackend
from capme.agent.gateway import AgentGateway
from capme.agent.models import SessionStatus
from capme.agent.projects import Project
from capme.memory.l3 import L3Store
from capme.memory.l4 import L4Store
from capme.sources.store import LocalFileSourceStore

pytestmark = pytest.mark.asyncio

FAKE = Path(__file__).resolve().parents[1] / "fixtures" / "acp" / "fake_agent.py"
MODEL = "claude-haiku-5.5"


def _chunk(text: str) -> dict[str, Any]:
    return {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}}


def _launcher(tmp_path: Path, scenario: dict[str, Any]) -> tuple[str, Path]:
    record = tmp_path / "record.jsonl"
    sc = tmp_path / "sc.json"
    sc.write_text(json.dumps({**scenario, "record_path": str(record)}))
    script = tmp_path / "kiro"
    script.write_text(f"#!/bin/sh\nexec {sys.executable} {FAKE} {sc}\n")
    script.chmod(0o755)
    return str(script), record


def _received(record: Path) -> list[dict[str, Any]]:
    if not record.exists():
        return []
    entries = [json.loads(line) for line in record.read_text().splitlines()]
    return [e["received"] for e in entries if "received" in e]


def _project(tmp_path: Path) -> Project:
    return Project(project_id=uuid4(), name="p", root=str(tmp_path), kiro_model=MODEL, created_at=1, updated_at=1)


@pytest_asyncio.fixture
async def stores(tmp_path: Path) -> AsyncIterator[tuple[L3Store, LocalFileSourceStore]]:
    l3 = await L3Store.open(tmp_path / "l3.db")
    l4 = await L4Store.open(tmp_path / "l4.db")
    try:
        yield l3, LocalFileSourceStore("p", tmp_path / "snap", tmp_path / "l4.db", l4=l4, l3=l3)
    finally:
        await l3.close()
        await l4.close()


@pytest.fixture
def sink_dir() -> Any:
    path = Path(tempfile.mkdtemp(prefix="ck", dir="/tmp"))
    yield path
    shutil.rmtree(path, ignore_errors=True)


def _gateway(tmp_path: Path, scenario: dict[str, Any], stores: Any, sink_dir: Path) -> tuple[AgentGateway, Path]:
    kiro_bin, record = _launcher(tmp_path, scenario)
    holder: list[AgentGateway] = []
    backend = KiroAcpBackend(
        kiro_bin=kiro_bin, scope_available=False, secrets=lambda: (),
        session_span_tool_server=lambda project, sid: holder[0].span_tool_entry(project, sid),
    )
    l3, sources = stores
    gw = AgentGateway(
        backend, memory_floor=0, turn_db=l3, turn_sources=lambda project: sources,
        span_socket_dir=sink_dir, data_dir=tmp_path / "data",
    )
    holder.append(gw)
    return gw, record


async def _idle(gw: AgentGateway, sid: str) -> None:
    async def poll() -> None:
        await asyncio.sleep(0.05)
        while gw.get(sid).status is not SessionStatus.IDLE or gw._runtimes[sid].running:
            await asyncio.sleep(0.02)

    await asyncio.wait_for(poll(), 20)


async def _record_text(l3: L3Store, sid: str, index: int) -> list[dict[str, Any]]:
    rows = await l3.fetchall(
        "SELECT line FROM turn_record_lines WHERE agent_session_id = ? AND turn_index = ? ORDER BY line_no",
        (sid, index),
    )
    return [json.loads(r[0]) for r in rows]


# --------------------------------------------------------------------------- model on session/load
@pytest.mark.parametrize("with_options", [True, False])
async def test_model_is_set_on_session_load_too(tmp_path: Path, with_options: bool) -> None:
    result: dict[str, Any] = {}
    if with_options:
        result = {"configOptions": [{"id": "model", "type": "select", "currentValue": "auto",
                                     "options": [{"value": "auto"}, {"value": MODEL}]}]}
    kiro_bin, record = _launcher(tmp_path, {"session_load": {"result": result}})
    be = KiroAcpBackend(kiro_bin=kiro_bin, scope_available=False, secrets=lambda: ())
    session = await be.load_session(_project(tmp_path), "sid-42", _Sink())  # type: ignore[arg-type]
    await be.close_session(session)
    sets = [m for m in _received(record) if m.get("method") == "session/set_config_option"
            and m["params"]["configId"] == "model"]
    assert [m["params"]["value"] for m in sets] == [MODEL]
    assert sets[0]["params"]["sessionId"] == "sid-42"


async def test_model_is_set_on_session_new(tmp_path: Path) -> None:
    kiro_bin, record = _launcher(tmp_path, {})
    be = KiroAcpBackend(kiro_bin=kiro_bin, scope_available=False, secrets=lambda: ())
    session = await be.start_session(_project(tmp_path), _Sink())  # type: ignore[arg-type]
    await be.close_session(session)
    sets = [m for m in _received(record) if m.get("method") == "session/set_config_option"
            and m["params"]["configId"] == "model"]
    assert [m["params"]["value"] for m in sets] == [MODEL]


class _Sink:
    def __init__(self) -> None:
        self.events: list[tuple[Any, ...]] = []

    async def emit(self, turn_index: int, kind: Any, payload: dict[str, Any], received_at: int) -> Any:
        self.events.append((turn_index, kind, payload))


# --------------------------------------------------------------------------- gateway end to end
async def test_gateway_records_raw_messages_and_excludes_replay(
    tmp_path: Path, stores: Any, sink_dir: Path
) -> None:
    l3, _ = stores
    scenario = {
        "session_load": {
            "replay": [_chunk("REPLAYEDHISTORY")],
            "after": [{"sessionUpdate": "plan", "entries": []}],
            "result": {},
        },
        # each child starts at prompt 0, so the resumed turn plays the same script
        "prompts": [{"steps": [{"update": _chunk("live words")}]}],
    }
    gw, record = _gateway(tmp_path, scenario, stores, sink_dir)
    project = _project(tmp_path)
    sid = (await gw.start_session(project)).agent_session_id
    try:
        await gw.submit_prompt(sid, "first", device_class="DESKTOP_LANDSCAPE")
        await _idle(gw, sid)
        assert await gw.suspend(sid)
        await gw.resume_session(sid)
        await gw.submit_prompt(sid, "second", device_class="MOBILE_PORTRAIT_TOUCH")
        await _idle(gw, sid)
    finally:
        await gw.close_session(sid)

    one, two = await _record_text(l3, sid, 1), await _record_text(l3, sid, 2)
    assert [x["type"] for x in one][0] == "header" and one[-1]["stop_reason"] == "END_TURN"
    assert two[0]["prev_record_sha256"] == (await l3.fetchone(
        "SELECT record_sha256 FROM turn_records WHERE agent_session_id = ? AND turn_index = 1", (sid,)))[0]  # type: ignore[index]
    for lines in (one, two):
        assert "REPLAYEDHISTORY" not in json.dumps(lines)
        raws = [x for x in lines if x["type"] == "raw"]
        assert raws, "raw upstream messages are recorded"
        assert any(x["message"].get("method") == "session/update" for x in raws)
        assert any("result" in x["message"] and "stopReason" in x["message"]["result"] for x in raws)
    for lines in (one, two):
        chunks = [x["payload"]["text"] for x in lines if x["type"] == "event" and x["kind"] == "MESSAGE_CHUNK"]
        assert chunks == ["live words"]

    # one mcpServers entry per session/new and session/load, each pointing at this session's sink
    calls = [m for m in _received(record) if m.get("method") in ("session/new", "session/load")]
    assert [m["method"] for m in calls] == ["session/new", "session/load"]
    sock = str(gw.span_sink_path(sid))
    for m in calls:
        servers = m["params"]["mcpServers"]
        assert len(servers) == 1 and servers[0]["name"] == "capme-sources" and sock in servers[0]["args"]
    assert not Path(sock).exists()
