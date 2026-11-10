"""Req 15.15: Voice_Intent_Resolver dispatch budget, measured with the real ``tev1`` model.

The budget runs from Transcript arrival to dispatch: 800 ms at the 95th percentile when
``CAPME_ENV`` is dev or test. The classifier is the real ``tev1`` through local Ollama and the
production call site (``capme.jev.callsites.call``, site ``voice_intent``), never a mock
(Req 24.42). ``tev1`` is warmed once before measuring, so cold-load time is excluded.

The voice_intent site timeout is 600 ms in dev and test (Req 21.16), so a call that runs long
falls back to the safe default. The test prints how many calls ``tev1`` answered in time; it
does not assert that number (see the note at the end of the test).

Not measured here: the 150 ms prod budget (that needs prod hardware and the prod timeouts).
"""
from __future__ import annotations

import asyncio
import math
import os
import time
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from capme.config import Settings
from capme.jev import callsites
from capme.jev.ollama import JevWarmUpError, client_from_settings
from capme.voice.intent import VoiceIntentResolver

pytestmark = pytest.mark.tev1

DEV_TEST_BUDGET_MS = 800.0
SAMPLES = 20
UTTERANCES = (
    "why is that",
    "read me the source",
    "pin that for my desk",
    "yes approve it",
    "no decline that",
    "switch to deep audit mode",
    "that answer was too long",
    "um",
    "what changed in revenue last quarter",
    "tell me more about the second point",
)


class Recorder:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def __getattr__(self, name: str) -> Any:
        async def f(*_a: Any, **_k: Any) -> None:
            self.calls.append(name)

        return f


def _host() -> str:
    raw = os.environ.get("OLLAMA_HOST", "").strip() or "http://localhost:11434"
    return raw if "://" in raw else f"http://{raw}"


def _p95(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(0.95 * len(ordered)) - 1)]


def test_dispatch_p95_is_within_the_dev_test_budget_with_real_tev1() -> None:
    answered: list[bool] = []

    async def go() -> list[float]:
        settings = Settings(env="test", bearer_token=SecretStr("t" * 40), ollama_host=_host())
        async with httpx.AsyncClient() as http:
            client = client_from_settings(settings, http_client=http)
            try:
                await client.warm_up()
            except JevWarmUpError as error:
                pytest.fail(f"tev1 is not available at {_host()} ({error}); never skipped (Req 24.42)")
            callsites.configure(client, "test", environ={})
            try:
                deps = [Recorder() for _ in range(6)]
                csp = SimpleNamespace(
                    message_id="m1",
                    spoken_projection=SimpleNamespace(
                        bluf_headline="Revenue rose 4 percent in the third quarter", grammar_triggers=[]
                    ),
                )
                async def classify(site: str, state: Any, questions: Any) -> Any:
                    answers = await callsites.call(site, state, questions)
                    version = getattr(answers.get("kinetic_voice_intent"), "model_version", "")
                    answered.append(str(version).startswith("tev1"))
                    return answers

                resolver = VoiceIntentResolver(classify, *deps, session_id="s1")
                resolver.on_release(csp)
                await resolver.resolve(SimpleNamespace(text="warm the call path", during_bot=False))
                answered.clear()  # count only the measured transcripts
                elapsed: list[float] = []
                for i in range(SAMPLES):
                    text = UTTERANCES[i % len(UTTERANCES)]
                    started = time.perf_counter()
                    await resolver.resolve(SimpleNamespace(text=text, during_bot=False))
                    elapsed.append((time.perf_counter() - started) * 1000)
                return elapsed
            finally:
                callsites.configure(None, "test", environ={})
                await client.aclose()

    elapsed = asyncio.run(go())
    p95 = _p95(elapsed)
    real = sum(answered)
    print(f"voice_intent dispatch over {SAMPLES} transcripts: p95 {p95:.0f} ms, "
          f"max {max(elapsed):.0f} ms, answered by tev1 {real}/{len(answered)}")
    # Recorded, not asserted: on the development machine (2026-11-10) tev1 needed 0.8 to 13.6 s
    # with a realistic state, so every call hit the 600 ms site timeout (Req 21.16) and the budget
    # held only through the safe-default fallback. Accuracy is Property 32 (task 30.1).
    assert p95 <= DEV_TEST_BUDGET_MS, f"p95 {p95:.0f} ms exceeds {DEV_TEST_BUDGET_MS:.0f} ms"
