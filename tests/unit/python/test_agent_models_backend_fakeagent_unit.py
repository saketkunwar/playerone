"""Unit tests for task 10: agent models, backend protocol, tool table, fake ACP agent."""
from __future__ import annotations

import inspect
import json
import subprocess
import sys
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError

from capme.agent import tool_table
from capme.agent.backend import BACKEND_OPERATIONS, AgentBackend, EventSink
from capme.agent.models import (
    AgentEvent,
    AgentEventKind,
    Capabilities,
    Cancelled,
    Selected,
    SessionStatus,
    StopReason,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "acp"
FAKE = FIXTURES / "fake_agent.py"


def _event(kind: AgentEventKind, payload: dict[str, Any], **kw: Any) -> AgentEvent:
    base: dict[str, Any] = dict(agent_session_id=uuid4(), turn_index=1, seq=1, received_at=1,
                                kind=kind, payload=payload)
    base.update(kw)
    return AgentEvent(**base)


# ------------------------------------------------------------------ models
def test_event_carries_required_fields_and_forbids_extras() -> None:
    ev = _event(AgentEventKind.MESSAGE_CHUNK, {"text": "x"})
    assert ev.seq == 1 and ev.received_at == 1
    with pytest.raises(ValidationError):
        _event(AgentEventKind.MESSAGE_CHUNK, {}, bogus=1)


@pytest.mark.parametrize("field,value", [("seq", 0), ("turn_index", -1)])
def test_event_numeric_bounds(field: str, value: int) -> None:
    with pytest.raises(ValidationError):
        _event(AgentEventKind.RAW, {"message": {}}, **{field: value})


def test_turn_index_zero_allowed_outside_a_turn() -> None:
    _event(AgentEventKind.STATUS, {"status": "STARTING"}, turn_index=0)


def test_status_payload_maps_to_session_status() -> None:
    for s in SessionStatus:
        _event(AgentEventKind.STATUS, {"status": s.value})
    with pytest.raises(ValidationError):
        _event(AgentEventKind.STATUS, {"status": "NOPE"})


def test_turn_end_payload_maps_to_stop_reason() -> None:
    assert {r.value for r in StopReason} == {
        "END_TURN", "CANCELLED", "MAX_TOKENS", "REFUSAL", "BACKEND_CRASHED", "BACKEND_ERROR"}
    for r in StopReason:
        _event(AgentEventKind.TURN_END, {"stop_reason": r.value})
    with pytest.raises(ValidationError):
        _event(AgentEventKind.TURN_END, {"stop_reason": "end_turn"})


def test_usage_payload_fields_and_nullability() -> None:
    _event(AgentEventKind.USAGE, {"credits": None, "input_tokens": None, "output_tokens": None,
                                  "context_percent": None})
    _event(AgentEventKind.USAGE, {"credits": 0.5, "input_tokens": 3, "output_tokens": 4,
                                  "context_percent": 12.5})
    with pytest.raises(ValidationError):
        _event(AgentEventKind.USAGE, {"credits": 1})
    with pytest.raises(ValidationError):
        _event(AgentEventKind.USAGE, {"credits": "x", "input_tokens": 1, "output_tokens": 1,
                                      "context_percent": None})
    with pytest.raises(ValidationError):
        _event(AgentEventKind.USAGE, {"credits": 1, "input_tokens": 1.5, "output_tokens": 1,
                                      "context_percent": None})


def test_raw_event_keeps_message_unchanged() -> None:
    msg = {"jsonrpc": "2.0", "method": "weird/thing", "params": {"a": [1, None, "x"]}}
    ev = _event(AgentEventKind.RAW, {"message": msg})
    assert ev.payload["message"] == msg


def test_capabilities_modes() -> None:
    caps = Capabilities(tools=True, permissions=True, resume=True, modes=True, usage=True,
                        available_modes=["vibe", "spec"])
    assert caps.available_modes == ["vibe", "spec"]
    with pytest.raises(ValidationError):
        Capabilities(tools=True, permissions=True, resume=True, modes=False, usage=True,
                     available_modes=["vibe"])
    with pytest.raises(ValidationError):
        Capabilities(tools=True, permissions=True, resume=True, modes=True, usage=True, extra=1)  # type: ignore[call-arg]


def test_permission_outcome_variants() -> None:
    assert Selected(option_kind="allow_once").outcome == "selected"
    assert Cancelled().outcome == "cancelled"


# ------------------------------------------------------------------ backend protocol
def test_backend_protocol_has_the_eight_operations() -> None:
    assert BACKEND_OPERATIONS == ("capabilities", "start_session", "load_session", "prompt",
                                  "cancel", "answer_permission", "set_mode", "close_session")
    for name in BACKEND_OPERATIONS:
        assert inspect.iscoroutinefunction(getattr(AgentBackend, name))
    assert inspect.iscoroutinefunction(EventSink.emit)


# ------------------------------------------------------------------ tool table
def test_read_only_table_is_exactly_the_three_span_tools() -> None:
    assert tool_table.READ_ONLY_TOOLS == frozenset({
        "@capme-sources/list_sources", "@capme-sources/search_sources",
        "@capme-sources/read_span"})
    assert not any("read_file" in k for k in tool_table.READ_ONLY_TOOLS)


def _mcp_params(server: str = "capme-sources", tool: str = "read_span", cap: str = "mcp",
                resource: str | None = None) -> dict[str, Any]:
    return {"toolCall": {}, "_meta": {"kiro": {
        "consent": {"capability": cap, "resource": resource or f"{server}/{tool}"},
        "mcpTool": {"identity": {"serverName": server, "toolName": tool}}}}}


def test_trust_key_requires_mcp_capability_and_matching_resource() -> None:
    assert tool_table.trust_key(_mcp_params()) == "@capme-sources/read_span"
    assert tool_table.trust_key(_mcp_params(cap="fs_read")) is None
    assert tool_table.trust_key(_mcp_params(resource="other/read_span")) is None
    assert tool_table.trust_key({}) is None
    assert tool_table.trust_key({"_meta": {"kiro": {"consent": {"capability": "mcp"}}}}) is None


def test_is_read_only() -> None:
    assert tool_table.is_read_only("@capme-sources/list_sources")
    assert not tool_table.is_read_only("@probe/probe_echo")
    assert not tool_table.is_read_only(None)


# ------------------------------------------------------------------ fake agent
class _Rpc:
    def __init__(self, scenario: dict[str, Any] | str, tmp: Path) -> None:
        if isinstance(scenario, dict):
            p = tmp / "sc.json"
            p.write_text(json.dumps(scenario))
        else:
            p = FIXTURES / "scenarios" / scenario
        self.proc = subprocess.Popen([sys.executable, str(FAKE), str(p)], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, text=True)
        self.n = 0

    def send(self, obj: dict[str, Any]) -> None:
        assert self.proc.stdin
        self.proc.stdin.write(json.dumps(obj) + "\n")
        self.proc.stdin.flush()

    def call(self, method: str, params: dict[str, Any] | None = None) -> int:
        self.n += 1
        self.send({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params or {}})
        return self.n

    def read(self) -> dict[str, Any] | None:
        assert self.proc.stdout
        line = self.proc.stdout.readline()
        return json.loads(line) if line else None

    def until_response(self, rid: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        seen: list[dict[str, Any]] = []
        while True:
            m = self.read()
            assert m is not None, "agent exited"
            if m.get("id") == rid and "method" not in m:
                return seen, m
            seen.append(m)

    def close(self) -> None:
        if self.proc.stdin:
            self.proc.stdin.close()
        self.proc.wait(timeout=10)
        if self.proc.stdout:
            self.proc.stdout.close()


def test_fake_agent_handshake_and_defaults(tmp_path: Path) -> None:
    rpc = _Rpc({}, tmp_path)
    try:
        _, init = rpc.until_response(rpc.call("initialize"))
        assert init["result"]["protocolVersion"] == 1
        _, new = rpc.until_response(rpc.call("session/new"))
        ids = {o["id"] for o in new["result"]["configOptions"]}
        assert {"model", "autopilot"} <= ids
        _, setc = rpc.until_response(rpc.call("session/set_config_option"))
        assert setc["result"] == {}
    finally:
        rpc.close()


def test_fake_agent_permission_scenario_checks_expected_answer(tmp_path: Path) -> None:
    rec = tmp_path / "rec.jsonl"
    sc = json.loads((FIXTURES / "scenarios" / "write_rejected.json").read_text())
    sc["record_path"] = str(rec)
    rpc = _Rpc(sc, tmp_path)
    try:
        rpc.until_response(rpc.call("session/new"))
        pid = rpc.call("session/prompt", {"prompt": [{"type": "text", "text": "go"}]})
        seen: list[dict[str, Any]] = []
        while True:
            m = rpc.read()
            assert m is not None
            if m.get("method") == "session/request_permission":
                assert {o["kind"] for o in m["params"]["options"]} == {
                    "allow_once", "allow_always", "reject_once", "reject_always"}
                rpc.send({"jsonrpc": "2.0", "id": m["id"],
                          "result": {"outcome": {"outcome": "selected", "optionId": "reject"}}})
                continue
            if m.get("id") == pid:
                assert m["result"] == {"stopReason": "end_turn"}
                break
            seen.append(m)
        kinds = [m["params"]["update"]["sessionUpdate"] for m in seen]
        assert kinds == ["agent_message_chunk", "tool_call", "tool_call_update"]
    finally:
        rpc.close()
    entries = [json.loads(line) for line in rec.read_text().splitlines()]
    answers = [e for e in entries if "answer" in e]
    assert len(answers) == 1 and answers[0]["matched_expect"] is True


def test_fake_agent_flags_a_wrong_answer(tmp_path: Path) -> None:
    rec = tmp_path / "rec.jsonl"
    sc = json.loads((FIXTURES / "scenarios" / "write_rejected.json").read_text())
    sc["record_path"] = str(rec)
    rpc = _Rpc(sc, tmp_path)
    try:
        rpc.until_response(rpc.call("session/new"))
        pid = rpc.call("session/prompt")
        while True:
            m = rpc.read()
            assert m is not None
            if m.get("method") == "session/request_permission":
                rpc.send({"jsonrpc": "2.0", "id": m["id"],
                          "result": {"outcome": {"outcome": "selected", "optionId": "accept"}}})
            elif m.get("id") == pid:
                break
    finally:
        rpc.close()
    assert '"matched_expect": false' in rec.read_text()


def test_fake_agent_crash_point_exits_with_code(tmp_path: Path) -> None:
    rpc = _Rpc("crash_mid_turn.json", tmp_path)
    try:
        rpc.until_response(rpc.call("session/new"))
        rpc.call("session/prompt")
        first = rpc.read()
        assert first is not None and first["params"]["update"]["content"]["text"] == "partial"
        assert rpc.read() is None
        assert rpc.proc.wait(timeout=10) == 3
    finally:
        rpc.close()


def test_fake_agent_cancel_while_running(tmp_path: Path) -> None:
    rpc = _Rpc("cancel_running.json", tmp_path)
    try:
        rpc.until_response(rpc.call("session/new"))
        pid = rpc.call("session/prompt")
        assert rpc.read() is not None  # the chunk
        rpc.send({"jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": "x"}})
        _, resp = rpc.until_response(pid)
        assert resp["result"] == {"stopReason": "cancelled"}
    finally:
        rpc.close()


def test_fake_agent_cancel_while_permission_pending(tmp_path: Path) -> None:
    rpc = _Rpc("write_rejected.json", tmp_path)
    try:
        rpc.until_response(rpc.call("session/new"))
        pid = rpc.call("session/prompt")
        while True:
            m = rpc.read()
            assert m is not None
            if m.get("method") == "session/request_permission":
                break
        rpc.send({"jsonrpc": "2.0", "method": "session/cancel", "params": {}})
        _, resp = rpc.until_response(pid)
        assert resp["result"]["stopReason"] == "cancelled"
    finally:
        rpc.close()


def test_fake_agent_load_marks_replay_but_not_live_or_exempt_updates(tmp_path: Path) -> None:
    rpc = _Rpc("load_with_replay.json", tmp_path)
    try:
        updates, resp = rpc.until_response(rpc.call("session/load", {"sessionId": "s-9"}))
        marked = [u["params"]["update"].get("_meta", {}).get("kiro", {}).get("replay")
                  for u in updates]
        assert marked == [True, True, None]
        assert resp["result"] == {}
        after = rpc.read()  # sent after the load response (task 2.1 fact)
        assert after is not None
        assert after["params"]["update"]["sessionUpdate"] == "config_option_update"
        assert "replay" not in after["params"]["update"].get("_meta", {}).get("kiro", {})
    finally:
        rpc.close()


def test_fake_agent_error_injection_and_exit_after_method(tmp_path: Path) -> None:
    rpc = _Rpc({"errors": {"session/set_mode": {"code": -32000, "message": "no"}},
                "exit_after_method": "session/close", "exit_code": 7}, tmp_path)
    try:
        _, r = rpc.until_response(rpc.call("session/set_mode"))
        assert r["error"]["code"] == -32000
        rpc.until_response(rpc.call("session/close"))
        assert rpc.proc.wait(timeout=10) == 7
    finally:
        rpc.close()


def test_permission_builders_match_recorded_facts() -> None:
    sys.path.insert(0, str(FIXTURES))
    try:
        import fake_agent  # type: ignore[import-not-found]
    finally:
        sys.path.remove(str(FIXTURES))
    w = fake_agent.write_permission_request()
    assert [o["kind"] for o in w["options"]] == [
        "allow_once", "allow_always", "reject_once", "reject_always"]
    assert w["_meta"]["kiro"]["consent"]["capability"] == "fs_write"
    m = fake_agent.mcp_permission_request("capme-sources", "read_span")
    assert tool_table.trust_key(m) == "@capme-sources/read_span"
