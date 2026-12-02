#!/usr/bin/env python3
"""Build the static showcase: one folder, showcase/dist, to upload to Vercel.

    .venv/bin/python scripts/showcase/build_showcase.py            # build everything from the stored recordings
    .venv/bin/python scripts/showcase/build_showcase.py --record   # first re-record CAPME from ~/capme-run/data

    showcase/dist/
      index.html        landing page: CAPME first, then the app it built
      capme/            the CAPME tour (real desk + real compiler on the recorded GarageNote sessions)
      garage/           the Garage Lab Notebook replay (made by its own exporter) + a front page and a live tamper check
      vercel.json       headers for all of it

Nothing in dist calls a model or any server. To deploy: cd showcase/dist && npx vercel deploy --prod
Heavy steps run one at a time (Vite builds, the garage export).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SHOW = REPO / "showcase"
DIST = SHOW / "dist"
GARAGE_APP = REPO / "apps" / "garage-notebook"
DESK_MODULES = REPO / "src" / "desktop" / "node_modules"
PY = REPO / ".venv" / "bin" / "python"


def run(cmd: list[str], cwd: Path, env: dict[str, str] | None = None) -> None:
    print("$", " ".join(cmd[:4]), "..." if len(cmd) > 4 else "")
    subprocess.run(cmd, cwd=cwd, check=True, env={**os.environ, **(env or {})})


# ---------------------------------------------------------------- CAPME
def build_capme() -> None:
    link = SHOW / "capme" / "node_modules"
    if not link.exists():
        link.symlink_to(os.path.relpath(DESK_MODULES, link.parent))
    if not (SHOW / "capme" / "public" / "recording" / "ws.json").is_file():
        sys.exit("No CAPME recording. Run with --record first.")
    run([str(link / ".bin" / "vite"), "build", "-c", "vite.config.ts", "--logLevel", "warn"], SHOW / "capme")


# ---------------------------------------------------------------- garage
def build_garage() -> None:
    run([str(PY), "app.py", "export-site", "--build", str(DIST / "garage")], GARAGE_APP, {"PYTHONPATH": "."})
    out = DIST / "garage"
    shutil.move(out / "index.html", out / "demos.html")
    for page in out.rglob("*.html"):  # their "All demos" links point at the old front page
        text = page.read_text(encoding="utf-8")
        fixed = text.replace('href="../index.html">← All demos', 'href="../demos.html">← All demos').replace(
            'href="../../index.html">← All demos', 'href="../../demos.html">← All demos')
        if fixed != text:
            page.write_text(fixed, encoding="utf-8")
    export_tamper(out)
    shutil.copyfile(SHOW / "pages" / "garage.html", out / "index.html")
    shutil.copyfile(SHOW / "pages" / "cheat.html", out / "cheat.html")
    shutil.copyfile(SHOW / "pages" / "cheat.js", out / "cheat.js")
    shutil.copyfile(SHOW / "pages" / "site.css", out / "site.css")


def export_tamper(out: Path) -> None:
    """The hammer recording's event log and runs, for the in-browser check on cheat.html."""
    db = sqlite3.connect(f"file:{GARAGE_APP / 'notebook/demos/recorded/hammer-nepal.sqlite3'}?mode=ro", uri=True)
    events = [dict(zip(("seq", "at", "kind", "subject", "payload", "prev_hash", "hash"), r)) for r in
              db.execute("SELECT seq, at, kind, subject, payload, prev_hash, hash FROM events ORDER BY seq")]
    cols = {r[1] for r in db.execute("PRAGMA table_info(runs)")}
    scope = "project_id" if "project_id" in cols else "profile_id"
    runs = [dict(zip(("scope", "run_number", "narration_text", "csp_json"), r)) for r in
            db.execute(f"SELECT {scope}, run_number, narration_text, csp_json FROM runs ORDER BY run_number")]
    db.close()
    (out / "cheat-data.json").write_text(json.dumps({"events": events, "runs": runs}, ensure_ascii=False), encoding="utf-8")


# ---------------------------------------------------------------- site
SECURITY = [
    {"key": "X-Content-Type-Options", "value": "nosniff"},
    {"key": "Referrer-Policy", "value": "no-referrer"},
]
SHOWCASE_CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                "connect-src 'self'; font-src 'self' data:; frame-src 'self'; frame-ancestors 'self'; base-uri 'none'; "
                "form-action 'none'; object-src 'none'")


def vercel(garage_config: dict) -> dict:
    """Root headers. The garage exporter's own rules apply under /garage/; the CAPME tour frames its desk."""
    rules = []
    for r in garage_config.get("headers", []):
        rules.append({**r, "source": "/garage" + r["source"]})
    # Vercel applies every matching rule and a later one wins, so these follow the garage rules they override.
    rules.append({"source": "/garage/(index|cheat)\\.html", "headers": [
        {"key": "Content-Security-Policy", "value": SHOWCASE_CSP}, {"key": "X-Frame-Options", "value": "DENY"}, *SECURITY]})
    rules.append({"source": "/garage/", "headers": [
        {"key": "Content-Security-Policy", "value": SHOWCASE_CSP}, {"key": "X-Frame-Options", "value": "DENY"}, *SECURITY]})
    rules += [
        {"source": "/capme/(.*)", "headers": [{"key": "Content-Security-Policy", "value": SHOWCASE_CSP},
                                              {"key": "X-Frame-Options", "value": "SAMEORIGIN"}, *SECURITY]},
        {"source": "/", "headers": [{"key": "Content-Security-Policy", "value": SHOWCASE_CSP},
                                    {"key": "X-Frame-Options", "value": "DENY"}, *SECURITY]},
        {"source": "/index.html", "headers": [{"key": "Content-Security-Policy", "value": SHOWCASE_CSP},
                                              {"key": "X-Frame-Options", "value": "DENY"}, *SECURITY]},
    ]
    return {"cleanUrls": False, "headers": rules}


def build_site() -> None:
    shutil.copyfile(SHOW / "pages" / "index.html", DIST / "index.html")
    shutil.copyfile(SHOW / "pages" / "site.css", DIST / "site.css")
    for img in (SHOW / "pages" / "img").glob("*"):
        (DIST / "img").mkdir(exist_ok=True)
        shutil.copyfile(img, DIST / "img" / img.name)
    # The garage exporter's own header rules, from its code (not from a file a partial rebuild may have removed).
    cfg = json.loads(subprocess.run(
        [str(PY), "-c", "import json; from notebook import export_site; print(json.dumps(export_site.vercel_config()))"],
        cwd=GARAGE_APP, env={**os.environ, "PYTHONPATH": "."}, check=True, capture_output=True, text=True).stdout)
    (DIST / "garage" / "vercel.json").unlink(missing_ok=True)  # Vercel reads only the root one
    (DIST / "vercel.json").write_text(json.dumps(vercel(cfg), indent=2))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--record", action="store_true", help="re-record CAPME from the live data folder first (read-only)")
    ap.add_argument("--data", default=str(Path.home() / "capme-run" / "data"))
    ap.add_argument("--only", choices=["capme", "garage", "site"], help="rebuild one part")
    a = ap.parse_args()
    if a.record:
        run([str(PY), str(REPO / "scripts/showcase/record_capme.py"), "--data", a.data], REPO)
    if a.only in (None, "capme"):
        build_capme()
    if a.only in (None, "garage"):
        build_garage()
    if a.only in (None, "site", "garage"):
        build_site()
    run([str(PY), str(REPO / "scripts/showcase/scan_recording.py"), str(DIST)], REPO)
    size = sum(f.stat().st_size for f in DIST.rglob("*") if f.is_file())
    print(f"showcase/dist ready: {size / 1e6:.1f} MB. Check it: python3 -m http.server -d showcase/dist 8080")
    print("Deploy: cd showcase/dist && npx vercel deploy --prod")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
