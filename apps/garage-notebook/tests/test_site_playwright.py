"""The exported site in a real browser: the play button, the keys, the links without a script, the headers.

One heavy job: it starts Chromium. Run it on its own (see the memory notes in the repository's rules).
"""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Iterator
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from notebook import export_site

playwright = pytest.importorskip("playwright.sync_api")


class Handler(SimpleHTTPRequestHandler):
    """Serves the export with the headers vercel.json gives every file."""

    rules: list[dict[str, Any]] = []

    def end_headers(self) -> None:
        path = self.path.split("?", 1)[0]
        for rule in self.rules:
            if re.fullmatch(rule["source"], path):
                for header in rule["headers"]:
                    self.send_header(header["key"], header["value"])
        super().end_headers()

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - quiet
        pass


@pytest.fixture(scope="module")
def served(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    root = tmp_path_factory.mktemp("site")
    source = tmp_path_factory.mktemp("source")
    (source / "audio/joinery-mallet").mkdir(parents=True)
    (source / "audio/joinery-mallet/03.mp3").write_bytes(b"this is not an audio file")
    mp = pytest.MonkeyPatch()
    mp.setattr(export_site, "SITE_DIR", source)
    mp.setattr(export_site, "AUDIO_SRC", source / "audio")
    shutil_static = export_site.STATIC_DIR  # the script still comes from the repository
    mp.setattr(export_site, "STATIC_DIR", shutil_static)
    try:
        export_site.export_site(root, capme_build=export_site.CAPME_BUILD)
    finally:
        mp.undo()
    Handler.rules = json.loads((root / "vercel.json").read_text(encoding="utf-8"))["headers"]
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, directory=str(root)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    with playwright.sync_playwright() as p:
        try:
            b = p.chromium.launch(args=["--no-sandbox"])
        except Exception as exc:  # the browser is not installed
            pytest.skip(f"no browser: {exc}")
        yield b
        b.close()


@pytest.fixture
def page(browser: Any) -> Iterator[Any]:
    context = browser.new_context()
    page = context.new_page()
    page.problems = []
    page.on("console", lambda m: page.problems.append(m.text) if m.type in ("error", "warning") else None)
    page.on("pageerror", lambda e: page.problems.append(str(e)))
    yield page
    context.close()


def test_play_steps_through_every_run_and_stops_at_the_last(served: str, page: Any) -> None:
    page.goto(f"{served}/gada/run/1.html")
    page.select_option("#replay-speed", "16")
    page.click("#replay-play")
    page.wait_for_url("**/gada/run/20.html", timeout=30_000)
    page.locator("#replay-status").filter(has_text="End of the recording").wait_for(timeout=10_000)  # a string of script would break the page's own policy
    assert page.inner_text("#replay-play") == "▶ Play"
    assert page.locator("#replay a:has-text('Next run')").count() == 0, "no next link on the last run"
    assert page.problems == [], page.problems


def test_pause_stops_the_replay(served: str, page: Any) -> None:
    page.goto(f"{served}/mallet/run/1.html")
    page.select_option("#replay-speed", "4")
    page.click("#replay-play")
    page.wait_for_url("**/mallet/run/2.html", timeout=10_000)
    page.click("#replay-play")
    assert "Paused" in page.inner_text("#replay-status")
    here = page.url
    page.wait_for_timeout(2500)
    assert page.url == here


def test_a_clip_that_cannot_be_played_does_not_stop_the_replay(served: str, page: Any) -> None:
    page.goto(f"{served}/mallet/run/2.html")
    assert page.get_attribute("#replay", "data-audio") == ""
    page.evaluate("sessionStorage.clear()")
    page.goto(f"{served}/mallet/run/3.html")
    assert page.get_attribute("#replay", "data-audio") == "../../audio/joinery-mallet/03.mp3"
    page.select_option("#replay-speed", "16")
    page.click("#replay-play")
    page.wait_for_url("**/mallet/run/4.html", timeout=15_000)


def test_keys_step_and_toggle(served: str, page: Any) -> None:
    page.goto(f"{served}/gada/run/5.html")
    page.keyboard.press("ArrowRight")
    page.wait_for_url("**/gada/run/6.html")
    page.keyboard.press("ArrowLeft")
    page.wait_for_url("**/gada/run/5.html")
    page.keyboard.press(" ")
    assert "Playing" in page.inner_text("#replay-status")
    page.keyboard.press(" ")
    assert "Paused" in page.inner_text("#replay-status")


def test_without_a_script_the_links_still_step_through_the_runs(browser: Any, served: str) -> None:
    context = browser.new_context(java_script_enabled=False)
    page = context.new_page()
    page.goto(f"{served}/mallet/run/1.html")
    for expected in range(2, 6):
        page.click("#replay a:has-text('Next run')")
        page.wait_for_url(f"**/mallet/run/{expected}.html")
    page.click("a:has-text('Handle joint')")
    page.wait_for_url("**/mallet/run/7.html")
    context.close()


def test_the_pages_show_what_the_replay_is_and_load_nothing_from_elsewhere(browser: Any, served: str) -> None:
    context = browser.new_context()
    page = context.new_page()
    requested: list[str] = []
    page.on("request", lambda r: requested.append(r.url))
    page.goto(f"{served}/mallet/run/19.html")
    assert "Recorded replay, no live model calls, numbers illustrative." in page.inner_text("#site-footer")
    assert "Illustrative placeholder numbers" in page.inner_text("#site-notice")
    assert "sissoo before the change" in page.inner_text("body")
    assert {url.split("/")[2] for url in requested} == {served.split("//")[1]}
    context.close()


def test_the_landing_page_links_to_both_demos(served: str, page: Any) -> None:
    page.goto(f"{served}/index.html")
    page.click("a:has-text('Mallet')")
    page.wait_for_url("**/mallet/index.html")
    assert "Start the replay at run 1" in page.inner_text("main")
    page.click("a:has-text('Start the replay at run 1')")
    page.wait_for_url("**/mallet/run/1.html")
    assert page.problems == [], page.problems


# ---- Demo 3: the CAPME audit page over the recorded mallet session ---------------------------------------------------------

capme_built = pytest.mark.skipif(not (export_site.CAPME_BUILD / "index.html").is_file(), reason="Demo 3 is not built")


@capme_built
def test_demo_3_opens_from_the_landing_page_and_shows_what_it_is(served: str, page: Any) -> None:
    page.goto(f"{served}/index.html")
    page.click("a:has-text('CAPME audit')")
    page.wait_for_url("**/capme/index.html")
    page.locator("[data-testid=audit-page]").wait_for()
    assert "Recorded replay, no live model calls, numbers illustrative." in page.inner_text("[data-testid=site-footer]")
    notice = page.inner_text("[data-testid=site-notice]")
    assert "Illustrative placeholder numbers" in notice and "Event log head" in notice and "25 events" not in notice
    assert page.locator("[data-testid=audit-turn-row]").count() == 25 and page.locator("[data-testid=audit-ledger-row]").count() == 25
    assert page.problems == [], page.problems


@capme_built
def test_demo_3_a_link_opens_the_turn_with_the_conflict(served: str, page: Any) -> None:
    page.goto(f"{served}/capme/index.html")
    page.click("button:has-text('Turn 19: a real conflict')")
    page.locator("[data-testid=turn-audit]").wait_for()
    assert "Opened from a link: turn 19" in page.inner_text("[data-testid=audit-target]")
    assert "Turn 19: 1 record lines" in page.inner_text("[data-testid=turn-audit]")


@capme_built
def test_demo_3_claim_to_span_to_the_bytes_it_rests_on(served: str, page: Any) -> None:
    page.goto(f"{served}/capme/index.html")
    page.locator("[data-testid=audit-ledger-row]").nth(18).locator("button").click()
    page.locator("[data-testid=csp-audit]").wait_for()
    claim = page.locator("[data-testid=audit-claim]", has_text="says it was sissoo before the change")
    assert "CONFLICT_DETECTED" in claim.inner_text()
    claim.locator("button").first.click()
    shown = page.locator("[data-testid=span-bytes]")
    shown.wait_for()
    assert shown.inner_text().strip() != "" and shown.get_attribute("data-source-id").startswith("voice:narration:")
    assert page.problems == [], page.problems


@capme_built
def test_demo_3_the_engine_check_run(served: str, page: Any) -> None:
    page.goto(f"{served}/capme/index.html")
    page.click("button:has-text('Check run for run 19')")
    check = page.locator("[data-testid=check-audit]")
    check.wait_for()
    assert "passed, exit 0" in check.inner_text() and "validator accepted run 19" in page.inner_text("[data-testid=check-output]")


@capme_built
def test_demo_3_the_approved_profile_change_and_its_hashes(served: str, page: Any) -> None:
    page.goto(f"{served}/capme/index.html")
    page.click("button:has-text('Turn 25: the profile change you approved')")
    turn = page.locator("[data-testid=turn-audit]")
    turn.wait_for()
    assert page.locator("[data-testid=decision]").inner_text() == "approved"
    assert "audit_ui" in page.inner_text("[data-testid=permission]")
    assert "approved (approve)" in page.locator("[data-testid=audit-request]").inner_text()
    hashes = [e.inner_text() for e in page.locator("[data-testid=diff-hash]").all()]
    assert len(hashes) >= 2 and all(len(h) == 64 for h in hashes)
    page.click("button:has-text('The diff hash of that approval')")
    page.locator("[data-testid=diff-entry][data-target=true]").first.wait_for()


@capme_built
def test_demo_3_model_items_are_listed_as_stored_without_asking(served: str, page: Any) -> None:
    page.goto(f"{served}/capme/index.html")
    page.click("button:has-text('an item the model proposed')")
    page.locator("[data-testid=audit-ungated]").first.wait_for()
    assert "checked by code" in page.locator("[data-testid=audit-ungated]").first.inner_text()


@capme_built
def test_demo_3_cannot_export_or_delete(served: str, page: Any) -> None:
    page.goto(f"{served}/capme/index.html")
    page.click("button[data-action=export-bundle]")
    assert "read-only" in page.locator("[data-testid=audit-error]").inner_text()
    page.click("button[data-action=delete-session]")
    page.click("button[data-action=confirm-delete]")
    assert "read-only" in page.locator("[data-testid=audit-error]").inner_text()
    assert page.locator("[data-testid=audit-turn-row]").count() == 25, "nothing was deleted"


@capme_built
def test_demo_3_loads_only_from_its_own_site(browser: Any, served: str) -> None:
    context = browser.new_context()
    page = context.new_page()
    requested: list[str] = []
    problems: list[str] = []
    page.on("request", lambda r: requested.append(r.url))
    page.on("console", lambda m: problems.append(m.text) if m.type in ("error", "warning") else None)
    page.goto(f"{served}/capme/index.html")
    page.locator("[data-testid=audit-page]").wait_for()
    assert {url.split("/")[2] for url in requested} == {served.split("//")[1]}
    assert any(url.endswith("/capme/data/fixture.json") for url in requested)
    assert problems == [], problems
    context.close()


def test_the_stage_moves_the_phone_and_the_desktop_together_under_the_real_headers(served: str, page: Any) -> None:
    page.goto(f"{served}/hammer/stage.html")
    frame = page.frame_locator("#desk")
    frame.locator("h1").first.wait_for()  # the audit page is allowed to load in the frame
    page.click(".step[data-step='3']")
    assert page.locator("#ph-3").is_visible() and not page.locator("#ph-1").is_visible()
    frame.locator("h1:has-text('run 2')").wait_for()
    page.click(".tab[data-tab=events]")
    frame.locator("h1").first.wait_for()
    page.keyboard.press("ArrowRight")
    assert page.locator("#ph-4").is_visible()
    page.select_option("#speed", "4")
    page.click("#play")
    page.locator("#ph-10").wait_for(state="visible", timeout=30_000)  # a string of script would break the page's own policy
    page.locator("#status").filter(has_text="Paused").wait_for(timeout=15_000)
    assert page.problems == [], page.problems
