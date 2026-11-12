"""Unit tests for task 11.2, criteria cited only by the implementation task:
Req 3.1, 3.6-3.14 and Req 4.3, 4.6, 4.7 on the Kiro_ACP_Backend."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError

pytestmark = pytest.mark.asyncio

from capme.agent.backends.kiro import backend as backend_module
from capme.agent.backends.kiro import mapping
from capme.agent.backends.kiro.backend import BackendFailed, KiroAcpBackend
from capme.agent.backends.kiro.process import ProcessRow
from capme.agent.models import AgentEventKind, Cancelled, Selected, StopReason
from capme.agent.projects import Project
from capme.config import AgentSection

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "acp"
FAKE = FIXTURES / "fake_agent.py"
sys.path.insert(0, str(FIXTURES))
import fake_agent  # noqa: E402

CUSTOM_AGENT = r'''
import json, sys, time
cfg = json.load(open(sys.argv[1]))
for line in cfg.get("stderr", []):
    sys.stderr.write(line + "\n")
sys.stderr.flush()
if cfg.get("pre_sleep"):
    time.sleep(cfg["pre_sleep"])
init = cfg.get("init", "ok")
if init == "exit":
    sys.exit(3)
if init == "hang":
    time.sleep(60)


def send(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


for line in sys.stdin:
    msg = json.loads(line)
    method = msg.get("method")
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": msg["id"], "result": {"protocolVersion": 1}})
    elif method == "session/new":
        send({"jsonrpc": "2.0", "id": msg["id"], "result": {"sessionId": "s1", "modes": {"currentModeId": "vibe", "availableModes": [{"id": "vibe"}]}}})
    elif method == "session/prompt":
        for token in cfg.get("prompt_lines", []):
            if token == "bad":
                sys.stdout.write("this is not json\n")
                sys.stdout.flush()
            elif token == "good":
                send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": "s1", "update": {"sessionUpdate": "plan", "entries": []}}})
        if cfg.get("exit_in_prompt"):
            time.sleep(cfg.get("exit_delay", 0.3))
            sys.exit(2)
        if cfg.get("hang_in_prompt"):
            time.sleep(60)
        send({"jsonrpc": "2.0", "id": msg["id"], "result": {"stopReason": "end_turn"}})
    elif "id" in msg and method:
        send({"jsonrpc": "2.0", "id": msg["id"], "result": {}})
'''


class Sink:
    def __init__(self) -> None:
        self.events: list[tuple[int, AgentEventKind, dict[str, Any]]] = []

    async def emit(self, turn_index: int, kind: AgentEventKind, payload: dict[str, Any], received_at: int) -> Any:
        self.events.append((turn_index, kind, payload))

    def kinds(self) -> list[AgentEventKind]:
        return [k for _, k, _ in self.events]

    def of(self, kind: AgentEventKind) -> list[dict[str, Any]]:
        return [p for _, k, p in self.events if k is kind]


class Rows:
    def __init__(self) -> None:
        self.rows: list[ProcessRow] = []

    async def __call__(self, row: ProcessRow) -> None:
        self.rows.append(row)


def _project(tmp_path: Path, **kw: Any) -> Project:
    base: dict[str, Any] = dict(project_id=uuid4(), name="p", root=str(tmp_path), created_at=1, updated_at=1)
    base.update(kw)
    return Project(**base)


def _launcher(tmp_path: Path, args: str) -> str:
    script = tmp_path / "kiro"
    script.write_text(f"#!/bin/sh\nexec {sys.executable} {args}\n")
    script.chmod(0o755)
    return str(script)


def _fake(tmp_path: Path, scenario: dict[str, Any], **kw: Any) -> tuple[KiroAcpBackend, Path]:
    record = tmp_path / "record.jsonl"
    scenario = {**scenario, "record_path": str(record)}
    sc = tmp_path / "sc.json"
    sc.write_text(json.dumps(scenario))
    be = KiroAcpBackend(kiro_bin=_launcher(tmp_path, f"{FAKE} {sc}"), scope_available=False, secrets=lambda: (), **kw)
    return be, record


def _custom(tmp_path: Path, cfg: dict[str, Any], **kw: Any) -> KiroAcpBackend:
    agent = tmp_path / "agent_custom.py"
    agent.write_text(CUSTOM_AGENT)
    cfgfile = tmp_path / "cfg.json"
    cfgfile.write_text(json.dumps(cfg))
    return KiroAcpBackend(kiro_bin=_launcher(tmp_path, f"{agent} {cfgfile}"), scope_available=False, secrets=lambda: (), **kw)


def _received(record: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if record.exists():
        for line in record.read_text().splitlines():
            entry = json.loads(line)
            if "received" in entry:
                out.append(entry["received"])
    return out


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:
        return Path(f"/proc/{pid}/stat").read_text().split()[2] != "Z"
    except OSError:
        return False


async def _wait_for(predicate: Any, seconds: float = 10.0) -> None:
    end = asyncio.get_running_loop().time() + seconds
    while not predicate():
        assert asyncio.get_running_loop().time() < end, "condition not reached"
        await asyncio.sleep(0.02)


# ---------------------------------------------------------------- Req 3.1, 3.6
async def test_child_runs_in_project_root_in_own_process_group(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    rows = Rows()
    be, _ = _fake(tmp_path, {}, recorder=rows)
    session = await be.start_session(_project(root), Sink())  # type: ignore[arg-type]
    row = rows.rows[0]
    assert os.readlink(f"/proc/{row.pid}/cwd") == str(root.resolve())
    assert row.pgid == row.pid and row.pgid != os.getpgid(0)
    await be.close_session(session)


async def test_initialize_sends_protocol_one_and_no_client_capabilities(tmp_path: Path) -> None:
    be, record = _fake(tmp_path, {})
    session = await be.start_session(_project(tmp_path), Sink())  # type: ignore[arg-type]
    await be.close_session(session)
    init = next(m for m in _received(record) if m.get("method") == "initialize")
    assert init["params"]["protocolVersion"] == 1
    caps = init["params"]["clientCapabilities"]
    assert caps["fs"]["readTextFile"] is False and caps["fs"]["writeTextFile"] is False
    assert caps["terminal"] is False


# ---------------------------------------------------------------- Req 3.7, 3.8
async def test_initialize_timeout_is_agent_unavailable_and_child_stopped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(backend_module, "INITIALIZE_TIMEOUT_S", 0.4)
    rows = Rows()
    be = _custom(tmp_path, {"init": "hang"}, recorder=rows)
    sink = Sink()
    with pytest.raises(BackendFailed) as info:
        await be.start_session(_project(tmp_path), sink)  # type: ignore[arg-type]
    assert info.value.code == "AGENT_UNAVAILABLE"
    assert {"status": "FAILED"} in sink.of(AgentEventKind.STATUS)
    assert sink.of(AgentEventKind.BACKEND_ERROR)[-1]["code"] == "AGENT_UNAVAILABLE"
    await _wait_for(lambda: not _alive(rows.rows[0].pid))


async def test_child_exit_before_initialize_names_install_and_login_fix(tmp_path: Path) -> None:
    be = _custom(tmp_path, {"init": "exit"})
    sink = Sink()
    with pytest.raises(BackendFailed) as info:
        await be.start_session(_project(tmp_path), sink)  # type: ignore[arg-type]
    assert info.value.code == "AGENT_UNAVAILABLE"
    text = sink.of(AgentEventKind.BACKEND_ERROR)[-1]["message"]
    assert "install kiro-cli" in text and "kiro-cli login" in text
    assert {"status": "FAILED"} in sink.of(AgentEventKind.STATUS)


async def test_not_logged_in_stderr_names_login_fix(tmp_path: Path) -> None:
    be = _custom(tmp_path, {"init": "exit", "stderr": ["error: no user is logged in"], "pre_sleep": 0.2})
    sink = Sink()
    with pytest.raises(BackendFailed) as info:
        await be.start_session(_project(tmp_path), sink)  # type: ignore[arg-type]
    assert info.value.code == "AGENT_UNAVAILABLE"
    assert "kiro-cli login" in sink.of(AgentEventKind.BACKEND_ERROR)[-1]["message"]


async def test_not_logged_in_rpc_error_names_login_fix(tmp_path: Path) -> None:
    be, _ = _fake(tmp_path, {"errors": {"initialize": {"code": -32000, "message": "Not logged in"}}})
    sink = Sink()
    with pytest.raises(BackendFailed) as info:
        await be.start_session(_project(tmp_path), sink)  # type: ignore[arg-type]
    assert info.value.code == "AGENT_UNAVAILABLE"
    assert "kiro-cli login" in sink.of(AgentEventKind.BACKEND_ERROR)[-1]["message"]


# --------------------------------------------------------------------- Req 3.9
async def test_every_update_kind_maps_to_its_event_kind() -> None:
    cases: list[tuple[dict[str, Any], AgentEventKind]] = [
        ({"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "t"}}, AgentEventKind.THOUGHT_CHUNK),
        ({"sessionUpdate": "plan", "entries": []}, AgentEventKind.PLAN),
        ({"sessionUpdate": "tool_call", "toolCallId": "1"}, AgentEventKind.TOOL_CALL),
        ({"sessionUpdate": "tool_call_update", "toolCallId": "1"}, AgentEventKind.TOOL_CALL_UPDATE),
        ({"sessionUpdate": "session_info_update", "_meta": {"kiro": {"kind": "turn_completion"}}}, AgentEventKind.USAGE),
        ({"sessionUpdate": "session_info_update", "_meta": {"kiro": {"kind": "session_usage"}}}, AgentEventKind.USAGE),
        ({"sessionUpdate": "available_commands_update"}, AgentEventKind.RAW),
    ]
    for update, expected in cases:
        assert mapping.map_update(update)[0] is expected, update


async def test_backend_emits_mapped_kinds_for_a_turn(tmp_path: Path) -> None:
    steps = [
        {"update": {"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "t"}}},
        {"update": {"sessionUpdate": "plan", "entries": []}},
        {"update": {"sessionUpdate": "tool_call", "toolCallId": "1"}},
        {"update": {"sessionUpdate": "tool_call_update", "toolCallId": "1"}},
        {"update": {"sessionUpdate": "session_info_update", "_meta": {"kiro": {"kind": "turn_completion"}}}},
    ]
    be, _ = _fake(tmp_path, {"prompts": [{"steps": steps}]})
    sink = Sink()
    session = await be.start_session(_project(tmp_path), sink)  # type: ignore[arg-type]
    await asyncio.wait_for(be.prompt(session, "go"), 20)
    await asyncio.sleep(0.1)
    kinds = set(sink.kinds())
    assert {
        AgentEventKind.THOUGHT_CHUNK, AgentEventKind.PLAN, AgentEventKind.TOOL_CALL,
        AgentEventKind.TOOL_CALL_UPDATE, AgentEventKind.USAGE,
    } <= kinds
    await be.close_session(session)


# ------------------------------------------------------------ Req 3.10 and 3.11
async def test_permission_payload_and_unknown_request_error_reply(tmp_path: Path) -> None:
    perm = fake_agent.write_permission_request()
    perm["toolCall"].update({"title": "Write a.txt", "content": [{"type": "diff", "path": "a.txt"}]})
    scenario = {
        "prompts": [{"steps": [
            {"raw": {"jsonrpc": "2.0", "id": 77, "method": "fs/read_text_file", "params": {}}},
            {"permission": perm, "request_id": 5, "expect": {"outcome": "selected", "optionId": "accept"}},
        ]}]
    }
    be, record = _fake(tmp_path, scenario)
    sink = Sink()
    session = await be.start_session(_project(tmp_path), sink)  # type: ignore[arg-type]

    async def answer() -> None:
        await _wait_for(lambda: AgentEventKind.PERMISSION_REQUEST in sink.kinds())
        await be.answer_permission(session, 5, Selected(option_kind="allow_once"))

    task = asyncio.create_task(answer())
    await asyncio.wait_for(be.prompt(session, "go"), 20)
    await task
    await be.close_session(session)

    payload = sink.of(AgentEventKind.PERMISSION_REQUEST)[0]
    assert payload["request_id"] == 5
    assert payload["tool_call"] == {
        "toolCallId": "tc-1", "title": "Write a.txt", "kind": "edit",
        "rawInput": {"path": "a.txt", "text": "hi"}, "locations": [{"path": "a.txt"}],
        "content": [{"type": "diff", "path": "a.txt"}],
    }
    assert payload["options"] == [{"optionId": o["optionId"], "kind": o["kind"]} for o in fake_agent.WRITE_PERMISSION_OPTIONS]
    assert payload["_meta"] == perm["_meta"]

    reply = next(m for m in _received(record) if m.get("id") == 77 and "method" not in m)
    assert reply["error"]["code"] == -32601
    raw = sink.of(AgentEventKind.RAW)
    assert any(r["message"].get("id") == 77 for r in raw)


# --------------------------------------------------------------------- Req 3.12
async def test_stderr_is_redacted_in_log_and_shown_only_on_unexpected_exit(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    lines = [f"line {i} Bearer abc123token" for i in range(30)]
    caplog.set_level(logging.INFO)
    be = _custom(tmp_path, {"stderr": lines, "exit_in_prompt": True, "exit_delay": 0.5})
    sink = Sink()
    session = await be.start_session(_project(tmp_path), sink)  # type: ignore[arg-type]
    await asyncio.wait_for(be.prompt(session, "x"), 20)
    crash = [p for p in sink.of(AgentEventKind.BACKEND_ERROR) if p["code"] == "AGENT_CRASHED"][0]
    assert len(crash["stderr_tail"]) == 20
    assert "abc123token" not in " ".join(crash["stderr_tail"])
    assert crash["stderr_tail"][-1].startswith("line 29")
    assert "abc123token" not in caplog.text and "line 29" in caplog.text
    assert sink.of(AgentEventKind.TURN_END)[-1] == {"stop_reason": StopReason.BACKEND_CRASHED.value}
    await be.close_session(session)


async def test_normal_close_shows_no_stderr_to_the_user(tmp_path: Path) -> None:
    be = _custom(tmp_path, {"stderr": ["noise one", "noise two"]})
    sink = Sink()
    session = await be.start_session(_project(tmp_path), sink)  # type: ignore[arg-type]
    await asyncio.wait_for(be.prompt(session, "x"), 20)
    await be.close_session(session)
    assert not any("stderr_tail" in p or "noise" in json.dumps(p) for _, _, p in sink.events)
    assert "AGENT_CRASHED" not in [p.get("code") for p in sink.of(AgentEventKind.BACKEND_ERROR)]


# --------------------------------------------------------------------- Req 3.13
async def test_non_consecutive_bad_lines_do_not_crash(tmp_path: Path) -> None:
    tokens = ["bad"] * 19 + ["good"] + ["bad"] * 19 + ["good"]
    be = _custom(tmp_path, {"prompt_lines": tokens})
    sink = Sink()
    session = await be.start_session(_project(tmp_path), sink)  # type: ignore[arg-type]
    await asyncio.wait_for(be.prompt(session, "x"), 20)
    assert sink.of(AgentEventKind.TURN_END)[-1] == {"stop_reason": "END_TURN"}
    assert "AGENT_CRASHED" not in [p.get("code") for p in sink.of(AgentEventKind.BACKEND_ERROR)]
    await be.close_session(session)


async def test_twenty_consecutive_bad_lines_crash_the_session(tmp_path: Path) -> None:
    be = _custom(tmp_path, {"prompt_lines": ["bad"] * 20, "hang_in_prompt": True})
    sink = Sink()
    session = await be.start_session(_project(tmp_path), sink)  # type: ignore[arg-type]
    await asyncio.wait_for(be.prompt(session, "x"), 20)
    crash = [p for p in sink.of(AgentEventKind.BACKEND_ERROR) if p["code"] == "AGENT_CRASHED"]
    assert crash and "not JSON" in crash[0]["message"]
    assert sink.of(AgentEventKind.TURN_END)[-1] == {"stop_reason": StopReason.BACKEND_CRASHED.value}
    await be.close_session(session)


# --------------------------------------------------------------------- Req 3.14
async def test_stall_does_not_cancel_the_turn(tmp_path: Path) -> None:
    scenario = {"prompts": [{"steps": [{"sleep_ms": 1200}, {"update": {"sessionUpdate": "plan", "entries": []}}]}]}
    be, record = _fake(tmp_path, scenario, stall_timeout_s=0.4)
    sink = Sink()
    session = await be.start_session(_project(tmp_path), sink)  # type: ignore[arg-type]
    await asyncio.wait_for(be.prompt(session, "x"), 20)
    assert "AGENT_STALLED" in [p.get("code") for p in sink.of(AgentEventKind.BACKEND_ERROR)]
    assert sink.of(AgentEventKind.TURN_END)[-1] == {"stop_reason": "END_TURN"}
    assert not [m for m in _received(record) if m.get("method") == "session/cancel"]
    await be.close_session(session)


async def test_stall_timeout_setting_is_validated_to_30_3600_default_300() -> None:
    assert AgentSection().stall_timeout_s == 300
    assert AgentSection(stall_timeout_s=30).stall_timeout_s == 30
    assert AgentSection(stall_timeout_s=3600).stall_timeout_s == 3600
    for bad in (29, 3601):
        with pytest.raises(ValidationError):
            AgentSection(stall_timeout_s=bad)


# --------------------------------------------------------------------- Req 4.3
async def test_kiro_mode_applied_before_first_prompt(tmp_path: Path) -> None:
    be, record = _fake(tmp_path, {})
    session = await be.start_session(_project(tmp_path, kiro_mode="spec"), Sink())  # type: ignore[arg-type]
    await asyncio.wait_for(be.prompt(session, "x"), 20)
    await be.close_session(session)
    methods = [m.get("method") for m in _received(record)]
    mode_calls = [m for m in _received(record) if m.get("method") == "session/set_mode"]
    assert mode_calls and mode_calls[0]["params"]["modeId"] == "spec"
    assert methods.index("session/set_mode") < methods.index("session/prompt")


async def test_unadvertised_requested_mode_is_rejected_with_notice_naming_modes(tmp_path: Path) -> None:
    be, _ = _fake(tmp_path, {})
    sink = Sink()
    session = await be.start_session(_project(tmp_path, kiro_mode="bogus"), sink)  # type: ignore[arg-type]
    notice = sink.of(AgentEventKind.BACKEND_ERROR)[-1]
    assert notice["code"] == "AGENT_MODE_UNAVAILABLE" and "vibe, spec" in notice["message"]
    before = len(sink.events)
    with pytest.raises(ValueError):
        await be.set_mode(session, "nope")
    assert "vibe, spec" in sink.events[before][2]["message"]
    await be.close_session(session)


# --------------------------------------------------------------------- Req 4.6
async def test_cancel_sends_session_cancel_and_turn_ends_cancelled(tmp_path: Path) -> None:
    perm = fake_agent.write_permission_request()
    be, record = _fake(tmp_path, {"prompts": [{"steps": [{"permission": perm, "request_id": 9}]}]})
    sink = Sink()
    session = await be.start_session(_project(tmp_path), sink)  # type: ignore[arg-type]
    run = asyncio.create_task(be.prompt(session, "x"))
    await _wait_for(lambda: AgentEventKind.PERMISSION_REQUEST in sink.kinds())
    await be.cancel(session)
    await asyncio.wait_for(run, 10)
    assert sink.of(AgentEventKind.TURN_END)[-1] == {"stop_reason": "CANCELLED"}
    assert [m for m in _received(record) if m.get("method") == "session/cancel"]
    await be.close_session(session)


async def test_pending_permission_answered_cancelled_sends_cancelled_outcome(tmp_path: Path) -> None:
    perm = fake_agent.write_permission_request()
    step = {"permission": perm, "request_id": 9, "expect": {"outcome": "cancelled"}}
    be, record = _fake(tmp_path, {"prompts": [{"steps": [step]}]})
    sink = Sink()
    session = await be.start_session(_project(tmp_path), sink)  # type: ignore[arg-type]
    run = asyncio.create_task(be.prompt(session, "x"))
    await _wait_for(lambda: AgentEventKind.PERMISSION_REQUEST in sink.kinds())
    await be.answer_permission(session, 9, Cancelled())
    await asyncio.wait_for(run, 10)
    await be.close_session(session)
    answers = [json.loads(line) for line in record.read_text().splitlines() if '"answer"' in line]
    assert answers and answers[0]["answer"]["outcome"] == "cancelled" and answers[0]["matched_expect"] is True


# --------------------------------------------------------------------- Req 4.7
async def test_load_spawns_child_and_sends_session_load_with_backend_session_id(tmp_path: Path) -> None:
    rows = Rows()
    be, record = _fake(tmp_path, {}, recorder=rows)
    session = await be.load_session(_project(tmp_path), "sid-42", Sink())  # type: ignore[arg-type]
    assert rows.rows and _alive(rows.rows[0].pid)
    load = next(m for m in _received(record) if m.get("method") == "session/load")
    assert load["params"]["sessionId"] == "sid-42"
    assert not [m for m in _received(record) if m.get("method") == "session/new"]
    await be.close_session(session)


# --------------------------------------------------------------------- Req 13.1 (mcpServers)
async def test_mcp_servers_entry_sent_on_session_new_and_session_load(tmp_path: Path) -> None:
    from capme.agent.span_tool.sink import span_tool_server_entry

    def entry(p: Project) -> dict[str, Any]:
        return span_tool_server_entry(str(p.project_id), tmp_path / "data", tmp_path / "s.sock")

    be, record = _fake(tmp_path, {}, span_tool_server=entry)
    s1 = await be.start_session(_project(tmp_path), Sink())  # type: ignore[arg-type]
    await be.close_session(s1)
    s2 = await be.load_session(_project(tmp_path), "sid-7", Sink())  # type: ignore[arg-type]
    await be.close_session(s2)
    calls = [m for m in _received(record) if m.get("method") in ("session/new", "session/load")]
    assert [m["method"] for m in calls] == ["session/new", "session/load"]
    for m in calls:
        servers = m["params"]["mcpServers"]
        assert len(servers) == 1 and servers[0]["name"] == "capme-sources"
