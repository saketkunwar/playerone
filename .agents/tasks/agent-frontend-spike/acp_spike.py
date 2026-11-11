"""ACP spike: drive `kiro-cli acp` over stdio JSON-RPC and record what it sends.

Run from a scratch directory. Prints a JSON summary; writes the raw message log next to it.
Turn 1: a text-only prompt (latency to first chunk, chunk shape).
Turn 2: a prompt that needs a file write (permission request shape); the client rejects it.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

LOG: list[dict] = []
T0 = time.monotonic()


def stamp(direction: str, msg: dict) -> None:
    LOG.append({"t": round(time.monotonic() - T0, 3), "dir": direction, "msg": msg})


class Client:
    def __init__(self, proc: asyncio.subprocess.Process) -> None:
        self.proc = proc
        self.next_id = 1
        self.pending: dict[int, asyncio.Future] = {}
        self.updates: list[dict] = []
        self.permission_requests: list[dict] = []

    async def send(self, obj: dict) -> None:
        stamp("out", obj)
        assert self.proc.stdin
        self.proc.stdin.write((json.dumps(obj) + "\n").encode())
        await self.proc.stdin.drain()

    async def request(self, method: str, params: dict, timeout: float = 180) -> dict:
        rid = self.next_id
        self.next_id += 1
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self.pending[rid] = fut
        await self.send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        return await asyncio.wait_for(fut, timeout)

    async def reader(self) -> None:
        assert self.proc.stdout
        while line := await self.proc.stdout.readline():
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                stamp("in-nonjson", {"raw": line.decode(errors="replace")[:500]})
                continue
            stamp("in", msg)
            if "id" in msg and "method" not in msg:
                fut = self.pending.pop(msg["id"], None)
                if fut and not fut.done():
                    fut.set_result(msg)
            elif msg.get("method") == "session/update":
                self.updates.append(msg["params"])
            elif "id" in msg and "method" in msg:
                if msg["method"] == "session/request_permission":
                    self.permission_requests.append(msg["params"])
                    opts = msg["params"].get("options", [])
                    reject = next((o for o in opts if "reject" in o.get("kind", "")), None)
                    outcome = (
                        {"outcome": "selected", "optionId": reject["optionId"]}
                        if reject
                        else {"outcome": "cancelled"}
                    )
                    await self.send({"jsonrpc": "2.0", "id": msg["id"], "result": {"outcome": outcome}})
                else:
                    await self.send(
                        {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": "not supported"}}
                    )


async def turn(c: Client, sid: str, text: str) -> dict:
    start = time.monotonic()
    n_before = len(c.updates)
    resp = await c.request(
        "session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": text}]}, timeout=300
    )
    first = next(
        (e["t"] for e in LOG if e["dir"] == "in" and e["msg"].get("method") == "session/update"
         and e["t"] >= start - T0),
        None,
    )
    kinds: dict[str, int] = {}
    for u in c.updates[n_before:]:
        k = u.get("update", {}).get("sessionUpdate", "?")
        kinds[k] = kinds.get(k, 0) + 1
    return {
        "total_s": round(time.monotonic() - start, 2),
        "first_update_s": round(first - (start - T0), 2) if first is not None else None,
        "update_kinds": kinds,
        "stop": resp.get("result", resp.get("error")),
    }


async def main(scratch: Path) -> None:
    proc = await asyncio.create_subprocess_exec(
        "kiro-cli", "acp", cwd=scratch,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    c = Client(proc)
    rd = asyncio.create_task(c.reader())
    out: dict = {}
    try:
        t = time.monotonic()
        init = await c.request("initialize", {
            "protocolVersion": 1,
            "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False},
        })
        out["initialize_s"] = round(time.monotonic() - t, 2)
        out["initialize"] = init.get("result", init.get("error"))
        t = time.monotonic()
        new = await c.request("session/new", {"cwd": str(scratch), "mcpServers": []})
        out["session_new_s"] = round(time.monotonic() - t, 2)
        res = new.get("result", {})
        out["session_new_keys"] = sorted(res) if isinstance(res, dict) else new
        sid = res["sessionId"]
        out["turn1"] = await turn(c, sid, "Reply with exactly the word: ready. Do not use any tools.")
        out["turn2"] = await turn(c, sid, "Create a file named hello.txt containing the word hi.")
        out["permission_requests"] = c.permission_requests
        out["hello_exists_after_reject"] = (scratch / "hello.txt").exists()
    finally:
        proc.terminate()
        try:
            await asyncio.wait_for(proc.wait(), 10)
        except asyncio.TimeoutError:
            proc.kill()
        rd.cancel()
        err = (await proc.stderr.read()).decode(errors="replace") if proc.stderr else ""
        out["stderr_tail"] = err[-1500:]
        Path(sys.argv[2]).write_text(json.dumps(LOG, indent=1))
        print(json.dumps(out, indent=1)[:12000])


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1])))
