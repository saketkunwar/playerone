"""Probe the Policy_Profile facts of `kiro-cli acp` (task 18.1).

Not a test module: ``test_kiro_policy_facts.py`` (marker ``kiro``) calls the ``scenario_*`` functions.
Each scenario writes generated JSON profiles named ``capme-probe-<uuid>*`` to ``~/.kiro/agents/``
and ALWAYS deletes them afterwards. The ACP client is the one of ``kiro_acp_probe``. Permission
requests are rejected (nothing is ever approved), except in the timeout scenario, where they are
held unanswered.
"""
from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import kiro_acp_probe as base

Json = dict[str, Any]
AGENTS_DIR = Path.home() / ".kiro" / "agents"


def profile(name: str, rules: list[Json]) -> Json:
    """A Policy_Profile in the shape design A25 describes."""
    return {
        "name": name,
        "description": "CAPME task 18.1 probe profile (generated, deleted after the test)",
        "tools": ["read", "write", "shell"],
        "mcpServers": {},
        "includeMcpJson": False,
        "prompt": "",
        "permissions": {"rules": rules},
    }


class Profiles:
    """Writes profile files and removes every one of them on exit."""

    def __init__(self) -> None:
        self.stem = f"capme-probe-{uuid.uuid4().hex[:12]}"
        self.paths: list[Path] = []

    def write(self, suffix: str, rules: list[Json]) -> str:
        name = f"{self.stem}{suffix}"
        AGENTS_DIR.mkdir(parents=True, exist_ok=True)
        path = AGENTS_DIR / f"{name}.json"
        path.write_text(json.dumps(profile(name, rules), indent=2))
        if path not in self.paths:
            self.paths.append(path)
        return name

    def __enter__(self) -> Profiles:
        return self

    def __exit__(self, *exc: object) -> None:
        for p in self.paths:
            p.unlink(missing_ok=True)


def leftover_probe_profiles() -> list[str]:
    return sorted(p.name for p in AGENTS_DIR.glob("capme-probe-*"))


def cap_of(req: Json) -> Any:
    return ((req.get("_meta") or {}).get("kiro") or {}).get("consent", {}).get("capability")


def turn_summary(turn: Json) -> Json:
    calls = base.tool_calls(turn["updates"])
    return {
        "stop": turn["response"],
        "permission_capabilities": [cap_of(p) for p in turn["permissions"]],
        "permission_paths": [json.dumps(p.get("toolCall", {}).get("rawInput", {}))[:200] for p in turn["permissions"]],
        "tool_calls": [{"kind": c.get("kind"), "title": c.get("title"), "has_rawInput": bool(c.get("rawInput")),
                        "rawInput_keys": sorted((c.get("rawInput") or {}).keys())} for c in calls],
        "text": base.agent_text(turn["updates"])[:200],
    }


def mode_value(resp: Json) -> Any:
    opts = (resp.get("result") or {}).get("configOptions") or []
    return next((o.get("currentValue") for o in opts if o.get("id") == "mode"), None)


async def select(c: base.AcpClient, sid: str, mode: str) -> Json:
    r = await c.request("session/set_config_option", {"sessionId": sid, "configId": "mode", "value": mode})
    return {"error": r.get("error"), "current": mode_value(r)}


def listed_modes(sess: Json) -> list[str]:
    return [m["id"] for m in (sess.get("modes") or {}).get("availableModes", [])]


async def _run(repo: Path, body: Callable[[base.AcpClient, Profiles], Awaitable[Json]],
               before: Callable[[Profiles], None] | None = None) -> Json:
    out: Json = {}
    with Profiles() as profiles:
        if before:
            before(profiles)
        out = await base._with_client(base.ACP, repo, lambda c: body(c, profiles))
    out["leftover_probe_profiles"] = leftover_probe_profiles()
    return out


WRITE = "Use the file write tool (not the shell) to create the file {path} containing the word hello. Then say done."


async def scenario_profile_rules(repo: Path) -> Json:
    """Listed as a mode, applied, allow+exclude on fs_write, allowed events, relative/absolute anchoring."""
    outside = repo.parent / "outside"
    outside.mkdir(exist_ok=True)
    names: Json = {}

    def before(p: Profiles) -> None:
        names["main"] = p.write("", [
            {"capability": "fs_write", "match": [f"{repo}/**"], "exclude": [f"{repo}/secret/**"], "effect": "allow"},
            {"capability": "shell", "match": ["echo *"], "effect": "allow"},
        ])
        names["rel"] = p.write("-rel", [
            {"capability": "fs_write", "match": ["rel/**"], "effect": "allow"},
        ])

    async def body(c: base.AcpClient, p: Profiles) -> Json:
        await c.initialize()
        sess = await c.new_session()
        sid = sess["sessionId"]
        res: Json = {"listed": {k: v in listed_modes(sess) for k, v in names.items()}, "names": names}
        res["applied"] = await select(c, sid, names["main"])
        t = await c.prompt(sid, WRITE.format(path=f"{repo}/ok/a.txt"), timeout=120)
        res["allowed_write"] = {**turn_summary(t), "exists": (repo / "ok" / "a.txt").exists()}
        t = await c.prompt(sid, WRITE.format(path=f"{repo}/secret/b.txt"), timeout=120)
        res["excluded_write"] = {**turn_summary(t), "exists": (repo / "secret" / "b.txt").exists()}
        t = await c.prompt(sid, "Run the shell command `echo probe-allowed` using the shell tool.", timeout=120)
        res["allowed_shell"] = turn_summary(t)
        # relative glob: allow `rel/**` only
        res["applied_rel"] = await select(c, sid, names["rel"])
        t = await c.prompt(sid, WRITE.format(path=f"{repo}/rel/c.txt"), timeout=120)
        res["rel_inside_cwd"] = {**turn_summary(t), "exists": (repo / "rel" / "c.txt").exists()}
        t = await c.prompt(sid, WRITE.format(path=f"{outside}/rel/d.txt"), timeout=120)
        res["rel_outside_cwd"] = {**turn_summary(t), "exists": (outside / "rel" / "d.txt").exists()}
        t = await c.prompt(sid, WRITE.format(path=f"{repo}/other/e.txt"), timeout=120)
        res["rel_control_nonmatching"] = {**turn_summary(t), "exists": (repo / "other" / "e.txt").exists()}
        return res

    return await _run(repo, body, before)


async def scenario_reread(repo: Path) -> Json:
    """Is a changed profile re-read when the mode is re-selected in a running session?"""
    cmd = "Run the shell command `echo {tag}` using the shell tool."
    allow = {"capability": "shell", "match": ["echo *"], "effect": "allow"}
    rules_v1 = [allow]
    # v2 drops the shell allow rule: an echo now matches no rule and must arrive as a permission request
    rules_v2 = [{"capability": "fs_write", "match": [f"{repo}/**"], "effect": "allow"}]
    holder: Json = {}

    def before(p: Profiles) -> None:
        holder["name"] = p.write("-rr", rules_v1)

    async def body(c: base.AcpClient, p: Profiles) -> Json:
        await c.initialize()
        sess = await c.new_session()
        sid = sess["sessionId"]
        name = holder["name"]
        res: Json = {"listed": name in listed_modes(sess), "applied": await select(c, sid, name)}
        res["v1_echo"] = turn_summary(await c.prompt(sid, cmd.format(tag="v1"), timeout=120))
        p.write("-rr", rules_v2)  # same file name, new content
        res["v2_no_reselect"] = turn_summary(await c.prompt(sid, cmd.format(tag="v2a"), timeout=120))
        res["reselect_same_value"] = await select(c, sid, name)
        res["v2_after_same_value_reselect"] = turn_summary(await c.prompt(sid, cmd.format(tag="v2b"), timeout=120))
        res["to_vibe"] = await select(c, sid, "vibe")
        res["back"] = await select(c, sid, name)
        res["v2_after_vibe_roundtrip"] = turn_summary(await c.prompt(sid, cmd.format(tag="v2c"), timeout=120))
        return res

    return await _run(repo, body, before)


async def scenario_effect_ask(repo: Path) -> Json:
    """Does `effect: ask` exist: allow `<root>/**` plus ask `<root>/asked/**`."""
    holder: Json = {}

    def before(p: Profiles) -> None:
        holder["name"] = p.write("-ask", [
            {"capability": "fs_write", "match": [f"{repo}/**"], "effect": "allow"},
            {"capability": "fs_write", "match": [f"{repo}/asked/**"], "effect": "ask"},
        ])

    async def body(c: base.AcpClient, p: Profiles) -> Json:
        await c.initialize()
        sess = await c.new_session()
        sid = sess["sessionId"]
        name = holder["name"]
        res: Json = {"listed": name in listed_modes(sess)}
        if not res["listed"]:
            return res
        res["applied"] = await select(c, sid, name)
        t = await c.prompt(sid, WRITE.format(path=f"{repo}/asked/c.txt"), timeout=120)
        res["asked_path"] = {**turn_summary(t), "exists": (repo / "asked" / "c.txt").exists()}
        t = await c.prompt(sid, WRITE.format(path=f"{repo}/plain/d.txt"), timeout=120)
        res["plain_path"] = {**turn_summary(t), "exists": (repo / "plain" / "d.txt").exists()}
        return res

    return await _run(repo, body, before)


async def scenario_permission_timeout(repo: Path, wait_s: float) -> Json:
    """Hold one session/request_permission unanswered for up to ``wait_s`` seconds."""
    async def body(c: base.AcpClient, p: Profiles) -> Json:
        await c.initialize()
        sid = (await c.new_session())["sessionId"]
        c.hold_permissions = True
        task = asyncio.create_task(c.prompt(sid, WRITE.format(path=f"{repo}/held.txt"), timeout=wait_s + 600))
        for _ in range(600):
            await asyncio.sleep(0.1)
            if c.permission_requests:
                break
        res: Json = {"request_arrived": bool(c.permission_requests), "wait_s": wait_s}
        t0 = time.monotonic()
        try:
            turn = await asyncio.wait_for(asyncio.shield(task), wait_s)
            res["ended_after_s"] = round(time.monotonic() - t0, 1)
            res["turn"] = turn_summary(turn)
        except asyncio.TimeoutError:
            res["ended_after_s"] = None
            res["still_waiting_after_s"] = round(time.monotonic() - t0, 1)
            c.hold_permissions = False
            await c.notify("session/cancel", {"sessionId": sid})
            try:
                await asyncio.wait_for(task, 60)
            except Exception:  # noqa: BLE001
                pass
        res["file_exists"] = (repo / "held.txt").exists()
        res["inbound_cancel_or_timeout_messages"] = [
            m["msg"].get("method") or "response" for m in c.log
            if m["dir"] == "in" and m["msg"].get("method") not in (None, "session/update", "session/request_permission")]
        return res

    return await _run(repo, body)


def wait_seconds() -> float:
    return float(os.environ.get("CAPME_KIRO_PERMISSION_WAIT_S", "650"))
