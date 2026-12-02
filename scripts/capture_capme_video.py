"""Record the CAPME demo video (about 35 seconds, no audio) and write the matching narration.

    .venv/bin/python scripts/capture_capme_video.py

Starts its own throwaway backend (HTTPS, self-signed certificate, a fake ACP agent, a fake Presenter model, a
temporary data folder and a temporary HOME) and drives the built Desktop_Client with Chromium. The agent turn
(project, prompt, approval) is run first and is cut from the video. The video shows the result: the phone view,
the deep audit of the answer, the generated report with its checked summary, and the drill-down to evidence. It
does not touch a running backend, ``data/`` or the real HOME. The agent's work is a scripted edit of one invented
file; the approval, the evidence check (the local ``tev1`` classifier), the report and the audit pages are the
real software. Writes docs/media/capme/video/capme.mp4 and narration.md.

Needs Ollama serving ``tev1`` on localhost for the evidence check.
"""
from __future__ import annotations

import base64
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from playwright.sync_api import expect, sync_playwright
from pydantic import SecretStr

sys.path.insert(0, str(Path(__file__).resolve().parent))
import video_lib as v  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
REAL_HOME = Path.home()  # captured before the script points HOME at a temp folder for the backend
DESKTOP = REPO / "src" / "desktop"
FAKE = REPO / "tests" / "unit" / "fixtures" / "acp" / "fake_agent.py"
OUT = REPO / "docs" / "media" / "capme" / "video"
PHONE = REPO / "docs" / "media" / "capme" / "phone-3-projects.png"
W, H = 1600, 900

TOKEN = secrets.token_hex(24)  # a new random token for each run; it never leaves this process
ROOT = Path("/tmp/harbour-app")
FILE = ROOT / "release-notes.md"
OLD_TEXT = "# Harbour app release notes\n\nVersion: 1.2\nStatus: draft\n"
NEW_TEXT = "# Harbour app release notes\n\nVersion: 1.3\nStatus: ready for review\nFixed: the login timeout\n"
HEADLINE = "The agent updated the release notes, and only after you approved the change"
PROMPT = "Update the release notes for version 1.3 and mark them ready for review"
SEGMENT_RE = re.compile(r"^\[segment \d+\] source (\S+): (\".*\")$", re.MULTILINE)
SENTENCE_RE = re.compile(r"The file (\S*release-notes\.md) was [a-z]+\.")


class DemoPresenter:
    """A fake Presenter model: one CSP whose claim restates the facts sentence about the edited file."""

    async def stream(self, req: Any) -> AsyncIterator[str]:
        message_id = re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", req.system)
        assert message_id is not None
        title, text = "", ""
        prompt = "\n".join([req.system, *(m.content for m in req.messages)])
        for match in SEGMENT_RE.finditer(prompt):
            candidate = json.loads(match.group(2))
            if SENTENCE_RE.search(candidate):
                title, text = match.group(1), candidate
        sentence = SENTENCE_RE.search(text)
        assert sentence is not None, "the facts have no sentence about the edited file"
        start = len(text[: sentence.start()].encode("utf-8"))
        end = start + len(sentence.group(0).encode("utf-8"))
        doc = {
            "epistemic_summary": {"earcon_cue": "CHIME_VERIFIED", "dominant_derivation": "DIRECT_EXTRACTION",
                                  "has_unresolved_conflict": False},
            "spoken_projection": {"bluf_headline": HEADLINE, "voice_options_prompt": "", "grammar_triggers": []},
            "csp_version": "1.1.0",
            "message_id": message_id.group(0),
            "provenance_ledger": [{"span_id": "s1", "source_title": title, "byte_start": start, "byte_end": end}],
            "audit_claims": [{"statement": sentence.group(0),
                              "derivation": "DIRECT_EXTRACTION", "cited_span_ids": ["s1"],
                              "fact_assertion": {"kind": "FILE_CHANGED", "subject": sentence.group(1)}}],
        }
        raw = json.dumps(doc)
        yield raw[:60]
        yield raw[60:]

    async def complete_text(self, req: Any) -> str:
        if req.system.startswith("You write the catch-up"):
            return self._narrative(req.messages[0].content)
        return "plain"

    @staticmethod
    def _narrative(content: str) -> str:
        """Three claims about the records. The third is not supported by any record, on purpose."""
        turn = int(re.search(r"L(\d+): .*changed 1 file", content).group(1))  # type: ignore[union-attr]
        return json.dumps({
            "provenance_ledger": [{"span_id": "s1", "line": turn}],
            "audit_claims": [
                {"statement": "One file changed, release-notes.md.", "cited_span_ids": ["s1"],
                 "fact_assertion": {"kind": "FILE_CHANGED", "subject": str(FILE)}},
                {"statement": "The user asked to update the release notes for version 1.3.",
                 "cited_span_ids": ["s1"]},
                {"statement": "The new version was published to the app store.", "cited_span_ids": ["s1"]},
            ],
        })


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _start_backend(tmp: Path, dist: Path) -> tuple[Any, int]:
    import uvicorn

    from capme.app import build_app
    from capme.config import AgentSection, FrontendConfig, Settings

    cert, key = tmp / "c.pem", tmp / "k.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out",
                    str(cert), "-days", "1", "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1"],
                   check=True, capture_output=True)
    shutil.rmtree(ROOT, ignore_errors=True)
    ROOT.mkdir(parents=True)
    FILE.write_text(OLD_TEXT)
    raw_input = {"path": str(FILE), "text": NEW_TEXT}
    request = {
        "sessionId": "demo-session-1",
        "toolCall": {"toolCallId": "tc-1", "kind": "edit", "status": "pending", "rawInput": raw_input,
                     "locations": [{"path": str(FILE)}]},
        "options": [{"optionId": "accept", "name": "Yes", "kind": "allow_once"},
                    {"optionId": "reject", "name": "No", "kind": "reject_once"}],
        "_meta": {"kiro": {"consent": {"capability": "fs_write", "resource": str(FILE)}}},
    }
    scenario = {"prompts": [{"steps": [
        {"update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text":
                    "I will update the release notes for version 1.3 and mark them ready for review."}}},
        {"update": {"sessionUpdate": "tool_call", "toolCallId": "tc-1", "title": "Write release-notes.md",
                    "kind": "edit", "status": "pending", "rawInput": raw_input,
                    "locations": [{"path": str(FILE)}]}},
        {"permission": request, "expect": {"outcome": "selected", "optionId": "accept"}},
        {"write_file": {"path": str(FILE), "text": NEW_TEXT, "if_selected": "accept"}},
        {"update": {"sessionUpdate": "tool_call_update", "toolCallId": "tc-1", "status": "completed"}},
        {"update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text",
                    "text": " The release notes are updated."}}},
    ], "stop_reason": "end_turn"}]}
    scenario_path = tmp / "scenario.json"
    scenario_path.write_text(json.dumps(scenario))
    kiro = tmp / "kiro"
    kiro.write_text(f"#!/bin/sh\nexec {sys.executable} {FAKE} {scenario_path}\n")
    kiro.chmod(0o755)

    parts = build_app(Settings(bearer_token=SecretStr(TOKEN)), l3_path=tmp / "data" / "capme_l3.db",
                      tick_interval_s=None, provider=DemoPresenter(),  # type: ignore[arg-type]
                      static_dir=dist, agent_enabled=True, jev_enabled=True,
                      frontend=FrontendConfig(agent=AgentSection(kiro_bin=str(kiro))))
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(parts.asgi, host="127.0.0.1", port=port, ssl_certfile=str(cert),
                                           ssl_keyfile=str(key), log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(200):
        if server.started:
            return server, port
        time.sleep(0.05)
    raise RuntimeError("backend did not start")


ZOOM = ("document.addEventListener('DOMContentLoaded',()=>{const s=document.createElement('style');"
        "s.textContent='#root{zoom:1.3}';document.head.appendChild(s)})")


def _run() -> int:
    tmp = Path("/tmp/capme-demo-run")
    shutil.rmtree(tmp, ignore_errors=True)
    (tmp / "home").mkdir(parents=True)
    dist = tmp / "dist"
    print("building the desktop client ...")
    subprocess.run([str(DESKTOP / "node_modules" / ".bin" / "vite"), "build", "--outDir", str(dist),
                    "--emptyOutDir"], cwd=DESKTOP, check=True, capture_output=True)
    OUT.mkdir(parents=True, exist_ok=True)
    raw = Path("/tmp/capme-video-raw")
    shutil.rmtree(raw, ignore_errors=True)
    phone_uri = "data:image/png;base64," + base64.b64encode(PHONE.read_bytes()).decode()

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=str(REAL_HOME / ".local" / "bin" / "chromium"),
                                    args=["--no-sandbox"])
        # tev1 runs on this CPU, so give each classifier call the longer timeout the live setup uses.
        from capme.jev.callsites import CALL_SITES, classifier_ready
        for site in CALL_SITES:
            os.environ.setdefault(f"CAPME_JEV_TIMEOUT_{site.upper()}_MS", "20000")
        os.environ["HOME"] = str(tmp / "home")  # the backend writes agent profiles under HOME; keep it away from yours
        server, port = _start_backend(tmp, dist)
        base = f"https://127.0.0.1:{port}"
        ctx = browser.new_context(ignore_https_errors=True, viewport={"width": W, "height": H},
                                  record_video_dir=str(raw), record_video_size={"width": W, "height": H},
                                  accept_downloads=True)
        page = ctx.new_page()
        created = time.monotonic()
        v.install(page)
        page.add_init_script(ZOOM)
        page.goto(f"{base}/#token={TOKEN}")
        expect(page.get_by_test_id("status")).to_have_text("Connected", timeout=20000)

        # --- setup, cut from the video: one project, one prompt, one approval, one finished turn
        page.locator('[data-action="create-project"]').click()
        editor = page.get_by_test_id("project-editor")
        editor.get_by_label("Name", exact=True).fill("Harbour app")
        editor.get_by_label("Root folder").fill(str(ROOT))
        editor.get_by_role("button", name="Save").click()
        expect(page.locator("[data-project-id]")).to_have_count(1, timeout=10000)
        page.locator('[data-action="start-session"]').click()
        expect(page.get_by_test_id("session-view")).to_be_visible(timeout=20000)
        # CAPME refuses to start an agent when less than 2 GiB is free, and tev1 needs about 1.3 GiB. So the
        # classifier is started only now, after the agent process exists.
        subprocess.Popen(["systemd-run", "--user", "--scope", "-q", "-p", "MemoryMax=3G", "-p", "MemorySwapMax=0",
                          str(REAL_HOME / ".local" / "bin" / "ollama"), "serve"],
                         env={**os.environ, "HOME": str(REAL_HOME)},
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        for _ in range(360):
            if classifier_ready():
                break
            time.sleep(0.5)
        else:
            print("WARNING: the classifier is not ready; claims will show as unverified")
        page.get_by_label("Prompt").fill(PROMPT)
        page.get_by_role("button", name="Send prompt").click()
        confirm = page.get_by_test_id("approval-card").locator('[data-action="confirm"]')
        expect(confirm).to_be_enabled(timeout=40000)
        confirm.click()
        expect(page.get_by_test_id("status-label")).to_have_text("Idle", timeout=30000)
        csp = page.get_by_test_id("csp-render")
        expect(csp).to_be_visible(timeout=40000)
        expect(csp).to_contain_text("DIRECT_EXTRACTION", timeout=40000)
        assert FILE.read_text() == NEW_TEXT

        # --- the video starts here
        v.show_card(page, v.card_html("CAPME", "One payload. The right form for where you are."))
        page.wait_for_timeout(900)
        tl = v.Timeline(wps=3.0, pad=0.4)
        trim = tl.t0 - created - 0.2

        with tl.scene("idea", "CAPME turns one structured payload into the right form for wherever you are.", 4.0):
            pass

        with tl.scene("phone", "On the phone it is the short version: a spoken headline, a sound, one tap.", 5.0):
            v.show_card(page, v.phone_card_html(phone_uri, [("Short.", "Spoken."), ("A sound,", "one tap."),
                                                            ("Wherever", "you are.")]))

        with tl.scene("deep-audit", "At the desk, the same payload opens in full: every claim, how it was "
                      "derived, and the exact source behind it.", 6.0) as sc:
            v.hide_card(page)
            csp.evaluate("e => e.scrollIntoView({block: 'center', behavior: 'instant'})")
            sc.wait_until(1.2)
            span = csp.locator('[data-span-id="s1"]')
            box = span.bounding_box()
            if box is not None:
                v.move_to(page, box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
                span.hover()

        with tl.scene("report", "Then it writes the report. Each line is checked against the records, "
                      "unsupported claims are dropped, and every line links back to its evidence.", 8.0) as sc:
            v.click(page, page.get_by_role("button", name="Projects", exact=True).first, pause=0.1)
            v.click(page, page.locator('[data-action="report"]').first, pause=0.1)
            generate = page.get_by_role("button", name="Generate report")
            expect(generate).to_be_visible(timeout=10000)
            v.click(page, generate, pause=0.1)
            check = page.get_by_text("Checked against stored records")
            expect(check).to_be_visible(timeout=20000)
            check.evaluate("e => { e.scrollIntoView({block: 'center', behavior: 'smooth'}); "
                           "e.parentElement.classList.add('__pulse'); }")

        with tl.scene("evidence", "Open any line, and you land in the full audit, at the exact turn. Short where you "
                      "are, deep when you need it.", 6.0) as sc:
            page.wait_for_timeout(600)  # let the smooth scroll from the last scene finish
            page.evaluate("() => window.scrollTo({top: 0, behavior: 'instant'})")
            turn = page.get_by_role("button", name="Open turn").first
            expect(turn).to_be_visible(timeout=10000)
            v.click(page, turn, pause=0.1)
            try:
                expect(page.get_by_test_id("audit-page")).to_be_visible(timeout=10000)
            except AssertionError:
                page.screenshot(path="/tmp/capme-fail.png")
                raise
            page.wait_for_timeout(500)

        end = tl.now()
        page.wait_for_timeout(500)
        video_path = Path(page.video.path())
        ctx.close()
        browser.close()
        server.should_exit = True
        subprocess.run(["pkill", "-f", "[o]llama serve"], check=False)

    mp4 = OUT / "capme.mp4"
    v.to_mp4(video_path, mp4, trim_start=max(0.0, trim))
    v.write_narration(OUT / "narration.md", "CAPME",
                      "The project, file and release-notes text are invented and the coding agent is scripted. "
                      "The approval, the evidence check, the report and the audit pages are the real software.",
                      tl.scenes)
    print(f"video {mp4} ({end:.0f} s of scenes)")
    return 0


def main() -> int:
    try:
        return _run()
    finally:
        subprocess.run(["pkill", "-f", "[o]llama serve"], check=False)  # never leave the classifier running


if __name__ == "__main__":
    raise SystemExit(main())
