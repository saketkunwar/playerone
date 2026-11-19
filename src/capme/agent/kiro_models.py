"""The models kiro-cli offers, with their effort levels (read from ACP, never hard-coded).

``GET /api/agent/models`` starts a short-lived ``kiro-cli acp`` process, opens a session in a temporary
folder, sets any model once so that kiro advertises the model list, and reads each model's
``_meta.kiro`` entry (credits multiplier, effort levels, default effort). The answer is cached for ten
minutes. Nothing here sends a prompt, so it spends no credits.

``DEFAULT_KIRO_MODEL`` and ``DEFAULT_KIRO_EFFORT`` are the defaults of a new Project. ``qwen3-coder-next``
has no effort setting in kiro-cli 3.4.0 (``hasEffort`` false), so its effort is not sent.
"""

from __future__ import annotations

import asyncio
import json
import tempfile
import time
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, HTTPException

DEFAULT_KIRO_MODEL = "qwen3-coder-next"
DEFAULT_KIRO_EFFORT = "medium"
CACHE_S = 600.0
PROBE_TIMEOUT_S = 40.0


def parse_models(config_options: object) -> list[dict[str, Any]]:
    """The ``model`` option of a ``configOptions`` list as plain dicts; [] when absent."""
    if not isinstance(config_options, list):
        return []
    for option in config_options:
        if isinstance(option, dict) and option.get("id") == "model":
            out: list[dict[str, Any]] = []
            for m in option.get("options") or []:
                if not isinstance(m, dict) or not isinstance(m.get("value"), str):
                    continue
                meta = ((m.get("_meta") or {}).get("kiro") or {}) if isinstance(m.get("_meta"), dict) else {}
                levels = meta.get("effortLevels") if meta.get("hasEffort") else None
                out.append(
                    {
                        "id": m["value"],
                        "name": str(m.get("name") or m["value"]),
                        "credits": meta.get("rateMultiplier"),
                        "effort_levels": [str(x) for x in levels] if isinstance(levels, list) else [],
                        "default_effort": meta.get("defaultEffortLevel") if levels else None,
                    }
                )
            return out
    return []


async def probe_models(kiro_bin: str) -> list[dict[str, Any]]:
    with tempfile.TemporaryDirectory(prefix="capme-models-") as cwd:
        proc = await asyncio.create_subprocess_exec(
            kiro_bin, "acp", cwd=cwd,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )  # fmt: skip
        assert proc.stdin is not None and proc.stdout is not None
        stdout = proc.stdout

        async def call(i: int, method: str, params: dict[str, Any]) -> dict[str, Any]:
            proc.stdin.write((json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params}) + "\n").encode())  # type: ignore[union-attr]
            await proc.stdin.drain()  # type: ignore[union-attr]
            while True:
                line = await stdout.readline()
                if not line:
                    raise RuntimeError("kiro-cli closed")
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if isinstance(msg, dict) and msg.get("id") == i:
                    return msg

        try:
            async with asyncio.timeout(PROBE_TIMEOUT_S):
                await call(1, "initialize", {"protocolVersion": 1, "clientCapabilities": {}})
                new = await call(2, "session/new", {"cwd": cwd, "mcpServers": []})
                sid = new["result"]["sessionId"]
                models = parse_models(new["result"].get("configOptions"))
                if not models:
                    await asyncio.sleep(3)  # kiro advertises the model list a moment after the session opens
                    res = await call(3, "session/set_config_option", {"sessionId": sid, "configId": "model", "value": DEFAULT_KIRO_MODEL})
                    models = parse_models(res.get("result", {}).get("configOptions"))
                return models
        finally:
            if proc.returncode is None:
                proc.kill()
            await proc.wait()


def build_models_router(kiro_bin: Callable[[], str]) -> APIRouter:
    router = APIRouter()
    cache: dict[str, Any] = {"at": 0.0, "models": []}
    lock = asyncio.Lock()

    @router.get("/api/agent/models")
    async def models() -> dict[str, Any]:
        async with lock:
            if not cache["models"] or time.monotonic() - cache["at"] > CACHE_S:
                try:
                    found = await probe_models(kiro_bin())
                except (OSError, RuntimeError, TimeoutError, KeyError):
                    found = []
                if not found:
                    raise HTTPException(status_code=503, detail="AGENT_MODELS_UNAVAILABLE")
                cache.update(at=time.monotonic(), models=found)
        return {"default_model": DEFAULT_KIRO_MODEL, "default_effort": DEFAULT_KIRO_EFFORT, "models": cache["models"]}

    return router
