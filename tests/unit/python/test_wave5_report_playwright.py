"""Wave 5, task 30.7: the catch-up report page in a real browser against the real backend.

Real built Desktop_Client, real backend over HTTPS with a self-signed certificate, a fake ACP agent
(never started here), and a fake LLM provider. The Report_Arranger gets a valid Arrangement with a
digit-free narrative for the ``catch_up`` template and garbage for the ``cost`` template, so both
the ``ARRANGED`` layout and the labelled "default layout" are driven. The Project's records are
seeded into L3 the way the agent writes them. Screenshots go to ``.agents/tasks/wave5/screens/``.

Skipped when Playwright, a Chromium binary, openssl or the desktop build tooling is missing.
"""
from __future__ import annotations

import json
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr

from capme.app import AppParts, build_app
from capme.config import AgentSection, FrontendConfig, Settings
from capme.llm.provider import LLMRequest
from capme.views.arranger import SYSTEM_PROMPT

from test_presenter_run_unit import FakeProvider

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import Browser, Page, expect, sync_playwright  # noqa: E402

REPO = Path(__file__).resolve().parents[3]
DESKTOP = REPO / "src" / "desktop"
FAKE = REPO / "tests" / "unit" / "fixtures" / "acp" / "fake_agent.py"
SCREENS = REPO / ".agents" / "tasks" / "wave5" / "screens"
TOKEN = "playwright-wave5-token-" + "x" * 32
NARRATIVE = "Checks failed and were then fixed, and one still fails."


class ArrangerProvider(FakeProvider):
    """Valid Arrangement for ``catch_up``; unparsable text for every other template."""

    def __init__(self) -> None:
        super().__init__()
        self.arranger_calls: list[str] = []
        self.narrative_calls: list[str] = []

    def _narrative(self, content: str) -> str:
        """Claims about two check lines of the digest, and one nobody can support (design A28)."""
        def line(text: str) -> int:
            return int(re.search(rf"L(\d+): .*{re.escape(text)}", content).group(1))  # type: ignore[union-attr]

        return json.dumps({
            "provenance_ledger": [
                {"span_id": "s1", "line": line("check mypy src failed")},
                {"span_id": "s2", "line": line("check pytest passed")},
            ],
            "audit_claims": [
                {"statement": "The check mypy src failed.", "cited_span_ids": ["s1"],
                 "fact_assertion": {"kind": "CHECK_FAILED", "subject": "mypy src"}},
                {"statement": "The check pytest passed.", "cited_span_ids": ["s2"],
                 "fact_assertion": {"kind": "CHECK_PASSED", "subject": "pytest"}},
                {"statement": "The release went to production.", "cited_span_ids": ["s2"]},
            ],
        })

    async def complete_text(self, req: LLMRequest) -> str:
        if req.system.startswith("You write the catch-up"):
            self.narrative_calls.append(req.messages[0].content)
            return self._narrative(req.messages[0].content)
        if req.system != SYSTEM_PROMPT:
            return "plain"
        prompt = req.messages[0].content
        self.arranger_calls.append(prompt)
        if '"template_id": "catch_up"' not in prompt:
            return "not json"
        return json.dumps({
            "template_id": "catch_up",
            "order": ["failures", "needs_you", "changes", "activity", "cost"],
            "hidden": [],
            "choices": {},
            "narratives": {"failures": NARRATIVE},
        })


class Server:
    def __init__(self, parts: AppParts, port: int, tmp: Path, root: Path, provider: ArrangerProvider) -> None:
        self.parts, self.port, self.tmp, self.root, self.provider = parts, port, tmp, root, provider

    @property
    def base(self) -> str:
        return f"https://127.0.0.1:{self.port}"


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
    tmp = tmp_path_factory.mktemp("wave5_server")
    cert, key = tmp / "c.pem", tmp / "k.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key),
         "-out", str(cert), "-days", "1", "-subj", "/CN=127.0.0.1",
         "-addext", "subjectAltName=IP:127.0.0.1"],
        check=True, capture_output=True,
    )
    scenario = tmp / "scenario.json"
    scenario.write_text(json.dumps({"prompts": []}))
    kiro = tmp / "kiro"
    kiro.write_text(f"#!/bin/sh\nexec {sys.executable} {FAKE} {scenario}\n")
    kiro.chmod(0o755)
    root = tmp / "root"
    root.mkdir()
    provider = ArrangerProvider()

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
            provider=provider,  # type: ignore[arg-type]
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
            yield Server(parts, port, tmp, root, provider)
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


def _seed(server: Server, project_id: str) -> str:
    """Write what an agent leaves behind: two turns, three Check_Runs, a diff, an ungated action, approvals."""
    sid = "agent-session-wave5"
    t = int(time.time() * 1000)
    db = server.tmp / "data" / "capme_l3.db"
    for _ in range(100):
        try:
            con = sqlite3.connect(db, timeout=5)
            try:
                con.execute(
                    "INSERT INTO agent_sessions (agent_session_id, project_id, backend, mode, title, status,"
                    " created_at, last_activity_at) VALUES (?,?,?,?,?,?,?,?)",
                    (sid, project_id, "KIRO_ACP", None, "Seeded session", "IDLE", t, t + 100))
                for idx, off in ((1, 20), (2, 60)):
                    con.execute(
                        "INSERT INTO turn_records (agent_session_id, turn_index, record_sha256, prev_record_sha256,"
                        " byte_length, source_id, created_at) VALUES (?,?,?,?,?,?,?)",
                        (sid, idx, f"h{idx}", "" if idx == 1 else "h1", 1, f"turn/{sid}/{idx}", t + off))
                    con.execute("INSERT INTO turn_metrics (agent_session_id, turn_index, backend, credits)"
                                " VALUES (?,?,?,?)", (sid, idx, "KIRO_ACP", 0.5))
                con.execute(
                    "INSERT INTO work_diffs (agent_session_id, turn_index, available, entries_json) VALUES (?,?,?,?)",
                    (sid, 2, 1, json.dumps({"entries": [{"path": "src/app.py", "change_type": "MODIFIED"}],
                                            "decisions": []})))
                for rid, name, off, code in (("c1", "pytest", 10, 1), ("c2", "pytest", 80, 0), ("c3", "mypy src", 90, 1)):
                    con.execute(
                        "INSERT INTO check_runs (check_run_id, agent_session_id, project_id, name, argv_json,"
                        " started_at, ended_at, result, exit_code) VALUES (?,?,?,?,?,?,?,?,?)",
                        (rid, sid, project_id, name, "[]", t + off - 1, t + off, "EXITED", code))
                con.execute(
                    "INSERT INTO ungated_actions (ungated_id, agent_session_id, turn_index, source, detail_json,"
                    " ledger_entry_id, created_at) VALUES (?,?,?,?,?,?,?)",
                    ("u1", sid, 2, "tool_call", json.dumps({"title": "delete build dir"}), "l1", t + 70))
                con.execute(
                    "INSERT INTO permission_requests (request_key, agent_session_id, turn_index, state, received_at,"
                    " answered_at) VALUES (?,?,?,?,?,?)", (f"{sid}:1:1", sid, 1, "ALLOWED", t + 15, t + 18))
                con.execute(
                    "INSERT INTO permission_requests (request_key, agent_session_id, turn_index, state, received_at,"
                    " proposal_id) VALUES (?,?,?,?,?,?)", (f"{sid}:2:1", sid, 2, "AWAITING", t + 65, "prop-pending"))
                con.commit()
                return sid
            finally:
                con.close()
        except sqlite3.OperationalError:
            time.sleep(0.1)
    raise AssertionError("could not seed L3")


def test_catch_up_report_page(browser: Browser, server: Server) -> None:
    ctx = browser.new_context(ignore_https_errors=True, viewport={"width": 1280, "height": 1000})
    page = ctx.new_page()
    try:
        page.goto(f"{server.base}/#token={TOKEN}")
        expect(page.get_by_test_id("status")).to_have_text("Connected", timeout=15000)
        page.locator('[data-action="create-project"]').click()
        editor = page.get_by_test_id("project-editor")
        editor.get_by_label("Name", exact=True).fill("demo")
        editor.get_by_label("Root folder").fill(str(server.root))
        editor.get_by_role("button", name="Save").click()
        row = page.locator("[data-project-id]")
        expect(row).to_have_count(1, timeout=10000)
        project_id = row.get_attribute("data-project-id")
        assert project_id
        time.sleep(0.05)
        sid = _seed(server, project_id)

        # --- unseen counts on the project home (Req 27.2); a reload lets the desk learn the session
        time.sleep(0.3)  # seeded stamps reach up to t+100 ms; the request must come after them
        page.reload()
        expect(page.get_by_test_id("status")).to_have_text("Connected", timeout=15000)
        counts = page.get_by_test_id("unseen-counts")
        expect(counts).to_have_text(
            "2 new turns, 3 new check runs, 1 ungated action, 2 open items", timeout=15000)
        _shot(page, "01_home_unseen_counts")

        # --- generate the arranged catch-up report since the (absent) marker
        page.locator('[data-action="report"]').click()
        expect(page.get_by_test_id("report-page")).to_be_visible()
        _shot(page, "02_report_controls")
        page.locator('[data-action="generate-report"]').click()
        report = page.get_by_test_id("report")
        expect(report).to_be_visible(timeout=15000)
        expect(report).to_have_attribute("data-layout", "ARRANGED")
        expect(page.get_by_test_id("default-layout-label")).to_have_count(0)
        expect(page.get_by_test_id("narrative-label")).to_have_text("Written by the model, not verified")
        expect(report).to_contain_text(NARRATIVE)
        expect(report).to_contain_text("Check failing: mypy src")
        expect(report).to_contain_text("Approval pending")
        expect(report).to_contain_text("src/app.py")
        expect(report).to_contain_text("delete build dir")
        keys = report.locator("[data-view-key]").evaluate_all("els => els.map(e => e.getAttribute('data-view-key'))")
        assert keys.index("failures") < keys.index("needs_you")  # the model's order was applied
        assert len(server.provider.arranger_calls) == 1
        assert "delete build dir" not in server.provider.arranger_calls[0]  # no record text is sent
        _shot(page, "03_report_arranged")

        # --- the brief is the first section: counts, then what blocks the user
        assert keys.index("brief") < keys.index("needs_you") and keys.index("brief") < keys.index("narrative")
        brief = report.locator('[data-view-key="brief_items"]')
        expect(brief).to_contain_text("In this window: 2 turns in 1 session")
        expect(brief).to_contain_text("1 approval waiting for you")
        expect(brief).to_contain_text('BLOCKED: waiting for your approval in "Seeded session"')
        expect(brief).to_contain_text("Check failing: mypy src")
        _shot(page, "03a_brief")

        # --- the narrative: two claims verified against the records, one removed, no model check (no tev1 here)
        verified = report.locator('[data-view-key="narrative_verified"]')
        expect(verified).to_contain_text("The check mypy src failed.")
        expect(verified).to_contain_text("The check pytest passed.")
        expect(report).not_to_contain_text("The release went to production.")
        expect(report).to_contain_text("Checked against stored records. 2 kept, 1 statement removed.")
        expect(report).to_contain_text("The model check was unavailable")
        assert len(server.provider.narrative_calls) == 1
        _shot(page, "03b_narrative")

        # --- a claim opens in a NEW TAB, through the audit routes, on the bytes of the line it cites
        with ctx.expect_page() as opened:
            verified.get_by_role("button", name="Open claim").first.click()
        tab = opened.value
        expect(tab.get_by_test_id("claim-page")).to_be_visible(timeout=15000)
        expect(tab.get_by_test_id("span-bytes")).to_contain_text("check mypy src failed", timeout=15000)
        assert "view=csp" in tab.url
        _shot(tab, "03c_claim_evidence")
        tab.close()
        expect(page.get_by_test_id("report")).to_be_visible()  # the report tab is where it was

        # --- a link opens its turn on the audit page; browser Back returns to the report, Forward to the audit page
        report.get_by_role("button", name="Open turn").first.click()
        expect(page.get_by_test_id("app-shell")).to_have_attribute("data-page", "audit", timeout=10000)
        expect(page.get_by_test_id("audit-target")).to_contain_text("Opened from a link: turn", timeout=10000)
        expect(page.get_by_test_id("turn-audit")).to_be_visible(timeout=10000)
        _shot(page, "04_link_opens_audit")
        page.go_back()
        expect(page.get_by_test_id("report-page")).to_be_visible(timeout=10000)
        page.go_forward()
        expect(page.get_by_test_id("app-shell")).to_have_attribute("data-page", "audit", timeout=10000)
        page.locator('[data-action="audit-back"]').click()  # the page's own Back button steps back in the history too
        expect(page.get_by_test_id("report-page")).to_be_visible(timeout=10000)

        # --- stored list, reopen (no model call), mark as seen
        stored = page.get_by_test_id("stored-reports").locator("li")
        expect(stored).to_have_count(1, timeout=10000)
        calls = len(server.provider.arranger_calls)
        stored.locator('[data-action="open-report"]').click()
        expect(page.get_by_test_id("report")).to_have_attribute("data-layout", "ARRANGED", timeout=10000)
        expect(page.get_by_test_id("report")).to_contain_text(NARRATIVE)
        assert len(server.provider.arranger_calls) == calls
        page.locator('[data-action="mark-seen"]').click()
        expect(page.locator('[data-action="mark-seen"]')).to_have_text("Seen", timeout=10000)
        page.locator('[data-nav="home"]').click()
        expect(page.get_by_test_id("unseen-counts")).to_have_text(
            "0 new turns, 0 new check runs, 0 ungated actions, 0 open items", timeout=10000)
        _shot(page, "05_home_after_seen")

        # --- a rejected Arrangement gives the labelled default layout; a date range is accepted
        page.locator('[data-action="report"]').click()
        page.get_by_label("Window").select_option("range")
        page.get_by_label("Start").fill("2020-01-01T00:00")
        page.get_by_label("End").fill("2099-01-01T00:00")
        page.get_by_label("Template").select_option("cost")
        page.locator('[data-action="generate-report"]').click()
        report = page.get_by_test_id("report")
        expect(report).to_have_attribute("data-layout", "DEFAULT", timeout=15000)
        expect(report.get_by_test_id("default-layout-label")).to_have_text("default layout")
        expect(page.get_by_test_id("narrative-label")).to_have_count(0)
        _shot(page, "06_report_default_layout")

        # --- a bad range is refused before any request
        page.get_by_label("Start").fill("2099-01-01T00:00")
        page.get_by_label("End").fill("2098-01-01T00:00")
        page.locator('[data-action="generate-report"]').click()
        expect(page.get_by_test_id("report-error")).to_have_text("The start must be before the end.")
        assert sid
    finally:
        ctx.close()
