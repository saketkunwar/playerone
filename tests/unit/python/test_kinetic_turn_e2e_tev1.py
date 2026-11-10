"""Task 21.3: Kinetic turn end to end with a scripted fake LLM_Provider and the real ``tev1`` model.

Covers: the draft earcon before validation (Req 2.6), a validation retry (Req 2.9), the headline
spoken once through ``say`` with the message id as key (Req 4.1), and intent dispatch from
spoken text classified by the real ``tev1`` (Req 15.1 to 15.4). ``tev1`` is warmed once before the
first classifier call and is never mocked (Req 24.42). The site timeout is raised for the test
through ``CAPME_JEV_TIMEOUT_VOICE_INTENT_MS``: on the development machine ``tev1`` needs more than
the 600 ms dev/test default (see the task 19 notes), so with the default every call would fall
back to the safe default and nothing would be dispatched.

Intent accuracy is tolerant (a majority of phrasings), like the other real-model tests.
"""
from __future__ import annotations

import json
import os
import re
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr
from starlette.testclient import TestClient

from capme.app import build_app
from capme.config import Settings
from capme.jev import callsites
from capme.jev.ollama import JevWarmUpError, client_from_settings
from capme.llm.provider import LLMRequest
from test_kinetic_voice_wiring_unit import TOKEN, FakeGateway, Phone, Rig  # noqa: I001

pytestmark = pytest.mark.tev1

UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
GOOD_HEADLINE = " ".join(["word"] * 14)  # inside the headline word range (Req 2)
PIN_PHRASES = ("pin that for my desk", "pin this for later at my desk", "save that for my desk please")
SITE_TIMEOUT_MS = "20000"


def _host() -> str:
    raw = os.environ.get("OLLAMA_HOST", "").strip() or "http://localhost:11434"
    return raw if "://" in raw else f"http://{raw}"


class ScriptedProvider:
    """Attempt 1 breaks the headline rule (too short); attempt 2 is valid. Both draft a cue first."""

    def __init__(self) -> None:
        self.calls = 0

    async def stream(self, req: LLMRequest) -> AsyncIterator[str]:
        self.calls += 1
        match = UUID_RE.search(req.system)
        assert match is not None
        headline = "Too short" if self.calls == 1 else GOOD_HEADLINE
        doc: dict[str, Any] = {
            "epistemic_summary": {"earcon_cue": "CHIME_VERIFIED", "dominant_derivation": "DIRECT_EXTRACTION",
                                  "has_unresolved_conflict": False},
            "spoken_projection": {"bluf_headline": headline, "voice_options_prompt": "", "grammar_triggers": []},
            "csp_version": "1.0.0", "message_id": match.group(0), "provenance_ledger": [], "audit_claims": [],
        }
        out = json.dumps(doc)
        yield out[:60]
        yield out[60:]

    async def complete_text(self, req: LLMRequest) -> str:
        return "plain"


class CountingLedger:
    def __init__(self, inner: Any) -> None:
        self.inner, self.created = inner, 0

    async def create(self, **kwargs: Any) -> Any:
        self.created += 1
        return await self.inner.create(**kwargs)


def test_kinetic_turn_with_retry_speech_and_real_tev1_intent_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def no_risk(_p: Any) -> None:
        return None

    monkeypatch.setattr("capme.csp.enrich.risk_answers", no_risk)
    provider = ScriptedProvider()
    parts = build_app(Settings(env="test", bearer_token=SecretStr(TOKEN), ollama_host=_host()),
                      l3_path=tmp_path / "l3.db", tick_interval_s=None,
                      provider=provider,  # type: ignore[arg-type]
                      static_dir=tmp_path / "nostatic")
    assert parts.voice is not None

    with TestClient(parts.asgi) as client, client.websocket_connect(
        f"/ws?client_id={uuid4()}&client_type=android", subprotocols=[f"capme.bearer.{TOKEN}"]
    ) as ws:
        phone = Phone(ws)
        phone.until("mode.state")
        gw = FakeGateway()
        rig = Rig(parts, client, phone, gw)
        rig.call(parts.voice.shim.attach_voice, gw)

        holder: dict[str, Any] = {}

        async def warm() -> None:
            http = httpx.AsyncClient()
            real = client_from_settings(
                Settings(env="test", bearer_token=SecretStr("t" * 40), ollama_host=_host()), http_client=http
            )
            try:
                await real.warm_up()  # once, before the first classifier call
            except JevWarmUpError as error:
                await http.aclose()
                pytest.fail(f"tev1 is not available at {_host()} ({error}); never skipped (Req 24.42)", pytrace=False)
            callsites.configure(real, "test", environ={"CAPME_JEV_TIMEOUT_VOICE_INTENT_MS": SITE_TIMEOUT_MS})
            holder.update(client=real, http=http)

        async def cool() -> None:
            callsites.configure(None, "test", environ={})
            await holder["client"].aclose()
            await holder["http"].aclose()

        rig.call(warm)
        try:
            # --- the turn: draft earcon, retry, final CSP, one spoken headline
            phone.send("text.input", {"text": "how is revenue doing"})
            types: list[str] = []
            ready: dict[str, Any] = {}
            for _ in range(20):
                msg = json.loads(ws.receive_text())
                if msg["type"] != "ack":
                    phone.ws.send_text(
                        json.dumps({"v": 1, "id": str(uuid4()), "type": "ack", "ts": 1, "payload": {"id": msg["id"]}})
                    )
                types.append(msg["type"])
                if msg["type"] == "csp.ready":
                    ready = msg
                    break
            assert provider.calls == 2  # one retry after the invalid headline (Req 2.9)
            # a draft cue per attempt, then the verified cue, all before csp.ready (Req 2.6 to 2.8)
            assert types.count("earcon.cue") >= 2 and types.index("csp.ready") > max(
                i for i, t in enumerate(types) if t == "earcon.cue"
            )
            mid = ready["payload"]["message_id"]
            assert ready["payload"]["csp"]["spoken_projection"]["bluf_headline"] == GOOD_HEADLINE
            rig.wait(lambda: len(gw.said) >= 1, "headline not spoken")
            time.sleep(0.2)
            assert gw.said == [(GOOD_HEADLINE, mid)]  # said once, verbatim (Req 4.1, 4.2)

            # --- intent dispatch by the real tev1: a majority of pin phrasings creates a pin
            resolver = parts.voice.resolver
            assert resolver is not None
            counter = CountingLedger(resolver._ledger)  # noqa: SLF001
            resolver._ledger = counter  # noqa: SLF001
            for phrase in PIN_PHRASES:
                rig.transcript(phrase)
            assert counter.created >= 2, f"tev1 dispatched PIN_FOR_DESK for {counter.created} of {len(PIN_PHRASES)}"
            entries = rig.ledger()
            assert len(entries) == 1 and str(entries[0].defer_reason) == "USER_PIN" and str(entries[0].message_id) == mid
        finally:
            rig.call(cool)
