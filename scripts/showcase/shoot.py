#!/usr/bin/env python3
"""Serve showcase/dist on a free local port and photograph pages, for checking the build.

    .venv/bin/python scripts/showcase/shoot.py capme/desk.html [more paths ...] [--click SELECTOR ...]

Writes /tmp/showcase-shots/NN.png and prints the console errors and the page text.
"""
from __future__ import annotations

import argparse
import functools
import http.server
import socket
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

DIST = Path(__file__).resolve().parents[2] / "showcase" / "dist"
import time as _t
OUT = Path("/tmp/showcase-shots") / _t.strftime("%H%M%S")


def serve() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = int(s.getsockname()[1])
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(DIST))
    handler.log_message = lambda *a, **k: None  # type: ignore[assignment]
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return port


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--steps", default="", help="semicolon-separated actions: click:SEL | wait:MS | shot | text | js:CODE")
    ap.add_argument("--size", default="1600x1000")
    a = ap.parse_args()
    w, h = (int(x) for x in a.size.split("x"))
    OUT.mkdir(parents=True, exist_ok=True)
    port = serve()
    n = 0
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=str(Path.home() / ".local/bin/chromium"), args=["--no-sandbox"])
        for path in a.paths:
            page = b.new_page(viewport={"width": w, "height": h})
            errors: list[str] = []
            page.on("console", lambda m: errors.append(m.text) if m.type in ("error", "warning") else None)
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"http://127.0.0.1:{port}/{path}")
            page.wait_for_timeout(3000)
            for step in [s for s in a.steps.split(";") if s.strip()]:
                kind, _, arg = step.strip().partition(":")
                if kind == "click":
                    page.locator(arg).first.click()
                    page.wait_for_timeout(1500)
                elif kind == "wait":
                    page.wait_for_timeout(int(arg))
                elif kind == "js":
                    print("js ->", page.evaluate(arg))
                elif kind == "text":
                    print(page.locator("body").inner_text()[:2500])
                elif kind == "shot":
                    n += 1
                    page.screenshot(path=str(OUT / f"{n:02d}.png"))
                    print("shot", OUT / f"{n:02d}.png")
            n += 1
            page.screenshot(path=str(OUT / f"{n:02d}.png"))
            print("shot", OUT / f"{n:02d}.png")
            for e in errors[:15]:
                print("console:", e[:300])
        b.close()


if __name__ == "__main__":
    main()
