"""Record the Garage Lab Notebook demo video (30 seconds, no audio) and write the matching narration.

    PYTHONPATH=apps/garage-notebook .venv/bin/python apps/garage-notebook/app.py export-site /tmp/garage-site
    .venv/bin/python scripts/capture_garage_video.py [--site /tmp/garage-site]

Reads only the exported replay site (a recorded session, no model calls, no network) and the real phone
screenshot docs/media/garage/phone-main-0.4.0.png. Writes docs/media/garage/video/garage-notebook.mp4 and
narration.md.
"""
from __future__ import annotations

import argparse
import functools
import http.server
import shutil
import socket
import sys
import threading
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
import video_lib as v  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "docs" / "media" / "garage" / "video"
PHONE = REPO / "docs" / "media" / "garage" / "phone-main-0.4.0.png"
W, H = 1600, 900


def _serve(directory: Path) -> tuple[http.server.ThreadingHTTPServer, int]:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = int(s.getsockname()[1])

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args: object) -> None:
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), functools.partial(Quiet, directory=str(directory)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, port


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--site", default="/tmp/garage-site")
    args = ap.parse_args()
    site = Path(args.site)
    if not (site / "hammer" / "stage.html").is_file():
        print("export the site first (see the docstring)", file=sys.stderr)
        return 1
    shutil.copyfile(PHONE, site / "_phone.png")
    server, port = _serve(site)
    base = f"http://127.0.0.1:{port}"
    raw = Path("/tmp/garage-video-raw")
    shutil.rmtree(raw, ignore_errors=True)
    OUT.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=str(Path.home() / ".local" / "bin" / "chromium"),
                                    args=["--no-sandbox"])
        ctx = browser.new_context(viewport={"width": W, "height": H}, record_video_dir=str(raw),
                                  record_video_size={"width": W, "height": H})
        page = ctx.new_page()
        created = time.monotonic()
        v.install(page)
        page.goto(f"{base}/hammer/stage.html#2")
        page.wait_for_selector("#stage")
        v.show_card(page, v.phone_card_html("/_phone.png", [
            ("Talk.", "Hands full."), ("Kept", "word for word."), ("Checked", "by code.")]))
        page.wait_for_timeout(900)  # the first card is fully on screen before the clock starts
        tl = v.Timeline(wps=3.0, pad=0.4)
        trim = tl.t0 - created - 0.2

        steps = page.locator(".step")
        desk = page.query_selector("#desk").content_frame()

        with tl.scene("phone", "Hands full in the workshop? Just talk to your phone.", 3.4):
            pass

        with tl.scene("plan", "Ask for a plan, even garbled. Hamel becomes hammer, and you get clear steps, "
                      "labelled as advice.", 4.5) as sc:
            v.hide_card(page)
            sc.wait_until(0.8)
            v.click(page, steps.nth(1), pause=0.1)
            sc.wait_until(2.2)
            v.smooth_scroll(desk, 300, 1.6)

        with tl.scene("record", "Say sizes in inches. They are filed in metric too, each tied to your exact "
                      "words.", 4.5) as sc:
            v.click(page, steps.nth(2), pause=0.1)
            sc.wait_until(1.8)
            v.smooth_scroll(desk, 760, 2.2)

        with tl.scene("flag", "Say something off, a hundred inch handle, or contradict yourself, and it flags "
                      "it.", 6.0) as sc:
            v.click(page, steps.nth(4), pause=0.1)
            sc.wait_until(2.6)
            v.click(page, steps.nth(8), pause=0.1)

        with tl.scene("desk", "One payload. Spoken and glanceable on the phone, full audit on the desk.", 6.0) as sc:
            v.show_card(page, v.card_html("The same record", "On the desk: every value, traced"))
            page.wait_for_timeout(700)
            page.goto(f"{base}/capme/index.html?demo=hammer")
            page.wait_for_load_state("networkidle")
            v.hide_card(page)
            sc.wait_until(2.6)
            v.click(page, page.get_by_role("button", name="Turn 7: a real conflict the engine found"), pause=0.1)

        end = tl.now()
        page.wait_for_timeout(500)
        video_path = Path(page.video.path())
        ctx.close()
        browser.close()
    server.shutdown()

    mp4 = OUT / "garage-notebook.mp4"
    v.to_mp4(video_path, mp4, trim_start=max(0.0, trim))
    v.write_narration(OUT / "narration.md", "Garage Lab Notebook",
                      "A 30 second cut of the recorded hammer session. The first sentences are the owner's own "
                      "words from the phone. The sanding numbers are made up.", tl.scenes)
    print(f"video {mp4} ({end:.0f} s of scenes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
