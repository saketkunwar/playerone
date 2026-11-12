"""Vanilla tests for task 11.2, Kiro_ACP_Backend (Req 3.1-3.15, 4.3, 4.6, 4.7).

Uses a scriptable fake kiro-cli (fake_kiro.py in this directory). No network, no real kiro-cli.
"""
from __future__ import annotations

import asyncio
import json
import os
import stat
import sys
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from capme.agent.backends.kiro import acp, backend as backend_mod, mapping, process
from capme.agent.backends.kiro.backend import BackendFailed, KiroAcpBackend
from capme.agent.models import AgentEventKind, Cancelled, Selected, SessionStatus
from capme.agent.projects import Project

HERE = Path(__file__).parent
K = AgentEventKind


class Sink:
    def __init__(self) -> None:
        self.events: list[tuple[int, AgentEventKind, dict[str, Any]]] = []

    async def emit(self, turn_index: int, kind: AgentEventKind, payload: dict[str, Any], received_at: int) -> Any:
        self.events.append((turn_index, kind, payload))
        return None

    def of(self, kind: AgentEventKind) -> list[dict[str, Any]]:
        return [p for _, k, p in self.events if k == kind]

    def statuses(self) -> list[str]:
        return [p["status"] for p in self.of(K.STATUS)]

    def codes(self) -> list[str]:
        return [p.get("code") for p in self.of(K.BACKEND_ERROR)]


def project(root: Path, **kw: Any) -> Project:
    return Project(project_id=uuid4(), name="p", root=str(root), created_at=0, updated_at=0, **kw)


def make_bin(tmp: Path) -> str:
    p = tmp / "kiro-cli"
    p.write_text(f"#!{sys.executable}\n" + (HERE / "fake_kiro.py").read_text())
    p.chmod(p.stat().st_mode | stat.S_IEXEC)
    return str(p)


class Rig:
    def __init__(self, tmp: Path, scenario: dict[str, Any] | None = None, extra_env: dict[str, str] | None = None, **proj: Any) -> None:
        self.tmp = tmp
        self.root = tmp / "root"
        self.root.mkdir(exist_ok=True)
        self.log = tmp / "log.jsonl"
        self.sink = Sink()
        self.project = project(self.root, **proj)
        self.env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp), "KIRO_FAKE": json.dumps(scenario or {}), "KIRO_FAKE_LOG": str(self.log)}
        self.env.update(extra_env or {})
        self.bin = make_bin(tmp)
        self.rows: list[process.ProcessRow] = []

    def backend(self, **kw: Any) -> KiroAcpBackend:
        async def rec(row: process.ProcessRow) -> None:
            self.rows.append(row)

        kw.setdefault("recorder", rec)
        kw.setdefault("scope_available", False)
        return KiroAcpBackend(kiro_bin=self.bin, env=self.env, **kw)

    def entries(self) -> list[dict[str, Any]]:
        if not self.log.exists():
            return []
        return [json.loads(x) for x in self.log.read_text().splitlines()]

    def received(self, method: str) -> list[dict[str, Any]]:
        return [e["in"] for e in self.entries() if "in" in e and e["in"].get("method") == method]


def run(coro: Any) -> Any:
    return asyncio.run(asyncio.wait_for(coro, 40))


async def open_(rig: Rig, **bk: Any) -> tuple[KiroAcpBackend, Any]:
    b = rig.backend(**bk)
    s = await b.start_session(rig.project, rig.sink)
    return b, s


# ------------------------------------------------------------- Req 3.1 / 3.2 / 3.3
def test_argv_is_exact_and_has_no_trust_flags(tmp_path: Path) -> None:
    argv = process.kiro_argv(project(tmp_path), "kiro-cli")
    assert argv == ["kiro-cli", "acp", "--agent-engine", "v3"]
    for bad in ("--model", "--agent", "--effort", "--trust-tools", "--trust-all-tools", "-a"):
        assert bad not in argv


def test_argv_ignores_project_fields(tmp_path: Path) -> None:
    p = project(tmp_path, kiro_model="x", kiro_agent="y", trusted_tools=("span_read",))
    assert process.kiro_argv(p, "kiro-cli") == ["kiro-cli", "acp", "--agent-engine", "v3"]


def test_spawned_child_gets_exact_argv_cwd_own_group(tmp_path: Path) -> None:
    rig = Rig(tmp_path)

    async def go() -> None:
        b, s = await open_(rig)
        first = rig.entries()[0]
        assert first["argv"] == ["acp", "--agent-engine", "v3"]
        assert Path(first["cwd"]).resolve() == rig.root.resolve()
        assert first["pgid_is_pid"] is True
        assert rig.rows and rig.rows[0].pgid == rig.rows[0].pid
        assert rig.rows[0].pgid != os.getpgrp()
        await b.close_session(s)

    run(go())


def test_scope_prefix() -> None:
    assert process.scope_prefix("4G", "u", available=False) == []
    assert process.scope_prefix(None, "u", available=True) == []
    pre = process.scope_prefix("4G", "u", available=True)
    assert pre[:4] == ["systemd-run", "--user", "--scope", "-q"]
    assert "MemoryMax=4G" in pre and "u" in pre


# ------------------------------------------------------------------------- Req 3.5
def test_scrubbed_env_allow_list() -> None:
    parent = {"HOME": "/h", "PATH": "/p", "LANG": "C", "LC_ALL": "C", "TERM": "x", "XDG_DATA_HOME": "/d",
              "KIRO_FOO": "1", "AWS_SECRET": "zzz", "ANTHROPIC_API_KEY": "k", "SHELL": "/bin/sh", "LC_TIME": "c"}
    out = process.scrubbed_env(parent)
    assert set(out) == {"HOME", "PATH", "LANG", "LC_ALL", "TERM", "XDG_DATA_HOME", "KIRO_FOO"}


def test_scrubbed_env_drops_variable_holding_a_secret() -> None:
    out = process.scrubbed_env({"HOME": "/h", "KIRO_TOKEN": "supersecretvalue", "KIRO_OK": "fine"}, ["supersecretvalue"])
    assert "KIRO_TOKEN" not in out and out["KIRO_OK"] == "fine"


def test_child_environment_is_scrubbed(tmp_path: Path) -> None:
    rig = Rig(tmp_path, extra_env={"MY_API_KEY": "abc", "KIRO_LEAK": "topsecretvalue1", "XDG_RUNTIME_DIR": "/run"})

    async def go() -> None:
        b, s = await open_(rig, secrets=lambda: ["topsecretvalue1"])
        names = set(rig.entries()[0]["env"]) - {"LC_CTYPE", "PWD", "SHLVL", "_", "OLDPWD"}
        assert "MY_API_KEY" not in names and "KIRO_LEAK" not in names
        assert "XDG_RUNTIME_DIR" in names and "HOME" in names
        await b.close_session(s)

    run(go())


# ----------------------------------------------------------------- Req 3.6 / handshake
def test_initialize_params(tmp_path: Path) -> None:
    rig = Rig(tmp_path)

    async def go() -> None:
        b, s = await open_(rig)
        init = rig.received("initialize")[0]["params"]
        assert init["protocolVersion"] == 1
        caps = init["clientCapabilities"]
        assert caps["fs"]["readTextFile"] is False and caps["fs"]["writeTextFile"] is False
        assert caps["terminal"] is False
        assert s.backend == "kiro" and s.backend_session_id == "s1"
        assert s.available_modes == ["vibe", "plan"]
        assert (await b.capabilities()).resume is True
        await b.close_session(s)

    run(go())


# ------------------------------------------------------------------------- Req 3.7
def test_protocol_version_mismatch_fails(tmp_path: Path) -> None:
    rig = Rig(tmp_path, {"protocol_version": 2})

    async def go() -> None:
        b = rig.backend()
        with pytest.raises(BackendFailed):
            await b.start_session(rig.project, rig.sink)
        assert "AGENT_PROTOCOL_UNSUPPORTED" in rig.sink.codes()
        assert SessionStatus.FAILED.value in rig.sink.statuses()

    run(go())


def test_initialize_timeout_fails_unavailable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(backend_mod, "INITIALIZE_TIMEOUT_S", 0.5)
    rig = Rig(tmp_path, {"init_silent": True})

    async def go() -> None:
        b = rig.backend()
        with pytest.raises(BackendFailed):
            await b.start_session(rig.project, rig.sink)
        assert "AGENT_UNAVAILABLE" in rig.sink.codes()
        assert SessionStatus.FAILED.value in rig.sink.statuses()
        # child stopped
        await asyncio.sleep(0.3)

    run(go())


def test_initialize_timeout_constant_is_30s() -> None:
    assert backend_mod.INITIALIZE_TIMEOUT_S == 30.0


# ------------------------------------------------------------------------- Req 3.8
def test_missing_binary(tmp_path: Path) -> None:
    sink = Sink()
    b = KiroAcpBackend(kiro_bin="kiro-cli-does-not-exist-xyz", env={"PATH": str(tmp_path)})

    async def go() -> None:
        with pytest.raises(BackendFailed):
            await b.start_session(project(tmp_path), sink)

    run(go())
    assert "AGENT_UNAVAILABLE" in sink.codes()
    assert SessionStatus.FAILED.value in sink.statuses()
    msg = sink.of(K.BACKEND_ERROR)[0]["message"].lower()
    assert "install" in msg


def test_exit_before_initialize(tmp_path: Path) -> None:
    rig = Rig(tmp_path, {"exit_before_init": 1, "stderr": ["error: not logged in"]})

    async def go() -> None:
        b = rig.backend()
        with pytest.raises(BackendFailed):
            await b.start_session(rig.project, rig.sink)

    run(go())
    assert "AGENT_UNAVAILABLE" in rig.sink.codes()
    assert SessionStatus.FAILED.value in rig.sink.statuses()
    msg = rig.sink.of(K.BACKEND_ERROR)[0]["message"]
    assert "kiro-cli login" in msg


def test_not_logged_in_rpc_error(tmp_path: Path) -> None:
    rig = Rig(tmp_path, {"init_error": "User is not logged in"})

    async def go() -> None:
        b = rig.backend()
        with pytest.raises(BackendFailed):
            await b.start_session(rig.project, rig.sink)

    run(go())
    assert "AGENT_UNAVAILABLE" in rig.sink.codes()
    assert "kiro-cli login" in rig.sink.of(K.BACKEND_ERROR)[0]["message"]


# --------------------------------------------------------- Req 3.2 config + 4.3 mode
def test_config_options_applied_before_first_prompt(tmp_path: Path) -> None:
    rig = Rig(tmp_path, {"prompt_updates": []}, kiro_model="m2")

    async def go() -> None:
        b, s = await open_(rig)
        await b.prompt(s, "hi")
        methods = [e["in"]["method"] for e in rig.entries() if "in" in e and "method" in e["in"]]
        ip = methods.index("session/prompt")
        cfg = [e["in"]["params"] for e in rig.entries() if "in" in e and e["in"].get("method") == "session/set_config_option"]
        by = {c["configId"]: c["value"] for c in cfg}
        assert by["model"] == "m2" and by["autopilot"] == "on"
        last_cfg = max(i for i, m in enumerate(methods) if m == "session/set_config_option")
        assert last_cfg < ip
        await b.close_session(s)

    run(go())


def test_model_not_set_means_no_model_option(tmp_path: Path) -> None:
    rig = Rig(tmp_path)

    async def go() -> None:
        b, s = await open_(rig)
        ids = [e["in"]["params"]["configId"] for e in rig.entries() if "in" in e and e["in"].get("method") == "session/set_config_option"]
        assert "model" not in ids and "autopilot" in ids
        await b.close_session(s)

    run(go())


def test_unavailable_model_notice(tmp_path: Path) -> None:
    rig = Rig(tmp_path, {}, kiro_model="nope")

    async def go() -> None:
        b, s = await open_(rig)
        assert "AGENT_MODEL_UNAVAILABLE" in rig.sink.codes()
        await b.close_session(s)

    run(go())


def test_kiro_mode_applied_before_first_prompt(tmp_path: Path) -> None:
    rig = Rig(tmp_path, {}, kiro_mode="plan")

    async def go() -> None:
        b, s = await open_(rig)
        modes = rig.received("session/set_mode")
        assert modes and modes[0]["params"]["modeId"] == "plan"
        await b.close_session(s)

    run(go())


def test_kiro_agent_replaces_kiro_mode(tmp_path: Path) -> None:
    rig = Rig(tmp_path, {"modes": ["vibe", "plan", "myagent"]}, kiro_mode="plan", kiro_agent="myagent")

    async def go() -> None:
        b, s = await open_(rig)
        ids = [m["params"]["modeId"] for m in rig.received("session/set_mode")]
        assert ids == ["myagent"]
        await b.close_session(s)

    run(go())


def test_unadvertised_mode_at_start_gives_notice_naming_modes(tmp_path: Path) -> None:
    rig = Rig(tmp_path, {}, kiro_mode="bogus")

    async def go() -> None:
        b, s = await open_(rig)
        msgs = [p["message"] for p in rig.sink.of(K.BACKEND_ERROR)]
        assert any("vibe" in m and "plan" in m for m in msgs)
        assert not rig.received("session/set_mode")
        await b.close_session(s)

    run(go())


def test_set_mode_rejects_unadvertised(tmp_path: Path) -> None:
    rig = Rig(tmp_path)

    async def go() -> None:
        b, s = await open_(rig)
        before = len(rig.received("session/set_mode"))
        with pytest.raises(ValueError):
            await b.set_mode(s, "bogus")
        assert len(rig.received("session/set_mode")) == before
        assert any("plan" in p["message"] for p in rig.sink.of(K.BACKEND_ERROR))
        await b.set_mode(s, "plan")
        assert rig.received("session/set_mode")[-1]["params"]["modeId"] == "plan"
        await b.close_session(s)

    run(go())


# ------------------------------------------------------------------------- Req 3.9
@pytest.mark.parametrize(
    "update,kind",
    [
        ({"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "hi"}}, K.MESSAGE_CHUNK),
        ({"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "hm"}}, K.THOUGHT_CHUNK),
        ({"sessionUpdate": "plan", "entries": []}, K.PLAN),
        ({"sessionUpdate": "tool_call", "toolCallId": "t1", "title": "x"}, K.TOOL_CALL),
        ({"sessionUpdate": "tool_call_update", "toolCallId": "t1", "status": "completed"}, K.TOOL_CALL_UPDATE),
        ({"sessionUpdate": "session_info_update", "_meta": {"kiro": {"kind": "focus_update", "status": "in_progress"}}}, K.STATUS),
        ({"sessionUpdate": "session_info_update", "_meta": {"kiro": {"kind": "turn_completion", "usage": {"credits": 1.5}}}}, K.USAGE),
        ({"sessionUpdate": "session_info_update", "_meta": {"kiro": {"kind": "session_usage"}}}, K.USAGE),
        ({"sessionUpdate": "something_new"}, K.RAW),
        ({"sessionUpdate": "available_commands_update"}, K.RAW),
    ],
)
def test_map_update_kinds(update: dict[str, Any], kind: AgentEventKind) -> None:
    assert mapping.map_update(update)[0] == kind


def test_map_message_chunk_payload() -> None:
    k, p = mapping.map_update({"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "hello"}})
    assert p == {"text": "hello"}


def test_prompt_streams_mapped_events_then_turn_end(tmp_path: Path) -> None:
    ups = [{"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "a"}},
           {"sessionUpdate": "tool_call", "toolCallId": "t", "title": "T"}]
    rig = Rig(tmp_path, {"prompt_updates": ups, "stop_reason": "end_turn"})

    async def go() -> None:
        b, s = await open_(rig)
        await b.prompt(s, "go")
        await asyncio.sleep(0.2)
        kinds = [k for t, k, _ in rig.sink.events if t == 1]
        assert K.MESSAGE_CHUNK in kinds and K.TOOL_CALL in kinds and kinds[-1] == K.TURN_END
        assert rig.sink.of(K.TURN_END)[-1]["stop_reason"] == "END_TURN"
        pr = rig.received("session/prompt")[0]["params"]
        assert pr["sessionId"] == "s1" and pr["prompt"] == [{"type": "text", "text": "go"}]
        await b.close_session(s)

    run(go())


@pytest.mark.parametrize("reason,expected", [("end_turn", "END_TURN"), ("cancelled", "CANCELLED"), ("max_tokens", "MAX_TOKENS"), ("refusal", "REFUSAL")])
def test_stop_reasons(reason: str, expected: str) -> None:
    assert mapping.map_stop_reason(reason).value == expected


# ------------------------------------------------------------------ Req 3.10 / 3.11
PERM = {
    "jsonrpc": "2.0", "id": 77, "method": "session/request_permission",
    "params": {
        "sessionId": "s1",
        "toolCall": {"toolCallId": "tc", "title": "Write", "kind": "edit", "rawInput": {"p": 1}, "locations": [{"path": "/a"}], "content": []},
        "options": [{"optionId": "o1", "name": "Allow", "kind": "allow_once"}, {"optionId": "o2", "name": "No", "kind": "reject_once"}],
        "_meta": {"x": [1, 2]},
    },
}


def test_permission_payload_fields() -> None:
    p = mapping.permission_payload(77, PERM["params"])
    assert p["request_id"] == 77
    assert p["tool_call"] == PERM["params"]["toolCall"]
    assert p["options"] == [{"optionId": "o1", "kind": "allow_once"}, {"optionId": "o2", "kind": "reject_once"}]
    assert p["_meta"] == {"x": [1, 2]}


def _perm_flow(tmp_path: Path, outcome: Any) -> tuple[Rig, dict[str, Any]]:
    rig = Rig(tmp_path, {"prompt_requests": [PERM]})
    box: dict[str, Any] = {}

    async def go() -> None:
        b, s = await open_(rig)
        task = asyncio.create_task(b.prompt(s, "x"))
        for _ in range(100):
            if rig.sink.of(K.PERMISSION_REQUEST):
                break
            await asyncio.sleep(0.05)
        box["event"] = rig.sink.of(K.PERMISSION_REQUEST)[0]
        await b.answer_permission(s, 77, outcome)
        await asyncio.wait_for(task, 10)
        await b.close_session(s)

    run(go())
    return rig, box


def test_permission_request_emitted_and_selected_answer(tmp_path: Path) -> None:
    rig, box = _perm_flow(tmp_path, Selected(option_kind="allow_once"))
    assert box["event"]["request_id"] == 77 and box["event"]["_meta"] == {"x": [1, 2]}
    answers = [e["in"] for e in rig.entries() if "in" in e and e["in"].get("id") == 77]
    assert answers and answers[0]["result"] == {"outcome": {"outcome": "selected", "optionId": "o1"}}


def test_permission_cancelled_answer(tmp_path: Path) -> None:
    rig, _ = _perm_flow(tmp_path, Cancelled())
    answers = [e["in"] for e in rig.entries() if "in" in e and e["in"].get("id") == 77]
    assert answers[0]["result"]["outcome"]["outcome"] == "cancelled"


def test_permission_option_not_offered_is_cancelled(tmp_path: Path) -> None:
    rig, _ = _perm_flow(tmp_path, Selected(option_kind="allow_always"))
    answers = [e["in"] for e in rig.entries() if "in" in e and e["in"].get("id") == 77]
    assert answers[0]["result"]["outcome"]["outcome"] == "cancelled"


def test_unknown_permission_answer_raises(tmp_path: Path) -> None:
    rig = Rig(tmp_path)

    async def go() -> None:
        b, s = await open_(rig)
        with pytest.raises(KeyError):
            await b.answer_permission(s, 12345, Cancelled())
        await b.close_session(s)

    run(go())


def test_other_request_answered_32601_and_raw(tmp_path: Path) -> None:
    req = {"jsonrpc": "2.0", "id": 5, "method": "fs/read_text_file", "params": {"path": "/etc/passwd"}}
    rig = Rig(tmp_path, {"prompt_requests": [req]})

    async def go() -> None:
        b, s = await open_(rig)
        await asyncio.wait_for(b.prompt(s, "x"), 10)
        ans = [e["in"] for e in rig.entries() if "in" in e and e["in"].get("id") == 5]
        assert ans and ans[0]["error"]["code"] == -32601
        raws = rig.sink.of(K.RAW)
        assert any(r.get("message", {}).get("method") == "fs/read_text_file" for r in raws)
        await b.close_session(s)

    run(go())


# ------------------------------------------------------------------------- Req 3.12
def test_stderr_ring_keeps_redacted_tail() -> None:
    ring = process.StderrRing()
    for i in range(300):
        ring.add(f"line {i}\n")
    tail = ring.tail()
    assert len(tail) == 20 and tail[-1] == "line 299"
    assert len(ring.tail(1000)) == 200


def test_stderr_redacts_configured_secret() -> None:
    from capme.security import redact as r

    r.configure_secrets(["hunter2hunter2"])
    try:
        ring = process.StderrRing()
        assert "hunter2hunter2" not in ring.add("token=hunter2hunter2 end")
        assert all("hunter2hunter2" not in x for x in ring.tail())
    finally:
        r.configure_secrets([])


def test_crash_reports_at_most_20_stderr_lines(tmp_path: Path) -> None:
    rig = Rig(tmp_path, {"crash_on_prompt": True, "crash_stderr": 40})

    async def go() -> None:
        b, s = await open_(rig)
        await asyncio.wait_for(b.prompt(s, "x"), 10)
        errs = [p for p in rig.sink.of(K.BACKEND_ERROR) if p.get("code") == "AGENT_CRASHED"]
        assert errs, rig.sink.events
        tail = errs[0]["stderr_tail"]
        assert 0 < len(tail) <= 20
        assert rig.sink.of(K.TURN_END)[-1]["stop_reason"] == "BACKEND_CRASHED"
        await b.close_session(s)

    run(go())


def test_no_stderr_shown_when_child_is_healthy(tmp_path: Path) -> None:
    rig = Rig(tmp_path, {"stderr": ["warming up", "all fine"]})

    async def go() -> None:
        b, s = await open_(rig)
        await b.prompt(s, "x")
        assert not any("stderr_tail" in p for p in rig.sink.of(K.BACKEND_ERROR))
        assert not any("warming up" in json.dumps(p) for _, _, p in rig.sink.events)
        await b.close_session(s)

    run(go())


# ------------------------------------------------------------------------- Req 3.13
def test_parse_message_rejects_non_object_and_garbage() -> None:
    for bad in ("not json", "[1,2]", '"s"', "42", ""):
        with pytest.raises(ValueError):
            acp.parse_message(bad)


class FakeReader:
    def __init__(self, lines: list[bytes]) -> None:
        self.lines = list(lines)

    async def readline(self) -> bytes:
        if self.lines:
            return self.lines.pop(0)
        await asyncio.sleep(3600)
        return b""


class FakeWriter:
    def __init__(self) -> None:
        self.data = b""

    def write(self, data: bytes) -> None:
        self.data += data

    async def drain(self) -> None:
        return None


def _conn_run(lines: list[bytes]) -> tuple[acp.AcpConnection, list[Any], list[bool]]:
    notes: list[Any] = []
    closed: list[bool] = []
    box: dict[str, Any] = {}

    async def go() -> None:
        c = acp.AcpConnection(FakeReader(lines), FakeWriter(), on_notification=notes.append, on_closed=closed.append)
        c.start()
        await asyncio.sleep(0.3)
        box["c"] = c
        await c.stop()

    run(go())
    return box["c"], notes, closed


def test_19_bad_lines_do_not_crash() -> None:
    good = b'{"jsonrpc":"2.0","method":"n","params":{}}\n'
    c, notes, closed = _conn_run([b"junk\n"] * 19 + [good])
    assert not closed and len(notes) == 1


def test_20_consecutive_bad_lines_crash() -> None:
    c, notes, closed = _conn_run([b"junk\n"] * 20)
    assert closed == [True] and c.crashed_on_garbage


def test_valid_line_resets_garbage_counter() -> None:
    good = b'{"jsonrpc":"2.0","method":"n","params":{}}\n'
    c, notes, closed = _conn_run(([b"junk\n"] * 19 + [good]) * 3)
    assert not closed and len(notes) == 3


def test_eof_closes_without_garbage_flag() -> None:
    c, _, closed = _conn_run([b""])
    assert closed == [False]


def test_garbage_from_child_is_ignored_then_crash_reported(tmp_path: Path) -> None:
    rig = Rig(tmp_path, {"garbage_lines": 5})

    async def go() -> None:
        b, s = await open_(rig)
        await asyncio.wait_for(b.prompt(s, "x"), 10)
        assert rig.sink.of(K.TURN_END)[-1]["stop_reason"] == "END_TURN"
        assert "AGENT_CRASHED" not in rig.sink.codes()
        await b.close_session(s)

    run(go())


def test_twenty_garbage_lines_from_child_is_a_crash(tmp_path: Path) -> None:
    rig = Rig(tmp_path, {"garbage_lines": 20, "prompt_delay": 5})

    async def go() -> None:
        b, s = await open_(rig)
        await asyncio.wait_for(b.prompt(s, "x"), 15)
        assert "AGENT_CRASHED" in rig.sink.codes()
        assert rig.sink.of(K.TURN_END)[-1]["stop_reason"] == "BACKEND_CRASHED"
        await b.close_session(s)

    run(go())


# ------------------------------------------------------------------------- Req 3.14
def test_stall_sets_stalled_notice_and_recovers_without_cancel(tmp_path: Path) -> None:
    ups = [{"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "x"}}]
    rig = Rig(tmp_path, {"prompt_delay": 1.5, "prompt_updates": ups})

    async def go() -> None:
        b, s = await open_(rig, stall_timeout_s=0.4)
        await b.prompt(s, "x")
        await asyncio.sleep(0.2)
        st = rig.sink.statuses()
        assert "STALLED" in st
        assert "AGENT_STALLED" in rig.sink.codes()
        assert not rig.received("session/cancel")
        assert rig.sink.of(K.TURN_END)[-1]["stop_reason"] == "END_TURN"
        await b.close_session(s)

    run(go())


def test_stall_returns_to_running_on_next_message(tmp_path: Path) -> None:
    # The reply to the prompt (after the stall) is the next upstream message.
    rig = Rig(tmp_path, {"prompt_delay": 1.2})

    async def go() -> None:
        b, s = await open_(rig, stall_timeout_s=0.4)
        await b.prompt(s, "x")
        await asyncio.sleep(0.3)
        st = rig.sink.statuses()
        assert "STALLED" in st
        assert "RUNNING" in st[st.index("STALLED"):]
        await b.close_session(s)

    run(go())


def test_no_stall_when_messages_arrive(tmp_path: Path) -> None:
    rig = Rig(tmp_path, {"prompt_delay": 0.1})

    async def go() -> None:
        b, s = await open_(rig, stall_timeout_s=5)
        await b.prompt(s, "x")
        assert "STALLED" not in rig.sink.statuses()
        await b.close_session(s)

    run(go())


# ------------------------------------------------------------------------- Req 4.6
def test_cancel_sends_session_cancel_notification(tmp_path: Path) -> None:
    rig = Rig(tmp_path, {})

    async def go() -> None:
        b, s = await open_(rig)
        await b.cancel(s)
        await asyncio.sleep(0.3)
        c = rig.received("session/cancel")
        assert c and c[0]["params"]["sessionId"] == "s1" and "id" not in c[0]
        await b.close_session(s)

    run(go())


# ------------------------------------------------------------------------- Req 4.7
def test_load_session_sends_session_load_and_suppresses_replay(tmp_path: Path) -> None:
    replay = [{"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "OLD"}, "_meta": {"kiro": {"replay": True}}},
              {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "OLD2"}}]
    rig = Rig(tmp_path, {"load_replay": replay})

    async def go() -> None:
        b = rig.backend()
        s = await b.load_session(rig.project, "s1", rig.sink)
        await asyncio.sleep(0.3)
        loads = rig.received("session/load")
        assert loads and loads[0]["params"]["sessionId"] == "s1"
        assert not rig.received("session/new")
        assert not rig.sink.of(K.MESSAGE_CHUNK)
        assert all(t == 0 for t, k, _ in rig.sink.events if k in (K.RAW, K.MESSAGE_CHUNK))
        assert s.backend_session_id == "s1"
        await b.close_session(s)

    run(go())


def test_replay_marker_after_load_is_not_a_turn_event(tmp_path: Path) -> None:
    up = {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "r"}, "_meta": {"kiro": {"replay": True}}}
    assert mapping.is_replay(up) and not mapping.is_replay({"sessionUpdate": "plan"})


# ------------------------------------------------------------------- Req 3.15
MSGS = [
    {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": 1, "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False}}},
    {"jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": "é\u2028 \"q\" \n"}},
    {"jsonrpc": "2.0", "id": "abc", "result": {"outcome": {"outcome": "cancelled"}}},
    {"jsonrpc": "2.0", "id": 3, "error": {"code": -32601, "message": "nope"}},
    PERM,
]


@pytest.mark.parametrize("msg", MSGS)
def test_round_trip(msg: dict[str, Any]) -> None:
    line = acp.serialize_message(msg)
    assert "\n" not in line
    assert acp.parse_message(line) == msg
    assert acp.parse_message(line.encode() + b"\n") == msg


def test_requests_get_increasing_integer_ids() -> None:
    w = FakeWriter()

    async def go() -> None:
        c = acp.AcpConnection(FakeReader([]), w)
        t1 = asyncio.create_task(c.request("a", {}, timeout=0.2))
        t2 = asyncio.create_task(c.request("b", {}, timeout=0.2))
        await asyncio.gather(t1, t2, return_exceptions=True)

    run(go())
    ids = [json.loads(x)["id"] for x in w.data.decode().splitlines()]
    assert len(ids) == 2 and len(set(ids)) == 2 and all(isinstance(i, int) for i in ids)
