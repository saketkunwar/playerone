"""Probe the Muse Model API through the `anthropic` SDK (task 2.2; marker ``muse``).

Sends only the fixed prompt "Reply with exactly the word: ready." and never prints the key.
Key order as in design A19: MODEL_API_KEY, else providers.meta.api_key of the auth file
(the access_token field is never read).
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Any

import anthropic

BASE_URL = "https://api.meta.ai"
MODEL = os.environ.get("CAPME_MUSE_TEST_MODEL", "muse-spark-1.3-contributor")
PROMPT = "Reply with exactly the word: ready."


def load_key() -> str | None:
    if v := os.environ.get("MODEL_API_KEY"):
        return v
    p = Path(os.environ.get("CAPME_MUSE_AUTH_FILE", "~/.config/muse/auth.json")).expanduser()
    try:
        key = json.loads(p.read_text("utf-8")).get("providers", {}).get("meta", {}).get("api_key")
    except (OSError, ValueError):
        return None
    return key if isinstance(key, str) and key else None


def _client(key: str) -> anthropic.AsyncAnthropic:
    return anthropic.AsyncAnthropic(api_key=key, base_url=BASE_URL, max_retries=0, timeout=60)


async def stream_once(key: str) -> dict[str, Any]:
    t0 = time.monotonic()
    first: float | None = None
    text = ""
    async with _client(key).messages.stream(
        model=MODEL, max_tokens=512, messages=[{"role": "user", "content": PROMPT}]
    ) as stream:
        async for chunk in stream.text_stream:
            if first is None:
                first = time.monotonic() - t0
            text += chunk
        final = await stream.get_final_message()
    return {
        "ttft_s": None if first is None else round(first, 3), "total_s": round(time.monotonic() - t0, 3),
        "text": text.strip(), "stop_reason": final.stop_reason, "model": final.model,
        "usage": {k: v for k, v in final.usage.model_dump().items() if isinstance(v, (int, type(None)))},
    }


async def complete_once(key: str) -> dict[str, Any]:
    t0 = time.monotonic()
    msg = await _client(key).messages.create(
        model=MODEL, max_tokens=512, messages=[{"role": "user", "content": PROMPT}])
    return {"total_s": round(time.monotonic() - t0, 3),
            "text": "".join(getattr(b, "text", "") for b in msg.content).strip(),
            "usage": {"input_tokens": msg.usage.input_tokens, "output_tokens": msg.usage.output_tokens}}


async def bad_key() -> dict[str, Any]:
    try:
        await _client("not-a-real-key-000").messages.create(
            model=MODEL, max_tokens=16, messages=[{"role": "user", "content": PROMPT}])
    except anthropic.APIStatusError as exc:
        return {"type": type(exc).__name__, "status": exc.status_code,
                "retry_after": exc.response.headers.get("retry-after")}
    except anthropic.APIError as exc:
        return {"type": type(exc).__name__}
    return {"type": "NO ERROR"}


async def main() -> dict[str, Any]:
    key = load_key()
    if key is None:
        return {"error": "no Muse key"}
    out: dict[str, Any] = {"base_url": BASE_URL, "model": MODEL}
    try:
        out["stream"] = await stream_once(key)
    except Exception as exc:  # noqa: BLE001 - recorded, then the fallback is tried
        out["stream_error"] = {"type": type(exc).__name__, "text": str(exc)[:200].replace(key, "<key>")}
    try:
        out["complete"] = await complete_once(key)
    except Exception as exc:  # noqa: BLE001
        out["complete_error"] = {"type": type(exc).__name__, "text": str(exc)[:200].replace(key, "<key>")}
    out["bad_key"] = await bad_key()
    return out


if __name__ == "__main__":
    print(json.dumps(asyncio.run(main()), indent=1))
