"""Wave 4 wiring: the Desktop_Client against the real backend and the fake ACP agent, in a real browser.

One test walks the screens a user needs: project home, create and edit a Project, start a session,
watch it update live, an approval card (approve), the Summary tab checked tile by tile against the
session's Turn_Facts, then the sources, budget and ungated-review pages. Each screen is saved as a
screenshot under ``.agents/tasks/wave4-wiring/screens/``.

Real built Desktop_Client, real backend over HTTPS/WSS with a self-signed certificate. The agent is
``tests/unit/fixtures/acp/fake_agent.py``; the LLM is a fake provider; the risk classifier is the
"classifier unavailable" result (HIGH_CRITICAL: DESKTOP_DIFF, two-step confirm, 2 s delay).

Skipped when Playwright, a Chromium binary, openssl or the desktop build tooling is missing.
"""
from __future__ import annotations

import json
import shutil
import socket
import sqlite3
import ssl
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from pydantic import SecretStr

from capme.app import AppParts, build_app
from capme.bridge.envelope import PROTOCOL_VERSION, Envelope, envelope_to_json
from capme.config import AgentSection, FrontendConfig, Settings

from test_presenter_run_unit import FakeProvider

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import Browser, Page, expect, sync_playwright  # noqa: E402
from websockets.sync.client import ClientConnection, connect  # noqa: E402

REPO = Path(__file__).resolve().parents[3]
DESKTOP = REPO / "src" / "desktop"
FAKE = REPO / "tests" / "unit" / "fixtures" / "acp" / "fake_agent.py"
SCREENS = REPO / ".agents" / "tasks" / "wave4-wiring" / "screens"
TOKEN = "playwright-wave4-token-" + "x" * 32
WIRE_CONNECT_TIMEOUT_S = 20.0

SCENARIO = {
    "prompts": [
        {
            "steps": [
                {"update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Creating the file."}}},
                {"update": {"sessionUpdate": "tool_call", "toolCallId": "tc-1", "title": "Write a.txt", "kind": "edit",
                            "status": "pending", "rawInput": {"path": "a.txt", "text": "hi"}, "locations": [{"path": "a.txt"}]}},
                {"permission": {
                    "sessionId": "fake-session-1",
                    "toolCall": {"toolCallId": "tc-1", "kind": "edit", "status": "pending",
                                 "rawInput": {"path": "a.txt", "text": "hi"}, "locations": [{"path": "a.txt"}]},
                    "options": [
                        {"optionId": "accept", "name": "Yes", "kind": "allow_once"},
                        {"optionId": "always-accept", "name": "Always", "kind": "allow_always"},
                        {"optionId": "reject", "name": "No", "kind": "reject_once"},
                        {"optionId": "always-reject", "name": "Never", "kind": "reject_always"},
                    ],
                    "_meta": {"kiro": {"consent": {"capability": "fs_write", "resource": "a.txt"}}},
                }, "expect": {"outcome": "selected", "optionId": "accept"}},
                {"update": {"sessionUpdate": "tool_call_update", "toolCallId": "tc-1", "status": "completed"}},
                {"update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": " The file is written."}}},
            ],
            "stop_reason": "end_turn",
        }
    ]
}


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
    def __init__(self, parts: AppParts, port: int, tmp: Path, root: Path) -> None:
        self.parts = parts
        self.port = port
        self.tmp = tmp
        self.root = root

    @property
    def base(self) -> str:
        return f"https://127.0.0.1:{self.port}"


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
    tmp = tmp_path_factory.mktemp("wave4_server")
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
        mp.setenv("HOME", str(tmp / "home"))  # write_profile writes under ~/.kiro/agents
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


# --- a raw wire client, to read the Turn_Facts the backend sent (independent of the page) ----


def _frame(type_: str, payload: dict[str, Any]) -> str:
    return envelope_to_json(Envelope(v=PROTOCOL_VERSION, id=uuid4(), type=type_, ts=1, payload=payload))


def _wire_facts(server: Server) -> tuple[str, dict[str, Any]]:
    """Connect as a second desktop, subscribe to the one session and return (session id, last agent.facts)."""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    url = f"wss://127.0.0.1:{server.port}/ws?client_id={uuid4()}&client_type=desktop"
    result: list[ClientConnection | BaseException] = []

    def open_ws() -> None:
        try:
            result.append(connect(url, subprotocols=[f"capme.bearer.{TOKEN}"], ssl=ctx))  # type: ignore[list-item]
        except BaseException as exc:  # handed to the test thread
            result.append(exc)

    opener = threading.Thread(target=open_ws, daemon=True)
    opener.start()
    opener.join(WIRE_CONNECT_TIMEOUT_S)
    assert result, "websocket handshake did not finish"
    if isinstance(result[0], BaseException):
        raise result[0]
    ws = result[0]
    sid = ""
    facts: dict[str, Any] | None = None
    try:
        for _ in range(200):
            msg: dict[str, Any] = json.loads(ws.recv(timeout=10))
            if msg["type"] != "ack":
                ws.send(_frame("ack", {"id": msg["id"]}))
            if msg["type"] == "agent.session" and not sid:
                sid = msg["payload"]["session"]["agent_session_id"]
                ws.send(_frame("agent.subscribe", {"agent_session_id": sid, "from_seq": 1}))
            if msg["type"] == "agent.facts":
                facts = msg["payload"]
                break
    finally:
        ws.close()
    assert sid and facts is not None, "no agent.facts on the wire"
    return sid, facts


def _shot(page: Page, name: str) -> None:
    SCREENS.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(SCREENS / f"{name}.png"), full_page=True)


def _seed_skip(server: Server, project_id: str) -> None:
    """The backend does not scan Source_Folders yet, so store one skip the way the indexer would (Req 12.4)."""
    db = server.tmp / "data" / "capme_l4.db"
    for _ in range(100):
        try:
            con = sqlite3.connect(db, timeout=5)
            try:
                con.execute(
                    "INSERT OR REPLACE INTO source_skips (project_id, path, reason, scanned_at) VALUES (?,?,?,?)",
                    (project_id, "notes/binary.dat", "not valid UTF-8", int(time.time() * 1000)),
                )
                con.commit()
                return
            finally:
                con.close()
        except sqlite3.OperationalError:
            time.sleep(0.1)
    raise AssertionError("could not seed a source skip")


def test_projects_session_approval_summary_and_pages(browser: Browser, server: Server) -> None:
    ctx = browser.new_context(ignore_https_errors=True, viewport={"width": 1280, "height": 900})
    page = ctx.new_page()
    try:
        page.goto(f"{server.base}/#token={TOKEN}")
        expect(page.get_by_test_id("status")).to_have_text("Connected", timeout=15000)

        # --- project home: empty, then the editor, then one Project
        home = page.get_by_test_id("project-home")
        expect(home).to_be_visible(timeout=10000)
        expect(home).to_contain_text("No projects yet.")
        _shot(page, "01_project_home_empty")

        page.locator('[data-action="create-project"]').click()
        editor = page.get_by_test_id("project-editor")
        expect(editor).to_be_visible()
        editor.get_by_label("Name", exact=True).fill("demo")
        editor.get_by_label("Root folder").fill(str(server.root))
        editor.get_by_label("Diff ignore patterns (one per line)").fill("*.log")
        _shot(page, "02_project_editor")
        editor.get_by_role("button", name="Save").click()
        row = page.locator("[data-project-id]")
        expect(row).to_have_count(1, timeout=10000)
        expect(row.locator("h3")).to_contain_text("demo")
        project_id = row.get_attribute("data-project-id")
        assert project_id

        # --- edit: the form is filled from the stored Project, and a change is saved
        row.locator('[data-action="edit"]').click()
        editor = page.get_by_test_id("project-editor")
        expect(editor.get_by_label("Name", exact=True)).to_have_value("demo")
        expect(editor.get_by_label("Diff ignore patterns (one per line)")).to_have_value("*.log")
        editor.get_by_label("Diff ignore patterns (one per line)").fill("*.log\n*.tmp")
        editor.get_by_role("button", name="Save").click()
        expect(page.get_by_test_id("project-home")).to_be_visible(timeout=10000)
        page.locator('[data-action="edit"]').click()
        expect(page.get_by_test_id("project-editor").get_by_label("Diff ignore patterns (one per line)")).to_have_value(
            "*.log\n*.tmp", timeout=10000
        )
        page.get_by_role("button", name="Cancel").click()
        expect(page.get_by_test_id("pending-approvals")).to_have_text("0 pending approvals")
        _shot(page, "03_project_home")

        # --- start a session against the fake ACP agent; it opens by itself
        page.locator('[data-action="start-session"]').click()
        view = page.get_by_test_id("session-view")
        expect(view).to_be_visible(timeout=20000)
        expect(page.get_by_test_id("status-label")).to_be_visible()
        # the Kiro backend advertises modes=true with no mode list, so there is nothing to pick (Req 2.8)
        expect(page.get_by_test_id("mode-picker")).to_have_count(0)
        expect(page.locator('[data-action="compact"]')).to_have_count(0)  # no compaction advertised (Req 2.8)
        expect(page.locator('[data-action="run-check"]')).to_have_count(0)

        page.get_by_label("Prompt").fill("write a.txt")
        page.get_by_role("button", name="Send prompt").click()
        timeline = page.get_by_test_id("timeline")
        expect(timeline).to_contain_text("write a.txt", timeout=15000)
        expect(timeline).to_contain_text("Creating the file.", timeout=15000)
        expect(timeline).to_contain_text("Write a.txt")
        expect(page.get_by_test_id("status-label")).to_have_text("Working", timeout=15000)
        _shot(page, "04_session_live")

        # --- the approval card: what the agent asks for, and Confirm only after the delay
        card = page.get_by_test_id("approval-card")
        expect(card).to_be_visible(timeout=15000)
        expect(card).to_contain_text("a.txt")
        expect(card.locator('[data-action="decline"]')).to_be_visible()
        confirm = card.locator('[data-action="confirm"]')
        assert confirm.is_disabled()
        (server.root / "a.txt").write_text("hi\n")  # the change the approved write makes
        _shot(page, "05_approval_card")
        expect(confirm).to_be_enabled(timeout=6000)
        confirm.click()
        expect(page.get_by_test_id("approval-card")).to_have_count(0, timeout=10000)
        expect(timeline).to_contain_text("APPROVED", timeout=10000)
        expect(timeline).to_contain_text("The file is written.", timeout=15000)
        expect(page.get_by_test_id("status-label")).to_have_text("Idle", timeout=15000)

        # --- the Turn_Facts the backend computed, read from the wire by a second client
        sid, wire = _wire_facts(server)
        facts = wire["facts"]
        rows = {r["label"]: r["value"] for r in facts["rows"]}
        assert facts["stop_reason"] == "END_TURN"
        assert rows["Approved"] == "1" and rows["Declined"] == "0"

        # the Agent tab's facts panel shows the same rows
        panel = page.get_by_test_id("facts")
        expect(panel).to_be_visible(timeout=10000)
        for label, value in rows.items():
            expect(panel.locator("div", has=page.get_by_text(label, exact=True))).to_contain_text(value)
        expect(page.get_by_test_id("csp-panel")).to_be_visible()

        # --- the Summary tab: every tile and the lists against those facts
        page.locator('[data-tab="summary"]').click()
        summary = page.get_by_test_id("summary")
        expect(summary).to_be_visible(timeout=15000)
        expect(summary).to_have_attribute("data-template", "session_summary")
        tiles = summary.locator('[data-view-key="facts"] > div > div')
        expect(tiles).to_have_count(6, timeout=10000)
        shown = {tiles.nth(i).locator("div").first.inner_text(): tiles.nth(i).locator("strong").inner_text() for i in range(6)}
        credits = rows["Credits"]
        expected = {
            "Files changed": rows["Files changed"],
            "Commands": rows["Commands"],
            "Approvals": rows["Approved"],
            "Declines": rows["Declined"],
            "Ungated actions": rows["Ungated actions"],
            "Credits": "0" if credits == "unreported" else credits,
        }
        assert shown == expected, (shown, expected)
        files = summary.locator('[data-view-key="files"]')
        for path in facts["files_changed"]:
            expect(files).to_contain_text(Path(path).name)
        if not facts["files_changed"]:
            expect(files).not_to_contain_text("a.txt")
        ungated = summary.locator('[data-view-key="ungated"]')
        for item in facts["ungated"]:
            expect(ungated).to_contain_text(item.split()[-1])
        expect(summary.locator('[data-view-key="timeline"]')).to_be_visible()
        _shot(page, "06_summary_tab")

        # --- sources, budgets, ungated review
        page.locator('[data-nav="home"]').click()
        _seed_skip(server, project_id)
        page.locator('[data-action="sources"]').click()
        sources = page.get_by_test_id("sources-page")
        expect(sources).to_be_visible(timeout=10000)
        expect(sources.get_by_role("heading", name="Sources")).to_be_visible()
        expect(sources).to_contain_text(f"facts/{sid}/1")  # the Turn_Facts source of the finished turn
        expect(sources.get_by_test_id("skip-reason")).to_have_text("not valid UTF-8")
        expect(sources).to_contain_text("notes/binary.dat")
        _shot(page, "07_sources")

        page.locator('[data-nav="home"]').click()
        page.locator('[data-action="budget"]').click()
        budget = page.get_by_test_id("budget-page")
        expect(budget).to_be_visible(timeout=10000)
        expect(budget).to_contain_text("Kiro credits per day")
        expect(budget).to_contain_text("Muse tokens per day")
        expect(page.get_by_test_id("budget-overrun-note")).to_be_visible()
        _shot(page, "08_budget")

        page.locator('[data-nav="ungated"]').click()
        ungated_page = page.get_by_test_id("ungated-review")
        expect(ungated_page).to_be_visible()
        expect(ungated_page.get_by_role("heading", name="Ungated actions")).to_be_visible()
        if facts["ungated"]:
            expect(ungated_page.locator("li")).to_have_count(len(facts["ungated"]))
        else:
            expect(ungated_page).to_contain_text("No ungated actions.")
        _shot(page, "09_ungated_review")
    finally:
        ctx.close()
