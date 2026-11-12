"""Unit tests for task 11.2: Kiro_ACP_Backend against the fake ACP agent."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

pytestmark = pytest.mark.asyncio

from capme.agent.backends.kiro import mapping
from capme.agent.backends.kiro.acp import AcpConnection
from capme.agent.backends.kiro.backend import BackendFailed, KiroAcpBackend
from capme.agent.backends.kiro.process import StderrRing, kiro_argv, scope_prefix, scrubbed_env
from capme.agent.models import AgentEventKind, Cancelled, Selected
from capme.agent.projects import Project
from capme.agent.tool_table import validate_trusted_tools

FAKE = Path(__file__).resolve().parents[1] / "fixtures" / "acp" / "fake_agent.py"


class Sink:
    def __init__(self) -> None:
        self.events: list[tuple[int, AgentEventKind, dict[str, Any]]] = []

    async def emit(self, turn_index: int, kind: AgentEventKind, payload: dict[str, Any], received_at: int) -> Any:
        self.events.append((turn_index, kind, payload))

    def kinds(self) -> list[AgentEventKind]:
        return [k for _, k, _ in self.events]


def _project(tmp_path: Path, **kw: Any) -> Project:
    base: dict[str, Any] = dict(project_id=uuid4(), name="p", root=str(tmp_path), created_at=1, updated_at=1)
    base.update(kw)
    return Project(**base)


def _backend(tmp_path: Path, scenario: dict[str, Any], **kw: Any) -> KiroAcpBackend:
    sc = tmp_path / "sc.json"
    sc.write_text(json.dumps(scenario))
    script = tmp_path / "kiro"
    script.write_text(f"#!/bin/sh\nexec {sys.executable} {FAKE} {sc}\n")
    script.chmod(0o755)
    return KiroAcpBackend(kiro_bin=str(script), scope_available=False, secrets=lambda: (), **kw)


def test_argv_is_constant() -> None:
    assert kiro_argv(None, "k") == ["k", "acp", "--agent-engine", "v3"]


def test_scrubbed_env_drops_secret_values_and_unlisted_names() -> None:
    env = {"HOME": "/h", "PATH": "/p", "XDG_X": "s3cretvalue", "KIRO_A": "1", "FOO": "2"}
    assert scrubbed_env(env, {"s3cretvalue"}) == {"HOME": "/h", "PATH": "/p", "KIRO_A": "1"}


def test_scope_prefix() -> None:
    assert scope_prefix("2G", "u", False) == []
    assert "MemoryMax=2G" in scope_prefix("2G", "u", True)


def test_stderr_ring_redacts_and_limits() -> None:
    ring = StderrRing()
    for i in range(300):
        ring.add(f"line {i} Bearer abc123")
    assert len(ring.tail()) == 20 and "abc123" not in " ".join(ring.tail())


def test_validate_trusted_tools() -> None:
    assert validate_trusted_tools(["@capme-sources/read_span"]) == ("@capme-sources/read_span",)
    with pytest.raises(ValueError):
        validate_trusted_tools(["@capme-sources/write"])


def test_mapping() -> None:
    kind, payload = mapping.map_update(
        {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "hi"}}
    )
    assert kind is AgentEventKind.MESSAGE_CHUNK and payload == {"text": "hi"}
    kind, _ = mapping.map_update(
        {"sessionUpdate": "session_info_update", "_meta": {"kiro": {"kind": "focus_update", "status": "idle"}}}
    )
    assert kind is AgentEventKind.STATUS
    assert mapping.map_update({"sessionUpdate": "weird"})[0] is AgentEventKind.RAW


class _Reader:
    def __init__(self, lines: list[bytes]) -> None:
        self.lines = lines

    async def readline(self) -> bytes:
        return self.lines.pop(0) if self.lines else b""


class _Writer:
    def __init__(self) -> None:
        self.out: list[bytes] = []

    def write(self, data: bytes) -> None:
        self.out.append(data)

    async def drain(self) -> None:
        return None


async def test_twenty_invalid_lines_close_connection() -> None:
    closed: list[bool] = []
    conn = AcpConnection(_Reader([b"junk\n"] * 20), _Writer(), on_closed=closed.append)
    conn.start()
    await conn._task  # type: ignore[misc]
    assert closed == [True]


async def test_start_prompt_permission_and_unknown_request(tmp_path: Path) -> None:
    import asyncio

    sys.path.insert(0, str(FAKE.parent))
    import fake_agent

    perm = fake_agent.write_permission_request()
    scenario = {
        "prompts": [
            {
                "steps": [
                    {"update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "x"}}},
                    {"raw": {"jsonrpc": "2.0", "id": 77, "method": "fs/read_text_file", "params": {}}},
                    {"permission": perm, "request_id": 5, "expect": {"outcome": "selected", "optionId": "accept"}},
                ]
            }
        ]
    }
    be = _backend(tmp_path, scenario)
    sink = Sink()
    session = await be.start_session(_project(tmp_path, kiro_model="claude-haiku-5.5", kiro_mode="spec"), sink)  # type: ignore[arg-type]
    assert session.available_modes == ["vibe", "spec"]

    async def answer() -> None:
        while AgentEventKind.PERMISSION_REQUEST not in sink.kinds():
            await asyncio.sleep(0.01)
        await be.answer_permission(session, 5, Selected(option_kind="allow_once"))

    task = asyncio.create_task(answer())
    await asyncio.wait_for(be.prompt(session, "go"), 20)
    await task
    kinds = sink.kinds()
    assert AgentEventKind.MESSAGE_CHUNK in kinds and kinds[-1] is AgentEventKind.TURN_END
    assert sink.events[-1][2] == {"stop_reason": "END_TURN"}
    assert AgentEventKind.RAW in kinds  # the unknown request
    with pytest.raises(ValueError):
        await be.set_mode(session, "nope")
    await be.close_session(session)


async def test_missing_binary_fails_with_notice(tmp_path: Path) -> None:
    be = KiroAcpBackend(kiro_bin="definitely-not-kiro-cli", scope_available=False)
    sink = Sink()
    with pytest.raises(BackendFailed) as info:
        await be.start_session(_project(tmp_path), sink)  # type: ignore[arg-type]
    assert info.value.code == "AGENT_UNAVAILABLE"
    assert sink.events[-1][2]["code"] == "AGENT_UNAVAILABLE"


async def test_wrong_protocol_version_fails(tmp_path: Path) -> None:
    be = _backend(tmp_path, {"initialize": {"protocolVersion": 2}})
    with pytest.raises(BackendFailed) as info:
        await be.start_session(_project(tmp_path), Sink())  # type: ignore[arg-type]
    assert info.value.code == "AGENT_PROTOCOL_UNSUPPORTED"


async def test_load_suppresses_replay_and_cancel(tmp_path: Path) -> None:
    scenario = {
        "session_load": {
            "replay": [{"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "old"}}]
        },
        "prompts": [{"steps": [{"wait_cancel": True}]}],
    }
    be = _backend(tmp_path, scenario)
    sink = Sink()
    session = await be.load_session(_project(tmp_path), "sid-1", sink)  # type: ignore[arg-type]
    assert session.backend_session_id == "sid-1"
    import asyncio

    await asyncio.sleep(0.2)
    assert AgentEventKind.MESSAGE_CHUNK not in sink.kinds()
    assert all(t == 0 for t, k, _ in sink.events if k is AgentEventKind.RAW)
    run = asyncio.create_task(be.prompt(session, "x"))
    await asyncio.sleep(0.2)
    await be.cancel(session)
    await asyncio.wait_for(run, 10)
    assert sink.events[-1][2] == {"stop_reason": "CANCELLED"}
    await be.close_session(session)


async def test_stall_notice_then_recovery(tmp_path: Path) -> None:
    import asyncio

    scenario = {"prompts": [{"steps": [{"sleep_ms": 1500}, {"update": {"sessionUpdate": "plan", "entries": []}}]}]}
    be = _backend(tmp_path, scenario, stall_timeout_s=0.5)
    sink = Sink()
    session = await be.start_session(_project(tmp_path), sink)  # type: ignore[arg-type]
    await asyncio.wait_for(be.prompt(session, "x"), 20)
    codes = [p.get("code") for _, k, p in sink.events if k is AgentEventKind.BACKEND_ERROR]
    assert "AGENT_STALLED" in codes
    statuses = [p["status"] for _, k, p in sink.events if k is AgentEventKind.STATUS]
    assert "STALLED" in statuses and statuses[statuses.index("STALLED") + 1:].count("RUNNING") >= 1
    await be.close_session(session)


