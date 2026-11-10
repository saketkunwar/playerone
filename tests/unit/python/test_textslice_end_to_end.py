"""Task 16.9: text.input -> CSP_Pipeline -> csp.ready, and the static Desktop_Client build.

The LLM is a fake provider (no network). The HTTPS test starts uvicorn in a thread with a
self-signed certificate generated in a temp dir by ``openssl`` (skipped if it is missing).
"""
from __future__ import annotations

import json
import re
import shutil
import socket
import subprocess
import threading
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from pydantic import SecretStr
from starlette.testclient import TestClient

from capme.app import build_app
from capme.bridge.envelope import PROTOCOL_VERSION, Envelope, envelope_to_json
from capme.config import Settings
from capme.llm.provider import LLMProviderError, LLMRequest

TOKEN = "textslice-test-token-" + "x" * 32
HEADLINE = " ".join(["word"] * 14)
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")


class FakeProvider:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.requests: list[LLMRequest] = []

    async def stream(self, req: LLMRequest) -> AsyncIterator[str]:
        self.requests.append(req)
        if self.fail:
            raise LLMProviderError("fake outage")
        match = UUID_RE.search(req.system)
        assert match is not None
        doc: dict[str, Any] = {
            "epistemic_summary": {
                "earcon_cue": "CHIME_VERIFIED",
                "dominant_derivation": "DIRECT_EXTRACTION",
                "has_unresolved_conflict": False,
            },
            "spoken_projection": {
                "bluf_headline": HEADLINE,
                "voice_options_prompt": "",
                "grammar_triggers": [],
            },
            "csp_version": "1.0.0",
            "message_id": match.group(0),
            "provenance_ledger": [],
            "audit_claims": [],
        }
        text = json.dumps(doc)
        yield text[:40]
        yield text[40:]

    async def complete_text(self, req: LLMRequest) -> str:
        return "plain"


def make(tmp_path: Path, provider: FakeProvider, static: Path | None = None) -> Any:
    settings = Settings(bearer_token=SecretStr(TOKEN))
    return build_app(
        settings,
        l3_path=tmp_path / "l3.db",
        tick_interval_s=None,
        provider=provider,  # type: ignore[arg-type]
        static_dir=static if static is not None else tmp_path / "nostatic",
    )


def frame(type_: str, payload: dict[str, Any]) -> str:
    return envelope_to_json(Envelope(v=PROTOCOL_VERSION, id=uuid4(), type=type_, ts=1, payload=payload))


def read_until(ws: Any, type_: str) -> dict[str, Any]:
    for _ in range(20):
        msg = json.loads(ws.receive_text())
        if msg["type"] == type_:
            return dict(msg)
    raise AssertionError(f"no {type_}")


def test_text_input_returns_csp_ready_with_render_cell(tmp_path: Path) -> None:
    provider = FakeProvider()
    parts = make(tmp_path, provider)
    cid = uuid4()
    with TestClient(parts.asgi) as client:
        with client.websocket_connect(
            f"/ws?client_id={cid}&client_type=desktop", subprotocols=[f"capme.bearer.{TOKEN}"]
        ) as ws:
            read_until(ws, "mode.state")
            ws.send_text(frame("text.input", {"text": "hello"}))
            ready = read_until(ws, "csp.ready")
            assert ready["payload"]["render_cell"] == "DEEP_AUDIT_DESKTOP"
            assert ready["payload"]["csp"]["message_id"] == ready["payload"]["message_id"]
            assert provider.requests[0].messages[-1].content == "hello"
            assert parts.text_slice is not None
    assert UUID(ready["payload"]["message_id"])


def test_provider_outage_sends_llm_unavailable_notice(tmp_path: Path) -> None:
    parts = make(tmp_path, FakeProvider(fail=True))
    with TestClient(parts.asgi) as client:
        with client.websocket_connect(
            f"/ws?client_id={uuid4()}&client_type=desktop", subprotocols=[f"capme.bearer.{TOKEN}"]
        ) as ws:
            read_until(ws, "mode.state")
            ws.send_text(frame("text.input", {"text": "hello"}))
            assert read_until(ws, "notice")["payload"]["code"] == "LLM_UNAVAILABLE"


def build_dir(tmp_path: Path) -> Path:
    d = tmp_path / "dist"
    (d / "assets").mkdir(parents=True)
    (d / "index.html").write_text("<div id=root></div>")
    (d / "assets" / "app.js").write_text("//js")
    return d


def test_static_build_is_served_without_token_but_api_is_not(tmp_path: Path) -> None:
    parts = make(tmp_path, FakeProvider(), build_dir(tmp_path))
    with TestClient(parts.asgi) as client:
        assert client.get("/").status_code == 200
        assert "root" in client.get("/index.html").text
        assert client.get("/assets/app.js").status_code == 200
        assert client.get("/api/status").status_code == 401


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.mark.skipif(shutil.which("openssl") is None, reason="openssl not installed")
def test_served_over_https_with_self_signed_cert(tmp_path: Path) -> None:
    import uvicorn

    cert, key = tmp_path / "c.pem", tmp_path / "k.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key),
         "-out", str(cert), "-days", "1", "-subj", "/CN=localhost"],
        check=True, capture_output=True,
    )
    parts = make(tmp_path, FakeProvider(), build_dir(tmp_path))
    port = free_port()
    server = uvicorn.Server(
        uvicorn.Config(parts.asgi, host="127.0.0.1", port=port, ssl_certfile=str(cert),
                       ssl_keyfile=str(key), log_level="error")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.05)
        assert server.started
        r = httpx.get(f"https://127.0.0.1:{port}/", verify=False)  # noqa: S501 - self-signed test cert
        assert r.status_code == 200 and "root" in r.text
    finally:
        server.should_exit = True
        thread.join(timeout=10)
