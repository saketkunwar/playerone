"""Task 30.8: agent-drawn Mermaid diagrams on the desk, in a real browser against the real backend.

The fake ACP agent sends one message with a valid fenced ``mermaid`` block and one with a broken
block. The page must show the valid one as an SVG under "Diagram drawn by the agent", and the broken
one as code. Screenshots go to ``.agents/tasks/wave5/screens/``. Skipped when Playwright, Chromium,
openssl or the desktop build tooling is missing.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr

from capme.app import build_app
from capme.config import AgentSection, FrontendConfig, Settings

from test_presenter_run_unit import FakeProvider
from test_wave4_wiring_playwright import DESKTOP, FAKE, REPO, Server, _chromium, _free_port

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import Browser, Page, expect, sync_playwright  # noqa: E402

SCREENS = REPO / ".agents" / "tasks" / "wave5" / "screens"
TOKEN = "playwright-mermaid-token-" + "x" * 32

GOOD = "Here is the flow:\n\n```mermaid\ngraph TD\n  Start --> Done\n```\n\nThat is all."
BAD = "Broken one:\n\n```mermaid\nthis is not a diagram ((\n```\n"
SCENARIO = {
    "prompts": [
        {
            "steps": [
                {"update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": GOOD}}},
                {"update": {"sessionUpdate": "tool_call", "toolCallId": "tc-1", "title": "Read a.txt", "kind": "read",
                            "status": "pending", "rawInput": {"path": "a.txt"}, "locations": [{"path": "a.txt"}]}},
                {"update": {"sessionUpdate": "tool_call_update", "toolCallId": "tc-1", "status": "completed"}},
                {"update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "\n\n" + BAD}}},
            ],
            "stop_reason": "end_turn",
        }
    ]
}


@pytest.fixture(scope="module")
def dist(tmp_path_factory: pytest.TempPathFactory) -> Path:
    vite = DESKTOP / "node_modules" / ".bin" / "vite"
    if not vite.is_file():
        pytest.skip("desktop dependencies are not installed (npm ci in src/desktop)")
    out = tmp_path_factory.mktemp("mermaid_dist")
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
    tmp = tmp_path_factory.mktemp("mermaid_server")
    cert, key = tmp / "c.pem", tmp / "k.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key),
         "-out", str(cert), "-days", "1", "-subj", "/CN=127.0.0.1",
         "-addext", "subjectAltName=IP:127.0.0.1"],
        check=True, capture_output=True,
    )
    scenario = tmp / "scenario.json"
    scenario.write_text(json.dumps(SCENARIO))
    kiro = tmp / "kiro"
    kiro.write_text(f"#!/bin/sh\nexec {sys.executable} {FAKE} {scenario}\n")
    kiro.chmod(0o755)
    root = tmp / "root"
    root.mkdir()

    async def classifier_unavailable(_p: Any) -> None:
        return None

    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("HOME", str(tmp / "home"))
        mp.setattr("capme.csp.enrich.risk_answers", classifier_unavailable)
        mp.setattr("capme.agent.stack.risk_answers", classifier_unavailable)
        parts = build_app(
            Settings(bearer_token=SecretStr(TOKEN)),
            l3_path=tmp / "data" / "capme_l3.db",
            tick_interval_s=None,
            provider=FakeProvider(),  # type: ignore[arg-type]
            static_dir=dist,
            agent_enabled=True,
            frontend=FrontendConfig(agent=AgentSection(kiro_bin=str(kiro))),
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
            yield Server(parts, port, tmp, root)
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


def _shot(page: Page, name: str) -> None:
    SCREENS.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(SCREENS / f"{name}.png"), full_page=True)


def test_agent_mermaid_block_renders_labelled_and_a_broken_one_shows_as_code(browser: Browser, server: Server) -> None:
    ctx = browser.new_context(ignore_https_errors=True, viewport={"width": 1280, "height": 900})
    page = ctx.new_page()
    remote: list[str] = []
    page.on("request", lambda r: remote.append(r.url) if not r.url.startswith(server.base) and not r.url.startswith(("data:", "blob:")) else None)
    try:
        page.goto(f"{server.base}/#token={TOKEN}")
        expect(page.get_by_test_id("status")).to_have_text("Connected", timeout=15000)
        page.locator('[data-action="create-project"]').click()
        editor = page.get_by_test_id("project-editor")
        editor.get_by_label("Name", exact=True).fill("diagrams")
        editor.get_by_label("Root folder").fill(str(server.root))
        editor.get_by_role("button", name="Save").click()
        expect(page.locator("[data-project-id]")).to_have_count(1, timeout=10000)
        page.locator('[data-action="start-session"]').click()
        expect(page.get_by_test_id("session-view")).to_be_visible(timeout=20000)
        page.get_by_label("Prompt").fill("draw the flow")
        page.get_by_role("button", name="Send prompt").click()

        timeline = page.get_by_test_id("timeline")
        expect(timeline).to_contain_text("Broken one:", timeout=20000)
        diagrams = timeline.get_by_test_id("mermaid-diagram")
        expect(diagrams).to_have_count(2, timeout=20000)
        for i in range(2):
            expect(diagrams.nth(i)).to_contain_text("Diagram drawn by the agent")

        good = diagrams.nth(0)
        expect(good).to_have_attribute("data-state", "ok", timeout=30000)
        expect(good.locator("svg")).to_be_visible()
        expect(good.get_by_test_id("mermaid-svg")).to_contain_text("Start")
        expect(good.get_by_test_id("mermaid-svg")).to_contain_text("Done")
        assert good.locator("svg foreignObject").count() == 0  # htmlLabels: false

        bad = diagrams.nth(1)
        expect(bad).to_have_attribute("data-state", "error", timeout=30000)
        expect(bad.get_by_test_id("mermaid-code")).to_have_text("this is not a diagram ((")
        expect(bad.locator("svg")).to_have_count(0)
        expect(page.locator("body > [id^='dmmd']")).to_have_count(0)  # no stray mermaid error element

        expect(timeline).to_contain_text("Here is the flow:")
        expect(timeline).to_contain_text("That is all.")
        assert remote == [], remote
        _shot(page, "30.8_mermaid_on_desk")
    finally:
        ctx.close()
