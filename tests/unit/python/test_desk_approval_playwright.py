"""Task 16.10: Playwright test for HIGH_CRITICAL desk approval (Req 13.9, 13.10, 14.15, 22.6, 22.7).

Real browser, real built Desktop_Client, real backend over HTTPS/WSS with a self-signed
certificate. Only the LLM is a fake provider and the risk classifier is replaced by its
"classifier unavailable" result, which Req 13.4 maps to HIGH_CRITICAL. Covers:

* kinetic deferral: a proposal raised on a MODE_1_KINETIC phone becomes a
  HIGH_CRITICAL_DEFERRED ledger entry (Req 13.8);
* desk hydration order: the desk shows the deferred entry before an older USER_PIN entry (Req 14.15);
* the confirm control is disabled for 2 s after the split diff modal opens (Req 22.6);
* VOICE and TAP approvals are rejected and execute nothing (Req 13.9, 13.10);
* the DESKTOP_DIFF confirm executes the mutation once, even if clicked again (Req 22.7, 13.10).

Skipped when Playwright, a Chromium binary, openssl or the desktop build tooling is missing.
"""
from __future__ import annotations

import json
import re
import shutil
import socket
import ssl
import subprocess
import threading
import time
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from pydantic import SecretStr

from capme.app import AppParts, build_app
from capme.bridge.envelope import PROTOCOL_VERSION, Envelope, envelope_to_json
from capme.config import Settings
from capme.llm.provider import LLMRequest

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import Browser, Page, expect, sync_playwright  # noqa: E402
from websockets.sync.client import ClientConnection, connect  # noqa: E402

REPO = Path(__file__).resolve().parents[3]
DESKTOP = REPO / "src" / "desktop"
TOKEN = "playwright-desk-token-" + "x" * 32
HEADLINE = " ".join(["word"] * 14)
#: Above websockets' own 10 s open_timeout, so its TimeoutError wins whenever it can be raised.
WIRE_CONNECT_TIMEOUT_S = 20.0
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
PROPOSAL = {
    "target_resource": "prod/db",
    "target_scope": "prod/db",
    "state_before": {"a": 1},
    "state_after": {"a": 2},
    "human_rationale": "change a",
}
CONFIRM_DELAY_S = 2.0
KINETIC = "MODE_1_KINETIC"


class FakeProvider:
    """Emits a HIGH_CRITICAL-bound proposal when the user text starts with ``propose``."""

    async def stream(self, req: LLMRequest) -> AsyncIterator[str]:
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
        if req.messages[-1].content.startswith("propose"):
            doc["hitl_proposal"] = PROPOSAL
        text = json.dumps(doc)
        yield text[:40]
        yield text[40:]

    async def complete_text(self, req: LLMRequest) -> str:
        return "plain"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _chromium() -> str:
    for name in ("chromium-browser", "chromium", "google-chrome", "google-chrome-stable"):
        found = shutil.which(name)
        if found:
            return found
    pytest.skip("no Chromium binary on PATH")


class Server:
    def __init__(self, parts: AppParts, port: int) -> None:
        self.parts = parts
        self.port = port

    @property
    def base(self) -> str:
        return f"https://127.0.0.1:{self.port}"

    def executed(self) -> list[Any]:
        assert self.parts.text_slice is not None and self.parts.text_slice.desk is not None
        records: list[Any] = self.parts.text_slice.desk.executor.records  # type: ignore[attr-defined]
        return records

    def awaiting_proposal_id(self) -> str:
        assert self.parts.text_slice is not None and self.parts.text_slice.desk is not None
        open_ids = [
            str(pid)
            for pid, rec in self.parts.text_slice.desk.proposals.items()
            if str(rec.status) == "AWAITING"
        ]
        assert len(open_ids) == 1, open_ids
        return open_ids[0]


@pytest.fixture(scope="module")
def dist(tmp_path_factory: pytest.TempPathFactory) -> Path:
    vite = DESKTOP / "node_modules" / ".bin" / "vite"
    if not vite.is_file():
        pytest.skip("desktop dependencies are not installed (npm ci in src/desktop)")
    out = tmp_path_factory.mktemp("desktop_dist")
    done = subprocess.run(
        [str(vite), "build", "--outDir", str(out), "--emptyOutDir"],
        cwd=DESKTOP, capture_output=True, text=True, check=False,
    )
    assert done.returncode == 0, done.stdout[-2000:] + done.stderr[-2000:]
    return out


@pytest.fixture(scope="module")
def server(tmp_path_factory: pytest.TempPathFactory, dist: Path) -> Iterator[Server]:
    import uvicorn

    if shutil.which("openssl") is None:
        pytest.skip("openssl not installed")
    tmp = tmp_path_factory.mktemp("desk_server")
    cert, key = tmp / "c.pem", tmp / "k.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key),
         "-out", str(cert), "-days", "1", "-subj", "/CN=127.0.0.1",
         "-addext", "subjectAltName=IP:127.0.0.1"],
        check=True, capture_output=True,
    )

    async def classifier_unavailable(_p: Any) -> None:
        return None

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("capme.csp.enrich.risk_answers", classifier_unavailable)
        parts = build_app(
            Settings(bearer_token=SecretStr(TOKEN)),
            l3_path=tmp / "l3.db",
            tick_interval_s=None,
            provider=FakeProvider(),  # type: ignore[arg-type]
            static_dir=dist,
        )
        port = _free_port()
        uv = uvicorn.Server(
            uvicorn.Config(parts.asgi, host="127.0.0.1", port=port, ssl_certfile=str(cert),
                           ssl_keyfile=str(key), log_level="error")
        )
        thread = threading.Thread(target=uv.run, daemon=True)
        thread.start()
        try:
            for _ in range(200):
                if uv.started:
                    break
                time.sleep(0.05)
            assert uv.started
            yield Server(parts, port)
        finally:
            uv.should_exit = True
            thread.join(timeout=10)


@pytest.fixture(scope="module")
def browser() -> Iterator[Browser]:
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=_chromium(), args=["--no-sandbox"])
        try:
            yield b
        finally:
            b.close()


# --- raw wire client (a phone, or a second desk surface) -----------------------------------


def _frame(type_: str, payload: dict[str, Any]) -> str:
    return envelope_to_json(Envelope(v=PROTOCOL_VERSION, id=uuid4(), type=type_, ts=1, payload=payload))


class Wire:
    def __init__(self, server: Server, client_type: str) -> None:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        url = f"wss://127.0.0.1:{server.port}/ws?client_id={uuid4()}&client_type={client_type}"
        result: list[ClientConnection | BaseException] = []

        def open_ws() -> None:
            try:
                result.append(connect(
                    url,
                    subprotocols=[f"capme.bearer.{TOKEN}"],  # type: ignore[list-item]
                    ssl=ctx,
                ))
            except BaseException as exc:  # handed to the test thread below
                result.append(exc)

        # websockets' sync client can block forever after its own open_timeout over TLS: its
        # cleanup cannot wake a receive thread blocked in SSLSocket.recv. Bound the wait so a
        # missing handshake response fails the test instead of hanging it.
        opener = threading.Thread(target=open_ws, daemon=True)
        opener.start()
        opener.join(WIRE_CONNECT_TIMEOUT_S)
        if not result:
            raise AssertionError(f"websocket handshake did not finish in {WIRE_CONNECT_TIMEOUT_S} s")
        if isinstance(result[0], BaseException):
            raise result[0]
        self.ws: ClientConnection = result[0]
        self.until("mode.state")

    def send(self, type_: str, payload: dict[str, Any]) -> None:
        self.ws.send(_frame(type_, payload))

    def until(self, type_: str, **match: Any) -> dict[str, Any]:
        for _ in range(40):
            msg: dict[str, Any] = json.loads(self.ws.recv(timeout=10))
            if msg["type"] != "ack":
                self.ws.send(_frame("ack", {"id": msg["id"]}))
            if msg["type"] == type_ and all(
                _dig(msg["payload"], k) == v for k, v in match.items()
            ):
                return msg
        raise AssertionError(f"no {type_} {match}")

    def close(self) -> None:
        self.ws.close()


def _dig(obj: Any, dotted: str) -> Any:
    for part in dotted.split("__"):
        obj = obj[part]
    return obj


def _wait_for_ledger(server: Server, want: list[str]) -> None:
    """Poll by connecting a throwaway desk and reading the hydrated ledger.update entries."""
    seen: list[str] = []
    for _ in range(40):
        desk = Wire(server, "desktop")
        try:
            seen = []
            while True:
                try:
                    msg: dict[str, Any] = json.loads(desk.ws.recv(timeout=0.5))
                except TimeoutError:
                    break
                if msg["type"] == "ledger.update":
                    seen.append(msg["payload"]["entry"]["defer_reason"])
        finally:
            desk.close()
        if seen == want:
            return
        time.sleep(0.1)
    raise AssertionError(f"ledger order {seen} != {want}")


def _desk_page(browser: Browser, server: Server) -> Page:
    ctx = browser.new_context(ignore_https_errors=True)
    page = ctx.new_page()
    page.goto(f"{server.base}/#token={TOKEN}")
    expect(page.get_by_test_id("status")).to_have_text("Connected", timeout=15000)
    page.locator('[data-nav="chat"]').click()  # the text slice is the chat page since Wave 4
    return page


def test_kinetic_deferral_then_desk_approval(browser: Browser, server: Server) -> None:
    # --- kinetic phone: an older USER_PIN entry, then a proposal that is deferred (Req 13.8)
    phone = Wire(server, "android")
    phone.send("mode.state", {
        "cognitive_mode": KINETIC, "device_class": "MOBILE_PORTRAIT_TOUCH",
        "manual_override": True, "affect": None,
    })  # no reply is sent; frames on one socket are handled in order
    phone.send("text.input", {"text": "hello"})
    pinned_mid = phone.until("csp.ready")["payload"]["message_id"]
    phone.send("ledger.pin", {"message_id": pinned_mid})
    _wait_for_ledger(server, ["USER_PIN"])  # the phone is not sent ledger.update
    phone.send("text.input", {"text": "propose while moving"})
    phone.until("csp.ready")
    _wait_for_ledger(server, ["HIGH_CRITICAL_DEFERRED", "USER_PIN"])
    phone.close()
    assert server.executed() == []

    # --- desk: hydration puts HIGH_CRITICAL_DEFERRED first although it is newer (Req 14.15)
    page = _desk_page(browser, server)
    try:
        items = page.locator(".ledger-panel li")
        expect(items).to_have_count(2, timeout=10000)
        assert [items.nth(i).get_attribute("data-defer-reason") for i in range(2)] == [
            "HIGH_CRITICAL_DEFERRED", "USER_PIN",
        ]

        # --- a proposal raised at the desk opens the split diff modal
        page.get_by_label("Message").fill("propose at the desk")
        page.get_by_role("button", name="Send").click()
        modal = page.locator('.diff-modal:has([data-action="confirm"])')
        expect(modal).to_be_visible(timeout=10000)
        opened = time.monotonic()
        expect(modal.locator(".diff-before")).to_contain_text('"a": 1')
        expect(modal.locator(".diff-after")).to_contain_text('"a": 2')
        confirm = modal.locator('[data-action="confirm"]')

        # Req 22.6: disabled right after opening and still disabled well inside the 2 s window
        assert confirm.is_disabled()
        time.sleep(1.0)
        assert time.monotonic() - opened < CONFIRM_DELAY_S
        assert confirm.is_disabled()
        pid = server.awaiting_proposal_id()

        # Req 13.9, 13.10: VOICE and TAP approvals are rejected and execute nothing
        other = Wire(server, "desktop")
        for surface, step in (("VOICE", 2), ("TAP", 1), ("TAP", 2), ("VOICE", 1)):
            other.send("hitl.answer", {
                "proposal_id": pid, "decision": "APPROVE", "surface": surface, "confirmation_step": step,
            })
            assert other.until("notice")["payload"]["code"] == "HITL_APPROVAL_REJECTED"
        other.close()
        assert server.executed() == []

        # Req 22.6: enabled only after the 2 s have elapsed
        expect(confirm).to_be_enabled(timeout=5000)
        assert time.monotonic() - opened >= CONFIRM_DELAY_S - 0.15
        assert server.executed() == []

        # Req 22.7, 13.10: one click sends one DESKTOP_DIFF approval; a repeat executes nothing more
        confirm.click()
        expect(confirm).to_have_text("Approved", timeout=5000)
        for _ in range(100):
            if server.executed():
                break
            time.sleep(0.05)
        assert len(server.executed()) == 1
        confirm.dispatch_event("click")
        confirm.dispatch_event("click")
        time.sleep(0.5)
        assert len(server.executed()) == 1
        expect(confirm).to_be_disabled()
    finally:
        page.context.close()
