"""Fake ACP agent: a stdio JSON-RPC 2.0 program driven by a JSON scenario (design, Testing Strategy).

Usage:  python fake_agent.py <scenario.json>   (or env FAKE_ACP_SCENARIO)

Wire format is newline-delimited JSON-RPC, as spoken by ``kiro-cli acp`` (facts: acp-spike.md,
task 2.1). Scenario keys (all optional):

* ``initialize``: result object (default: protocolVersion 1, loadSession true).
* ``session_new``: result object (default: sessionId, modes, configOptions as kiro-cli v3).
* ``session_load``: {"replay": [update, ...], "after": [update, ...], "result": {}}.
  Each replay update is sent with ``_meta.kiro.replay = true`` unless it has ``"unmarked": true``.
* ``prompts``: one entry per ``session/prompt``, each {"steps": [...], "stop_reason": "end_turn"}.
  Step forms:
    {"update": <session/update params.update>}          send a session/update notification
    {"permission": <request_permission params>, "expect": {"outcome": ..., "optionId": ...}}
                                                        send a request, wait for the answer,
                                                        check it against ``expect`` (subset match)
    {"wait_cancel": true}                               wait for session/cancel, stop "cancelled"
    {"write_file": {"path": ..., "text": ..., "if_selected": "<optionId>"}}
                                                        write the file, only when the last permission
                                                        answer selected that option (an approved write)
    {"sleep_ms": N}
    {"raw": <any JSON object>}                          send the object unchanged
    {"crash": <exit code>}                              exit at once (crash point)
  A permission step that receives session/cancel while waiting ends the turn "cancelled".
* ``errors``: {"<method>": {"code": -32000, "message": "..."}} makes that method fail.
* ``record_path``: file where every received message and every checked answer is appended as JSON.
* ``exit_after_method``: exit (crash point) right after answering this method.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any

Json = dict[str, Any]

DEFAULT_SESSION_ID = "fake-session-1"

WRITE_PERMISSION_OPTIONS = [
    {"optionId": "accept", "name": "Yes", "kind": "allow_once"},
    {"optionId": "always-accept", "name": "Always", "kind": "allow_always"},
    {"optionId": "reject", "name": "No", "kind": "reject_once"},
    {"optionId": "always-reject", "name": "Never", "kind": "reject_always"},
]

DEFAULT_SESSION_NEW = {
    "sessionId": DEFAULT_SESSION_ID,
    "modes": {
        "currentModeId": "vibe",
        "availableModes": [{"id": "vibe", "name": "vibe"}, {"id": "spec", "name": "spec"}],
    },
    "configOptions": [
        {"id": "model", "type": "select", "currentValue": "auto",
         "options": [{"value": "auto"}, {"value": "claude-haiku-5.5"}]},
        {"id": "autopilot", "type": "select", "currentValue": "on",
         "options": [{"value": "on"}, {"value": "off"}]},
    ],
}

STOP_REASONS = {"end_turn", "cancelled", "max_tokens", "refusal"}


def write_permission_request(path: str = "a.txt", text: str = "hi", tool_call_id: str = "tc-1") -> Json:
    """Params of a file-write permission request as kiro-cli 3.2.1 sends them."""
    return {
        "sessionId": DEFAULT_SESSION_ID,
        "toolCall": {"toolCallId": tool_call_id, "kind": "edit", "status": "pending",
                     "rawInput": {"path": path, "text": text},
                     "locations": [{"path": path}]},
        "options": WRITE_PERMISSION_OPTIONS,
        "_meta": {"kiro": {"consent": {"capability": "fs_write", "resource": path}}},
    }


def mcp_permission_request(server: str, tool: str, tool_call_id: str = "tc-mcp") -> Json:
    return {
        "sessionId": DEFAULT_SESSION_ID,
        "toolCall": {"toolCallId": tool_call_id, "kind": "other", "status": "pending"},
        "options": WRITE_PERMISSION_OPTIONS,
        "_meta": {"kiro": {"consent": {"capability": "mcp", "resource": f"{server}/{tool}"},
                           "mcpTool": {"identity": {"serverName": server, "toolName": tool}}}},
    }


def load_scenario(path: str | Path) -> Json:
    data = json.loads(Path(path).read_text())
    if not isinstance(data, dict):
        raise ValueError("scenario must be a JSON object")
    return data


class FakeAgent:
    def __init__(self, scenario: Json, stdin: Any = None, stdout: Any = None) -> None:
        self.sc = scenario
        self.stdin = stdin or sys.stdin
        self.stdout = stdout or sys.stdout
        self.prompt_index = 0
        self.next_id = 1000
        self.session_id = DEFAULT_SESSION_ID
        self.last_option: str | None = None  # optionId of the latest permission answer
        self.pending: list[Json] = []  # messages read while waiting, replayed in order

    # ------------------------------------------------------------ plumbing
    def record(self, entry: Json) -> None:
        path = self.sc.get("record_path")
        if path:
            with open(path, "a") as fh:
                fh.write(json.dumps(entry) + "\n")

    def send(self, obj: Json) -> None:
        self.stdout.write(json.dumps(obj) + "\n")
        self.stdout.flush()

    def read(self) -> Json | None:
        if self.pending:
            return self.pending.pop(0)
        line = self.stdin.readline()
        if not line:
            return None
        msg: Json = json.loads(line)
        self.record({"received": msg})
        return msg

    def reply(self, msg: Json, result: Json) -> None:
        err = self.sc.get("errors", {}).get(msg.get("method"))
        if err:
            self.send({"jsonrpc": "2.0", "id": msg["id"], "error": err})
        else:
            self.send({"jsonrpc": "2.0", "id": msg["id"], "result": result})

    def update(self, upd: Json, replay: bool = False) -> None:
        upd = dict(upd)
        if replay and not upd.pop("unmarked", False):
            meta = dict(upd.get("_meta", {}))
            meta["kiro"] = {**meta.get("kiro", {}), "replay": True}
            upd["_meta"] = meta
        self.send({"jsonrpc": "2.0", "method": "session/update",
                   "params": {"sessionId": self.session_id, "update": upd}})

    def crash(self, code: int) -> None:
        self.stdout.flush()
        os._exit(code)

    # ------------------------------------------------------------ prompt turn
    def run_prompt(self, msg: Json) -> None:
        prompts = self.sc.get("prompts", [])
        spec = prompts[self.prompt_index] if self.prompt_index < len(prompts) else {}
        self.prompt_index += 1
        stop = spec.get("stop_reason", "end_turn")
        for step in spec.get("steps", []):
            if "update" in step:
                self.update(step["update"])
            elif "raw" in step:
                self.send(step["raw"])
            elif "write_file" in step:
                spec_w = step["write_file"]
                needed = spec_w.get("if_selected")
                if needed is None or self.last_option == needed:
                    Path(spec_w["path"]).write_text(spec_w["text"], encoding="utf-8")
            elif "sleep_ms" in step:
                time.sleep(step["sleep_ms"] / 1000)
            elif "crash" in step:
                self.crash(int(step["crash"]))
            elif step.get("wait_cancel"):
                if not self.wait_for_cancel():
                    return
                stop = "cancelled"
                break
            elif "permission" in step:
                result = self.permission(step)
                if result == "cancelled":
                    stop = "cancelled"
                    break
        if stop not in STOP_REASONS:
            raise ValueError(f"bad stop_reason {stop!r}")
        self.reply(msg, {"stopReason": stop})

    def wait_for_cancel(self) -> bool:
        while True:
            m = self.read()
            if m is None:
                return False
            if m.get("method") == "session/cancel":
                return True

    def permission(self, step: Json) -> str:
        self.next_id += 1
        rid = step.get("request_id", self.next_id)
        self.send({"jsonrpc": "2.0", "id": rid, "method": "session/request_permission",
                   "params": step["permission"]})
        while True:
            m = self.read()
            if m is None:
                self.crash(1)
            assert m is not None
            if m.get("method") == "session/cancel":
                return "cancelled"
            if m.get("id") == rid and "method" not in m:
                answer = m.get("result", {}).get("outcome", {})
                self.last_option = answer.get("optionId")
                expect = step.get("expect")
                ok = expect is None or all(answer.get(k) == v for k, v in expect.items())
                self.record({"answer": answer, "request_id": rid, "matched_expect": ok})
                return "ok" if ok else "mismatch"

    # ------------------------------------------------------------ main loop
    def serve(self) -> int:
        while True:
            msg = self.read()
            if msg is None:
                return 0
            method = msg.get("method")
            if method is None or "id" not in msg:
                continue  # notifications (cancel outside a turn) and stray responses
            if method == "initialize":
                self.reply(msg, self.sc.get("initialize", {
                    "protocolVersion": 1,
                    "agentCapabilities": {"loadSession": True}}))
            elif method == "session/new":
                res = dict(self.sc.get("session_new", DEFAULT_SESSION_NEW))
                self.session_id = res.get("sessionId", DEFAULT_SESSION_ID)
                self.reply(msg, res)
            elif method == "session/load":
                self.session_id = msg.get("params", {}).get("sessionId", self.session_id)
                load = self.sc.get("session_load", {})
                for upd in load.get("replay", []):
                    self.update(upd, replay=True)
                self.reply(msg, load.get("result", {}))
                for upd in load.get("after", []):
                    self.update(upd)
            elif method == "session/prompt":
                self.run_prompt(msg)
            else:  # session/set_config_option, session/set_mode, session/close, ...
                self.reply(msg, {})
            if self.sc.get("exit_after_method") == method:
                self.crash(int(self.sc.get("exit_code", 1)))


def main(argv: list[str]) -> int:
    path = argv[1] if len(argv) > 1 else os.environ.get("FAKE_ACP_SCENARIO")
    scenario = load_scenario(path) if path else {}
    return FakeAgent(scenario).serve()


if __name__ == "__main__":
    sys.exit(main(sys.argv))
