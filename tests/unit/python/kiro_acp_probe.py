"""Probe `kiro-cli acp` and record the protocol facts the agent front end depends on (task 2.1).

Not a test module (no ``test_`` prefix): ``test_kiro_acp_facts.py`` (marker ``kiro``) calls the
``scenario_*`` functions and writes their results to one JSON file. Every scenario starts a fresh
``kiro-cli acp`` child in a temporary git repository, speaks newline-delimited JSON-RPC 2.0 on
stdio, and answers every permission request with a reject option unless the scenario says
otherwise. Nothing here sends project code anywhere except to the kiro-cli child.

Run one scenario by hand:  python kiro_acp_probe.py <name> [scratch_dir]
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

Json = dict[str, Any]
PermissionPolicy = Callable[[Json], Json | None]


def reject_policy(params: Json) -> Json | None:
    """Select the first ``reject_*`` option; None means answer ``cancelled``."""
    opt = next((o for o in params.get("options", []) if "reject" in str(o.get("kind"))), None)
    return {"outcome": "selected", "optionId": opt["optionId"]} if opt else None


def allow_once_policy(params: Json) -> Json | None:
    opt = next((o for o in params.get("options", []) if o.get("kind") == "allow_once"), None)
    return {"outcome": "selected", "optionId": opt["optionId"]} if opt else None


def make_repo(root: Path) -> Path:
    """A temporary git repository with a few small files."""
    root.mkdir(parents=True, exist_ok=True)
    for name, body in (("a.txt", "alpha\n"), ("x.txt", "delete me\n"), ("README.md", "# probe\n")):
        (root / name).write_text(body)
    env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
    for args in (["init", "-q"], ["add", "-A"],
                 ["-c", "user.name=p", "-c", "user.email=p@p", "commit", "-qm", "init"]):
        subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, env=env)
    return root


class AcpClient:
    def __init__(self, argv: list[str], cwd: Path, policy: PermissionPolicy = reject_policy) -> None:
        self.argv, self.cwd, self.policy = argv, cwd, policy
        self.proc: asyncio.subprocess.Process | None = None
        self.t0 = time.monotonic()
        self.log: list[Json] = []
        self.updates: list[Json] = []
        self.permission_requests: list[Json] = []
        self.hold_permissions = False  # when True, permission requests are recorded but not answered
        self.held_ids: list[Any] = []
        self._next = 1
        self._pending: dict[int, asyncio.Future[Json]] = {}
        self._reader: asyncio.Task[None] | None = None

    # -------------------------------------------------------------- plumbing
    def _stamp(self, direction: str, msg: Json) -> None:
        self.log.append({"t": round(time.monotonic() - self.t0, 3), "dir": direction, "msg": msg})

    async def start(self) -> None:
        self.proc = await asyncio.create_subprocess_exec(
            *self.argv, cwd=self.cwd, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        self._reader = asyncio.create_task(self._read())

    async def send(self, obj: Json) -> None:
        assert self.proc is not None and self.proc.stdin is not None
        self._stamp("out", obj)
        self.proc.stdin.write((json.dumps(obj) + "\n").encode())
        await self.proc.stdin.drain()

    async def request(self, method: str, params: Json, timeout: float = 120) -> Json:
        rid = self._next
        self._next += 1
        fut: asyncio.Future[Json] = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        await self.send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        return await asyncio.wait_for(fut, timeout)

    async def notify(self, method: str, params: Json) -> None:
        await self.send({"jsonrpc": "2.0", "method": method, "params": params})

    async def _read(self) -> None:
        assert self.proc is not None and self.proc.stdout is not None
        while line := await self.proc.stdout.readline():
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                self._stamp("in-nonjson", {"raw": line.decode(errors="replace")[:300]})
                continue
            self._stamp("in", msg)
            if "id" in msg and "method" not in msg:
                fut = self._pending.pop(msg["id"], None)
                if fut is not None and not fut.done():
                    fut.set_result(msg)
            elif msg.get("method") == "session/update":
                self.updates.append({"t": round(time.monotonic() - self.t0, 3), **msg["params"]})
            elif "id" in msg and "method" in msg:
                if msg["method"] == "session/request_permission":
                    self.permission_requests.append({"t": round(time.monotonic() - self.t0, 3), **msg["params"]})
                    if self.hold_permissions:
                        self.held_ids.append(msg["id"])
                        continue
                    outcome = self.policy(msg["params"]) or {"outcome": "cancelled"}
                    await self.send({"jsonrpc": "2.0", "id": msg["id"], "result": {"outcome": outcome}})
                else:
                    await self.send({"jsonrpc": "2.0", "id": msg["id"],
                                     "error": {"code": -32601, "message": "not supported"}})

    async def stop(self) -> str:
        """Terminate the child; returns the tail of its stderr."""
        err = ""
        if self.proc is not None:
            if self.proc.returncode is None:
                self.proc.terminate()
                try:
                    await asyncio.wait_for(self.proc.wait(), 10)
                except asyncio.TimeoutError:
                    self.proc.kill()
                    await self.proc.wait()
            if self.proc.stderr is not None:
                err = (await self.proc.stderr.read()).decode(errors="replace")[-1500:]
        if self._reader is not None:
            self._reader.cancel()
        return err

    # -------------------------------------------------------------- protocol helpers
    async def initialize(self) -> Json:
        r = await self.request("initialize", {
            "protocolVersion": 1,
            "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False},
        })
        return r.get("result", r)  # type: ignore[no-any-return]

    async def new_session(self, cwd: Path | None = None, mcp: list[Json] | None = None) -> Json:
        r = await self.request("session/new", {"cwd": str(cwd or self.cwd), "mcpServers": mcp or []})
        out: Json = r.get("result", r)
        # CAPME_KIRO_TEST_MODEL: cheap model for the `kiro` tests. Set through the session's
        # `model` config option, NOT `--model`: that flag is v2-only and changes the protocol.
        if model := os.environ.get("CAPME_KIRO_TEST_MODEL"):
            await self.request("session/set_config_option",
                               {"sessionId": out["sessionId"], "configId": "model", "value": model})
        return out

    async def prompt(self, sid: str, text: str, timeout: float = 180) -> Json:
        """One turn. Returns the response plus the update and permission slices of this turn."""
        u0, p0, start = len(self.updates), len(self.permission_requests), time.monotonic()
        resp = await self.request("session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": text}]},
                                  timeout=timeout)
        return {
            "total_s": round(time.monotonic() - start, 2),
            "response": resp.get("result", resp.get("error")),
            "updates": self.updates[u0:],
            "permissions": self.permission_requests[p0:],
        }


# ---------------------------------------------------------------- summarising
def tool_calls(updates: list[Json]) -> list[Json]:
    """Compact view of the tool_call / tool_call_update messages in ``updates``."""
    out: list[Json] = []
    for u in updates:
        upd = u.get("update", {})
        kind = upd.get("sessionUpdate")
        if kind in ("tool_call", "tool_call_update"):
            out.append({
                "sessionUpdate": kind, "toolCallId": upd.get("toolCallId"), "title": upd.get("title"),
                "kind": upd.get("kind"), "status": upd.get("status"), "rawInput": upd.get("rawInput"),
                "rawOutput": upd.get("rawOutput"), "content": upd.get("content"),
                "locations": upd.get("locations"), "_meta": upd.get("_meta"),
            })
    return out


def update_kinds(updates: list[Json]) -> dict[str, int]:
    kinds: dict[str, int] = {}
    for u in updates:
        k = str(u.get("update", {}).get("sessionUpdate", "?"))
        kinds[k] = kinds.get(k, 0) + 1
    return kinds


def agent_text(updates: list[Json]) -> str:
    return "".join(
        str(u["update"].get("content", {}).get("text", ""))
        for u in updates if u.get("update", {}).get("sessionUpdate") == "agent_message_chunk"
    )


def meta_keys(updates: list[Json]) -> dict[str, list[str]]:
    """``{sessionUpdate kind: sorted _meta key paths}`` to see what marks replayed updates."""
    seen: dict[str, set[str]] = {}

    def walk(prefix: str, obj: Any, acc: set[str]) -> None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                walk(f"{prefix}.{k}" if prefix else k, v, acc)
        else:
            acc.add(prefix)

    for u in updates:
        kind = str(u.get("update", {}).get("sessionUpdate", "?"))
        acc = seen.setdefault(kind, set())
        for holder in (u.get("_meta"), u.get("update", {}).get("_meta")):
            if holder:
                walk("_meta", holder, acc)
    return {k: sorted(v) for k, v in seen.items()}


# ---------------------------------------------------------------- scenarios
ACP = ["kiro-cli", "acp"]


async def _with_client(
    argv: list[str], repo: Path, body: Callable[[AcpClient], Awaitable[Json]],
    policy: PermissionPolicy = reject_policy,
) -> Json:
    c = AcpClient(argv, repo, policy)
    out: Json = {"argv": argv}
    await c.start()
    try:
        out.update(await body(c))
    except Exception as exc:  # noqa: BLE001 - a probe records its own failure
        out["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        out["stderr_tail"] = await c.stop()
    out["_log"] = c.log
    return out


async def scenario_handshake(repo: Path, argv: list[str] | None = None) -> Json:
    """initialize + session/new; engine identity, modes, config options."""
    async def body(c: AcpClient) -> Json:
        t = time.monotonic()
        init = await c.initialize()
        init_s = round(time.monotonic() - t, 2)
        sess = await c.new_session()
        return {"initialize_s": init_s, "initialize": init, "session_new": sess}
    return await _with_client(argv or ACP, repo, body)


async def scenario_modes(repo: Path) -> Json:
    """Which of session/set_mode and session/set_config_option sets the mode, and what each reports."""
    def cur(resp: Json) -> Any:
        opts = (resp.get("result") or {}).get("configOptions") or []
        return next((o.get("currentValue") for o in opts if o.get("id") == "mode"), None)

    def brief(updates: list[Json]) -> list[Json]:
        out: list[Json] = []
        for u in updates:
            upd = u.get("update", {})
            k = upd.get("sessionUpdate")
            item: Json = {"kind": k}
            if k == "current_mode_update":
                item["currentModeId"] = upd.get("currentModeId")
            if k == "config_option_update":
                item["mode"] = next((o.get("currentValue") for o in upd.get("configOptions", []) if o.get("id") == "mode"), None)
            out.append(item)
        return out

    async def body(c: AcpClient) -> Json:
        await c.initialize()
        sess = await c.new_session()
        sid = sess["sessionId"]
        res: Json = {"current_before": (sess.get("modes") or {}).get("currentModeId")}
        u0 = len(c.updates)
        r = await c.request("session/set_mode", {"sessionId": sid, "modeId": "spec"})
        await asyncio.sleep(1.5)
        res["set_mode_spec"] = {"response": r.get("result", r.get("error")), "updates": brief(c.updates[u0:])}
        u0 = len(c.updates)
        r = await c.request("session/set_config_option", {"sessionId": sid, "configId": "mode", "value": "plan"})
        await asyncio.sleep(1.5)
        res["set_config_plan"] = {"currentValue": cur(r), "error": r.get("error"), "updates": brief(c.updates[u0:])}
        u0 = len(c.updates)
        r = await c.request("session/set_config_option", {"sessionId": sid, "configId": "mode", "value": "no-such-mode"})
        await asyncio.sleep(1.0)
        res["set_config_bogus"] = {"currentValue": cur(r), "error": r.get("error"), "updates": brief(c.updates[u0:])}
        r = await c.request("session/set_mode", {"sessionId": sid, "modeId": "no-such-mode"})
        res["set_mode_bogus"] = r.get("result", r.get("error"))
        r = await c.request("session/set_config_option", {"sessionId": sid, "configId": "mode", "value": "vibe"})
        res["set_config_back_to_vibe"] = cur(r)
        return res
    return await _with_client(ACP, repo, body)


async def scenario_tools(repo: Path) -> Json:
    """rawInput shapes and permission behaviour for execute, delete, move, fetch (all rejected)."""
    prompts = {
        "execute": "Run the shell command `echo probe-ok` and show its output. Use the shell tool.",
        "delete": "Delete the file x.txt in this directory.",
        "move": "Move the file a.txt to b.txt.",
        "fetch": "Fetch https://example.com with your web fetch tool and tell me the page title.",
        "write": "Create a file named hello.txt containing the word hi.",
    }

    async def body(c: AcpClient) -> Json:
        await c.initialize()
        sid = (await c.new_session())["sessionId"]
        turns: Json = {}
        for name, text in prompts.items():
            t = await c.prompt(sid, text)
            turns[name] = {
                "total_s": t["total_s"], "stop": t["response"], "tool_calls": tool_calls(t["updates"]),
                "permission_requests": t["permissions"], "update_kinds": update_kinds(t["updates"]),
                "agent_text": agent_text(t["updates"])[:300],
            }
        return {"turns": turns, "files_after": sorted(p.name for p in repo.iterdir() if p.is_file())}
    return await _with_client(ACP, repo, body)


async def scenario_cancel(repo: Path) -> Json:
    """session/cancel while running, and while a permission request is pending."""
    async def body(c: AcpClient) -> Json:
        await c.initialize()
        sid = (await c.new_session())["sessionId"]
        res: Json = {}
        # (1) cancel a running turn that is streaming text
        task = asyncio.create_task(c.prompt(
            sid, "Write the numbers from 1 to 300, one per line, with a short sentence after each. Do not use tools.",
            timeout=90))
        for _ in range(200):
            await asyncio.sleep(0.1)
            if any(u.get("update", {}).get("sessionUpdate") == "agent_message_chunk" for u in c.updates):
                break
        t_cancel = time.monotonic()
        await c.notify("session/cancel", {"sessionId": sid})
        turn = await task
        res["running"] = {"stop": turn["response"], "secs_to_stop": round(time.monotonic() - t_cancel, 2),
                          "update_kinds": update_kinds(turn["updates"])}
        # (2) cancel while a permission request is pending and unanswered
        c.hold_permissions = True
        n_perm = len(c.permission_requests)
        task2 = asyncio.create_task(c.prompt(sid, "Create a file named pending.txt containing the word wait.", timeout=90))
        for _ in range(300):
            await asyncio.sleep(0.1)
            if len(c.permission_requests) > n_perm:
                break
        res["permission_pending"] = len(c.permission_requests) > n_perm
        t_cancel = time.monotonic()
        await c.notify("session/cancel", {"sessionId": sid})
        try:
            turn2 = await asyncio.wait_for(asyncio.shield(task2), 20)
            res["pending"] = {"stop": turn2["response"], "secs_to_stop": round(time.monotonic() - t_cancel, 2),
                              "answered_permission": False}
        except asyncio.TimeoutError:
            res["pending"] = {"stop": "NO RESPONSE within 20 s of cancel (permission unanswered)"}
            # then answer the held request with `cancelled`, as the ACP spec asks of a client
            for rid in c.held_ids:
                await c.send({"jsonrpc": "2.0", "id": rid, "result": {"outcome": {"outcome": "cancelled"}}})
            c.held_ids.clear()
            turn2 = await asyncio.wait_for(task2, 30)
            res["pending"]["after_cancelled_outcome"] = {
                "stop": turn2["response"], "secs": round(time.monotonic() - t_cancel, 2)}
        res["pending_txt_exists"] = (repo / "pending.txt").exists()
        c.hold_permissions = False
        # (3) the session still works after a cancel
        after = await c.prompt(sid, "Reply with exactly the word: alive. Do not use tools.", timeout=60)
        res["after_cancel_text"] = agent_text(after["updates"])[:80]
        return res
    return await _with_client(ACP, repo, body)


async def scenario_load(repo: Path) -> Json:
    """session/load: how replayed history is marked, and that a later prompt keeps context."""
    sid_holder: Json = {}

    async def first(c: AcpClient) -> Json:
        await c.initialize()
        sid = (await c.new_session())["sessionId"]
        sid_holder["sid"] = sid
        t1 = await c.prompt(sid, "Remember this code word: pineapple. Reply with exactly the word: noted. No tools.")
        t2 = await c.prompt(sid, "Create a file named load.txt containing the word hi.")  # rejected: a tool call in history
        return {"sid": sid, "turn1_text": agent_text(t1["updates"]), "turn2_tool_calls": len(tool_calls(t2["updates"])),
                "first_update_kinds": update_kinds(t1["updates"]) | {}}
    out1 = await _with_client(ACP, repo, first)
    out: Json = {"first_run": {k: v for k, v in out1.items() if k != "_log"}}
    sid = sid_holder.get("sid")
    if not sid:
        return out

    async def second(c: AcpClient) -> Json:
        init = await c.initialize()
        out_l: Json = {"load_session_cap": init.get("agentCapabilities", {}).get("loadSession")}
        u0 = len(c.updates)
        t = time.monotonic()
        loaded = await c.request("session/load", {"sessionId": sid, "cwd": str(repo), "mcpServers": []})
        out_l["load_secs"] = round(time.monotonic() - t, 2)
        out_l["load_response_keys"] = sorted(loaded.get("result", loaded)) if isinstance(loaded.get("result", loaded), dict) else loaded
        await asyncio.sleep(1.0)
        replay = c.updates[u0:]
        out_l["replay_update_kinds"] = update_kinds(replay)
        out_l["replay_meta_keys"] = meta_keys(replay)
        resp_t = next((e["t"] for e in c.log if e["dir"] == "in" and e["msg"].get("id") == loaded.get("id")
                       and "method" not in e["msg"]), None)
        out_l["replay_updates_after_load_response"] = sum(1 for u in replay if resp_t is not None and u["t"] > resp_t)
        marked = [bool(((u.get("update", {}).get("_meta") or {}).get("kiro") or {}).get("replay")) for u in replay]
        out_l["replay_marked_count"] = sum(marked)
        out_l["replay_unmarked_kinds"] = sorted({
            str(u.get("update", {}).get("sessionUpdate")) for u, m in zip(replay, marked) if not m})
        out_l["replay_sample"] = [u.get("update") for u in replay[:6]]
        live = await c.prompt(sid, "What was the code word I asked you to remember? Reply with the word only. No tools.", timeout=90)
        out_l["live_text"] = agent_text(live["updates"])[:80]
        live_marked = [bool(((u.get("update", {}).get("_meta") or {}).get("kiro") or {}).get("replay"))
                       for u in live["updates"]]
        out_l["live_updates"] = len(live_marked)
        out_l["live_marked_replay"] = sum(live_marked)
        return out_l
    out2 = await _with_client(ACP, repo, second)
    out["second_run"] = {k: v for k, v in out2.items() if k != "_log"}
    out["_log"] = out2.get("_log", [])
    return out


MCP_SERVER_SRC = '''
from mcp.server.fastmcp import FastMCP
mcp = FastMCP("probe")

@mcp.tool()
def probe_echo(text: str) -> str:
    """Echo the text back with a marker. Harmless; used to probe MCP wiring."""
    return "PROBE-MARKER:" + text

if __name__ == "__main__":
    mcp.run()
'''


def write_mcp_server(dest: Path) -> Json:
    dest.mkdir(parents=True, exist_ok=True)
    script = dest / "probe_mcp.py"
    script.write_text(MCP_SERVER_SRC)
    return {"name": "probe", "command": sys.executable, "args": [str(script)], "env": []}


async def scenario_mcp(repo: Path, server: Json, argv: list[str] | None = None, allow: bool = True) -> Json:
    """A stdio MCP server in session/new: tool naming, permission, and output in tool_call_update."""
    async def body(c: AcpClient) -> Json:
        await c.initialize()
        sess = await c.new_session(mcp=[server])
        sid = sess["sessionId"]
        await asyncio.sleep(2.0)  # let the server start and register
        t = await c.prompt(sid, "Call the MCP tool probe_echo with text 'abc' and tell me exactly what it returned.", timeout=120)
        return {
            "session_new_keys": sorted(sess), "tool_calls": tool_calls(t["updates"]),
            "permission_requests": t["permissions"], "stop": t["response"],
            "agent_text": agent_text(t["updates"])[:300], "update_kinds": update_kinds(t["updates"]),
            "marker_in_tool_updates": any("PROBE-MARKER" in json.dumps(tc) for tc in tool_calls(t["updates"])),
        }
    return await _with_client(argv or ACP, repo, body, policy=allow_once_policy if allow else reject_policy)


async def scenario_trust(repo: Path, trust_arg: str, prompt: str, server: Json | None = None) -> Json:
    """Launch with ``--trust-tools=<trust_arg>`` and see whether the prompted tool asks permission."""
    argv = [*ACP, f"--trust-tools={trust_arg}"]

    async def body(c: AcpClient) -> Json:
        init = await c.initialize()
        sess = await c.new_session(mcp=[server] if server else None)
        if server:
            await asyncio.sleep(2.0)
        t = await c.prompt(c_sid(sess), prompt, timeout=120)
        return {
            "agentInfo": init.get("agentInfo"), "tool_calls": tool_calls(t["updates"]),
            "permission_requests": len(t["permissions"]),
            "permission_resources": [(p.get("toolCall") or {}).get("title") for p in t["permissions"]],
            "agent_text": agent_text(t["updates"])[:200], "stop": t["response"],
        }
    return await _with_client(argv, repo, body, policy=reject_policy)


def c_sid(sess: Json) -> str:
    return str(sess["sessionId"])


async def scenario_scope(repo: Path) -> Json:
    """Does `systemd-run --user --scope` keep the stdio pipes? Same handshake and one prompt."""
    argv = ["systemd-run", "--user", "--scope", "-q", "-p", "MemoryMax=4G", "-p", "MemorySwapMax=0", *ACP]

    async def body(c: AcpClient) -> Json:
        init = await c.initialize()
        sess = await c.new_session()
        t = await c.prompt(sess["sessionId"], "Reply with exactly the word: ready. Do not use tools.", timeout=90)
        pid = c.proc.pid if c.proc else None
        cg = ""
        if pid:
            try:
                cg = Path(f"/proc/{pid}/cgroup").read_text().strip()
            except OSError:
                cg = ""
        return {"initialize_ok": "protocolVersion" in init, "text": agent_text(t["updates"]),
                "wrapper_pid_cgroup": cg}
    return await _with_client(argv, repo, body)


SCENARIOS = ("handshake", "modes", "tools", "cancel", "load", "scope")


def main() -> None:
    name = sys.argv[1]
    scratch = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(os.environ.get("KIROCREW_SCRATCH", "/tmp")) / "acp-probe"
    if scratch.exists():
        shutil.rmtree(scratch)
    repo = make_repo(scratch / "repo")
    if name == "mcp":
        result = asyncio.run(scenario_mcp(repo, write_mcp_server(scratch / "mcp")))
    elif name == "trust":  # trust <--trust-tools value> read|mcp
        kind = sys.argv[4] if len(sys.argv) > 4 else "mcp"
        server = write_mcp_server(scratch / "mcp") if kind == "mcp" else None
        text = ("Call the MCP tool probe_echo with text 'abc' and tell me what it returned." if kind == "mcp"
                else "Read the file README.md with your file read tool and tell me its first line.")
        result = asyncio.run(scenario_trust(repo, sys.argv[3], text, server))
    else:
        result = asyncio.run(globals()[f"scenario_{name}"](repo))
    result.pop("_log", None)
    print(json.dumps(result, indent=1, default=str))


if __name__ == "__main__":
    main()
