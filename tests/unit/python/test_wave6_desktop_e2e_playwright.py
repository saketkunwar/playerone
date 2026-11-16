"""Wave 6 task 34.1: desktop end to end, in a real browser, against the real backend and a fake ACP agent.

One test walks a user through one agent turn on the desk and then audits it:

1. create a Project and start an Agent_Session from the desk UI, send a prompt;
2. the fake agent asks to write ``a.txt``; the approval card shows the real diff of the file's
   ``state_before`` (an existing file) and ``state_after`` (the proposed text) (Req 9.12). The file is
   still unchanged until the user clicks Approve, and the fake agent writes it only after the answer;
3. after the turn the desk shows the Turn_Facts and a Presenter CSP rendered by the engine's
   DEEP_AUDIT_DESKTOP renderer, with the span cited from the facts source (Req 14.2);
4. the audit page exports the session; the Audit_Bundle is read from disk and from the downloaded zip:
   Turn_Records, CSPs, Work_Diffs, and a manifest whose SHA-256 for every file matches the file bytes.
   Two planted secrets, one configured the way ``prepare_startup`` configures them and one shaped like
   an Anthropic key, are in the agent's message and in the written file. Neither appears in the bundle
   (Req 17.5).

Real built Desktop_Client over HTTPS/WSS with a self-signed certificate. The agent is
``tests/unit/fixtures/acp/fake_agent.py``; the LLM is a fake provider; the risk classifier is the
"classifier unavailable" result (HIGH_CRITICAL: DESKTOP_DIFF, 2 s delay before Approve unlocks).

Skipped when Playwright, a Chromium binary, openssl or the desktop build tooling is missing.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import zipfile
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from pydantic import SecretStr

from capme.app import AppParts, build_app
from capme.config import AgentSection, FrontendConfig, Settings
from capme.llm.provider import LLMRequest
from capme.security.redact import MARKER, configure_secrets

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import Browser, expect, sync_playwright  # noqa: E402

REPO = Path(__file__).resolve().parents[3]
DESKTOP = REPO / "src" / "desktop"
FAKE = REPO / "tests" / "unit" / "fixtures" / "acp" / "fake_agent.py"
TOKEN = "playwright-wave6-token-" + "x" * 32
# Fake secrets, built at run time so no secret-shaped literal is in the source.
# CONFIGURED is registered with the redactor the way startup registers settings.secret_values().
CONFIGURED = "e2e-configured-" + uuid4().hex
# PATTERN is not configured anywhere; only the redactor's Anthropic-key pattern can catch it.
PATTERN = "sk-" + "ant-" + "api03-" + uuid4().hex
OLD_TEXT = "old line one\nold line two\n"
NEW_TEXT = f"new line one\nkey={CONFIGURED}\nnew line three\n"
HEADLINE = "The agent changed file a.txt only after the operator approved the write on the desk"
SEGMENT_RE = re.compile(r"^\[segment \d+\] source (\S+): (\".*\")$", re.MULTILINE)
SENTENCE_RE = re.compile(r"The file (\S*a\.txt) was [a-z]+\.")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _chromium() -> str:
    candidates = [shutil.which(n) for n in ("chromium-browser", "chromium", "google-chrome", "google-chrome-stable")]
    candidates.append(str(Path.home() / ".local" / "bin" / "chromium"))
    for found in candidates:
        if found and Path(found).exists():
            return found
    pytest.skip("no Chromium binary on PATH or in ~/.local/bin")


class FactsPresenterProvider:
    """Fake LLM: a CSP whose one claim cites the facts sentence about ``a.txt`` and asserts FILE_CHANGED."""

    def __init__(self) -> None:
        self.requests: list[LLMRequest] = []

    async def stream(self, req: LLMRequest) -> AsyncIterator[str]:
        self.requests.append(req)
        message_id = re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", req.system)
        assert message_id is not None
        title, text = "", ""
        prompt = "\n".join([req.system, *(m.content for m in req.messages)])
        for match in SEGMENT_RE.finditer(prompt):
            candidate = json.loads(match.group(2))
            if SENTENCE_RE.search(candidate):
                title, text = match.group(1), candidate
        sentence = SENTENCE_RE.search(text)
        assert sentence is not None, f"the facts segment has no sentence about a.txt: {prompt[-800:]}"
        start = len(text[: sentence.start()].encode("utf-8"))
        end = start + len(sentence.group(0).encode("utf-8"))
        doc: dict[str, Any] = {
            "epistemic_summary": {
                "earcon_cue": "CHIME_VERIFIED",
                "dominant_derivation": "DIRECT_EXTRACTION",
                "has_unresolved_conflict": False,
            },
            "spoken_projection": {"bluf_headline": HEADLINE, "voice_options_prompt": "", "grammar_triggers": []},
            "csp_version": "1.1.0",
            "message_id": message_id.group(0),
            "provenance_ledger": [{"span_id": "s1", "source_title": title, "byte_start": start, "byte_end": end}],
            "audit_claims": [
                {
                    "statement": "The agent changed a.txt.",
                    "derivation": "DIRECT_EXTRACTION",
                    "cited_span_ids": ["s1"],
                    "fact_assertion": {"kind": "FILE_CHANGED", "subject": sentence.group(1)},
                }
            ],
        }
        raw = json.dumps(doc)
        yield raw[:60]
        yield raw[60:]

    async def complete_text(self, req: LLMRequest) -> str:
        return "plain"


class Server:
    def __init__(
        self, parts: AppParts, port: int, tmp: Path, root: Path, provider: FactsPresenterProvider, settings: Settings
    ) -> None:
        self.parts_settings = settings
        self.parts = parts
        self.port = port
        self.tmp = tmp
        self.root = root
        self.provider = provider

    @property
    def base(self) -> str:
        return f"https://127.0.0.1:{self.port}"


@pytest.fixture(scope="module")
def dist(tmp_path_factory: pytest.TempPathFactory) -> Path:
    vite = DESKTOP / "node_modules" / ".bin" / "vite"
    if not vite.is_file():
        pytest.skip("desktop dependencies are not installed (npm ci in src/desktop)")
    out = tmp_path_factory.mktemp("wave6_desktop_dist")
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
    tmp = tmp_path_factory.mktemp("wave6_server")
    cert, key = tmp / "c.pem", tmp / "k.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key),
         "-out", str(cert), "-days", "1", "-subj", "/CN=127.0.0.1",
         "-addext", "subjectAltName=IP:127.0.0.1"],
        check=True, capture_output=True,
    )
    root = tmp / "root"
    root.mkdir()
    target = root / "a.txt"
    target.write_text(OLD_TEXT)
    request = {
        "sessionId": "fake-session-1",
        "toolCall": {"toolCallId": "tc-1", "kind": "edit", "status": "pending",
                     "rawInput": {"path": str(target), "text": NEW_TEXT}, "locations": [{"path": str(target)}]},
        "options": [
            {"optionId": "accept", "name": "Yes", "kind": "allow_once"},
            {"optionId": "reject", "name": "No", "kind": "reject_once"},
        ],
        "_meta": {"kiro": {"consent": {"capability": "fs_write", "resource": str(target)}}},
    }
    scenario = {"prompts": [{"steps": [
        {"update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text",
                    "text": f"Updating the file with {CONFIGURED} and {PATTERN}."}}},
        {"update": {"sessionUpdate": "tool_call", "toolCallId": "tc-1", "title": "Write a.txt", "kind": "edit",
                    "status": "pending", "rawInput": request["toolCall"]["rawInput"],  # type: ignore[index]
                    "locations": [{"path": str(target)}]}},
        {"permission": request, "expect": {"outcome": "selected", "optionId": "accept"}},
        {"write_file": {"path": str(target), "text": NEW_TEXT, "if_selected": "accept"}},
        {"update": {"sessionUpdate": "tool_call_update", "toolCallId": "tc-1", "status": "completed"}},
        {"update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": " The file is written."}}},
    ], "stop_reason": "end_turn"}]}
    scenario_path = tmp / "scenario.json"
    scenario_path.write_text(json.dumps(scenario))
    kiro = tmp / "kiro"
    kiro.write_text(f"#!/bin/sh\nexec {sys.executable} {FAKE} {scenario_path}\n")
    kiro.chmod(0o755)

    async def classifier_unavailable(_p: Any) -> None:
        return None

    settings = Settings(bearer_token=SecretStr(TOKEN), anthropic_api_key=SecretStr(CONFIGURED))
    provider = FactsPresenterProvider()
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("HOME", str(tmp / "home"))  # write_profile writes under ~/.kiro/agents
        mp.setattr("capme.csp.enrich.risk_answers", classifier_unavailable)
        mp.setattr("capme.agent.stack.risk_answers", classifier_unavailable)
        parts = build_app(
            settings,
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
            yield Server(parts, port, tmp, root, provider, settings)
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


def _bundle_files(directory: Path) -> dict[str, bytes]:
    return {p.relative_to(directory).as_posix(): p.read_bytes() for p in sorted(directory.rglob("*")) if p.is_file()}


def _assert_no_secrets(files: dict[str, bytes], where: str) -> None:
    for name, data in files.items():
        for label, secret in (("configured", CONFIGURED), ("pattern", PATTERN)):
            assert secret.encode() not in data, f"{label} secret in {where}:{name}"
        assert TOKEN.encode() not in data, f"bearer token in {where}:{name}"


def test_session_approval_facts_csp_export_and_verify(browser: Browser, server: Server) -> None:
    ctx = browser.new_context(ignore_https_errors=True, viewport={"width": 1280, "height": 900}, accept_downloads=True)
    page = ctx.new_page()
    target = server.root / "a.txt"
    # What prepare_startup does. It is done here, not in a fixture: tests/conftest.py clears the
    # process-wide registry before every test.
    configure_secrets(server.parts_settings.secret_values())
    try:
        # --- 1. start an Agent_Session from the desk
        page.goto(f"{server.base}/#token={TOKEN}")
        expect(page.get_by_test_id("status")).to_have_text("Connected", timeout=15000)
        page.locator('[data-action="create-project"]').click()
        editor = page.get_by_test_id("project-editor")
        editor.get_by_label("Name", exact=True).fill("e2e")
        editor.get_by_label("Root folder").fill(str(server.root))
        editor.get_by_role("button", name="Save").click()
        expect(page.locator("[data-project-id]")).to_have_count(1, timeout=10000)
        page.locator('[data-action="start-session"]').click()
        expect(page.get_by_test_id("session-view")).to_be_visible(timeout=20000)
        page.get_by_label("Prompt").fill("update a.txt")
        page.get_by_role("button", name="Send prompt").click()
        timeline = page.get_by_test_id("timeline")
        expect(timeline).to_contain_text("update a.txt", timeout=15000)
        expect(timeline).to_contain_text("Updating the file with", timeout=15000)

        # --- 2. the approval card shows the real diff; nothing is written before Approve
        card = page.get_by_test_id("approval-card")
        expect(card).to_be_visible(timeout=15000)
        expect(card).to_contain_text("a.txt")
        before, after = card.locator(".diff-before"), card.locator(".diff-after")
        expect(before).to_contain_text("old line one")
        expect(before).to_contain_text("old line two")
        expect(after).to_contain_text("new line one")
        expect(after).to_contain_text("new line three")
        assert target.read_text() == OLD_TEXT
        confirm = card.locator('[data-action="confirm"]')
        expect(confirm).to_be_enabled(timeout=8000)
        confirm.click()
        expect(page.get_by_test_id("approval-card")).to_have_count(0, timeout=10000)
        expect(timeline).to_contain_text("APPROVED", timeout=10000)
        expect(timeline).to_contain_text("The file is written.", timeout=15000)
        expect(page.get_by_test_id("status-label")).to_have_text("Idle", timeout=15000)
        assert target.read_text() == NEW_TEXT  # the agent wrote it after the approval

        # --- 3. Turn_Facts and the Presenter CSP in DEEP_AUDIT_DESKTOP
        panel = page.get_by_test_id("facts")
        expect(panel).to_be_visible(timeout=10000)
        expect(panel).to_contain_text("Files changed1")
        csp = page.get_by_test_id("csp-render")
        expect(csp).to_be_visible(timeout=20000)
        expect(csp).to_have_attribute("data-cell", "DEEP_AUDIT_DESKTOP")
        expect(csp).to_contain_text(HEADLINE)
        span = csp.locator('[data-span-id="s1"]')
        expect(span).to_contain_text("facts/")  # the span names its source
        span.hover()  # hovering shows the cited source bytes (Req 14.2)
        expect(csp.locator(".verbatim")).to_contain_text("a.txt was modified.")
        assert len(server.provider.requests) == 1
        # the Presenter was asked about the facts of this turn only
        assert any("a.txt was" in m.content for m in server.provider.requests[0].messages)
        # and no planted secret reached the LLM provider
        prompt = "\n".join([server.provider.requests[0].system, *(m.content for m in server.provider.requests[0].messages)])
        assert CONFIGURED not in prompt and PATTERN not in prompt

        # --- 4. export from the audit page and verify the Audit_Bundle
        page.locator('[data-action="audit"]').click()
        audit = page.get_by_test_id("audit-page")
        expect(audit).to_be_visible(timeout=10000)
        audit.locator('[data-action="export-bundle"]').click()
        expect(audit.get_by_test_id("export-result")).to_have_attribute("data-verified", "true", timeout=15000)
        with page.expect_download() as dl:
            audit.get_by_test_id("export-download").click()
        downloaded = Path(server.tmp / "downloaded.zip")
        dl.value.save_as(downloaded)

        exports = server.tmp / "data" / "exports"
        directory = next(b for b in sorted(exports.iterdir()) if b.is_dir())
        assert dl.value.suggested_filename == directory.name + ".zip"
        files = _bundle_files(directory)

        records = [n for n in files if n.startswith("records/")]
        csps = [n for n in files if n.startswith("csps/")]
        diffs = [n for n in files if n.startswith("workdiffs/")]
        sources = [n for n in files if n.startswith("sources/")]
        assert len(records) == 1 and len(csps) == 1 and len(diffs) >= 1 and sources
        assert "manifest.json" in files and "ledger.json" in files

        # manifest: the SHA-256 of every other file, and nothing else
        manifest = json.loads(files["manifest.json"])
        assert set(manifest["files"]) == set(files) - {"manifest.json"}
        for name, digest in manifest["files"].items():
            assert hashlib.sha256(files[name]).hexdigest() == digest, name

        # contents: the CSP of the turn, its cited facts snapshot, and the Work_Diff of a.txt
        csp_doc = json.loads(files[csps[0]])
        assert csp_doc["spoken_projection"]["bluf_headline"] == HEADLINE
        assert csp_doc["provenance_ledger"][0]["source_title"].startswith("facts/")
        assert csp_doc["audit_claims"][0]["statement"] == "The agent changed a.txt."
        record_lines = [json.loads(line) for line in files[records[0]].splitlines()]
        assert record_lines[0]["type"] == "header" and len(record_lines) > 1
        assert "Updating the file with" in files[records[0]].decode()
        diff_doc = json.loads(files[diffs[0]])
        assert "a.txt" in json.dumps(diff_doc)
        assert any(b"a.txt was" in files[s] for s in sources)

        # secrets: none in any file, but the redaction marker shows the values were there to remove
        _assert_no_secrets(files, "directory")
        assert any(MARKER.encode() in data for data in files.values())

        # the CLI agrees, and the downloaded zip holds the same bytes
        done = subprocess.run([sys.executable, "-m", "capme.audit", "verify", str(directory)],
                              capture_output=True, text=True, check=False)
        assert done.returncode == 0 and done.stdout.strip() == "OK", done.stderr
        with zipfile.ZipFile(downloaded) as zf:
            zipped = {n.split("/", 1)[1]: zf.read(n) for n in zf.namelist() if not n.endswith("/")}
        assert zipped == files
        _assert_no_secrets(zipped, "zip")
    finally:
        ctx.close()
