#!/usr/bin/env python3
"""Build the "Verify the verifier" deck from docs/presentation/deck.json.

Edit the slides in deck.json (text) or deck.css (look), then run:

    .venv/bin/python scripts/build_deck.py            # deck.html + notes.md only (no browser)
    .venv/bin/python scripts/build_deck.py --all      # + deck.pdf, png/ previews, deck.mp4
    .venv/bin/python scripts/build_deck.py --pdf --png
    .venv/bin/python scripts/build_deck.py --check    # list stale-number risks, build nothing

Numbers written as {{token}} are computed from the repo each run, so they cannot go stale:
tier_registry.json, harness_hashes.json, the verification log, .kiro/ files.
No dependencies beyond the standard library. --pdf/--png need Playwright (in .venv) and
the chromium at ~/.local/bin/chromium (override with CHROMIUM_PATH). --video needs ffmpeg.
One browser, run one at a time (memory-budget rule).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "presentation"
W, H = 1920, 1080


# ---------------------------------------------------------------- facts from the repo
def facts() -> dict[str, str]:
    reg = json.loads((ROOT / "verification/tier_registry.json").read_text())["specs"]
    tasks = [t for s in reg.values() for t in s["tasks"]]
    hashes = json.loads((ROOT / "verification/harness_hashes.json").read_text())
    events = [json.loads(x) for x in (ROOT / "verification/log/verification_log.jsonl").read_text().splitlines() if x.strip()]
    pbt = [e for e in events if e["outcome"] == "CAUGHT_BUG" and e["oracle_type"] == "PBT_INVARIANT"]
    models = re.findall(r'"modelId":\s*"([^"]+)"', (ROOT / ".kiro/workflows/capme-tier2-feature.workflow.json").read_text())
    names = ["verifier", "builder", "arbiter", "vanilla"]
    # recipe order: verifier, builder, arbiter, vanilla
    pretty = {"gpt-5.6-luna": "GPT-5.6 Luna", "claude-sonnet-5.5": "Claude Sonnet 5.5", "claude-opus-5.5": "Claude Opus 5.5"}
    short = {"gpt-5.6-luna": "GPT-5.6 Luna", "claude-sonnet-5.5": "Sonnet 5.5", "claude-opus-5.5": "Opus 5.5"}
    f: dict[str, str] = {f"model.{n}": pretty.get(m, m) for n, m in zip(names, models)}
    f.update({f"short.{n}": short.get(m, m) for n, m in zip(names, models)})
    # Arbiter rulings: one "**Resolution:**" line per dispute in each spec's DISPUTE_RESOLUTION.md
    rul = [m.split()[0].rstrip(".") for d in (ROOT / ".kiro/specs").glob("*/DISPUTE_RESOLUTION.md")
           for m in re.findall(r"^- \*\*Resolution:\*\* (.+)$", d.read_text(), re.M)]
    spec_bytes = sum(p.stat().st_size for n in ("requirements", "design", "tasks") for p in (ROOT / ".kiro/specs").glob(f"*/{n}.md"))
    f.update(
        specs=str(len(reg)),
        tasks_total=str(len(tasks)),
        tasks_t2=str(sum(t["tier"] == 2 for t in tasks)),
        harnesses=str(len([k for k in hashes if k != "_shared"])),
        events=f"{len(events):,}",
        log_tasks=str(len({e["task_id"] for e in events})),
        caught=str(len({(e["task_id"], e["oracle_name"]) for e in pbt})),
        caught_tasks=str(len({e["task_id"] for e in pbt})),
        hfn=str(sum(e["outcome"] == "HARDENED_FALSE_NEGATIVE" for e in events)),
        steering=str(len(list((ROOT / ".kiro/steering").glob("*.md")))),
        hooks=str(len(list((ROOT / ".kiro/hooks").glob("*.json")))),
        agents=str(len(list((ROOT / ".kiro/agents").glob("*.md")))),
        props=str(sum(len(re.findall(r"^### Property", (ROOT / f".kiro/specs/{n}/design.md").read_text(), re.M)) for n in ("capme-engine", "capme-agent-frontend"))),
        props_engine=str(len(re.findall(r"^### Property", (ROOT / ".kiro/specs/capme-engine/design.md").read_text(), re.M))),
        props_fe=str(len(re.findall(r"^### Property", (ROOT / ".kiro/specs/capme-agent-frontend/design.md").read_text(), re.M))),
        rulings=str(len(rul)),
        rulings_test=str(rul.count("TEST_UPDATED")),
        rulings_both=str(rul.count("BOTH")),
        hfn_vanilla=str(sum(e["outcome"] == "HARDENED_FALSE_NEGATIVE" and e["oracle_name"].endswith(":vanilla") for e in events)),
        hfn_later=str(sum(e["outcome"] == "HARDENED_FALSE_NEGATIVE" and e["oracle_name"].endswith(":later_task") for e in events)),
        spec_kb=str(round(spec_bytes / 1000)),
    )
    return f


def fill(text: str, f: dict[str, str]) -> str:
    def sub(m: re.Match[str]) -> str:
        if m.group(1) not in f:
            sys.exit(f"unknown token {{{{{m.group(1)}}}}} in deck.json; known: {', '.join(sorted(f))}")
        return f[m.group(1)]

    return re.sub(r"\{\{([\w.]+)\}\}", sub, text)


# ---------------------------------------------------------------- layouts
def nd(i: str, m: str, d: str, cls: str = "", mcls: str = "") -> str:
    return f'<div class="nd {cls}"><div class="id">{i}</div><div class="m {mcls}">{m}</div><div class="d">{d}</div></div>'


def body(s: dict, f: dict[str, str]) -> str:
    lay = s["layout"]
    k = f'<p class="k">{s["k"]}</p>' if s.get("k") else ""
    if lay == "hero":
        return f'{k}<h1>{s["h1"]}</h1><p class="sub">{s["sub"]}</p>'
    if lay == "cards":
        c = "".join(f'<div class="card"><div class="num">{x["num"]}</div><div class="t">{x["t"]}</div><div class="d">{x["d"]}</div></div>' for x in s["cards"])
        return f'{k}<h2>{s["h2"]}</h2><div class="cols">{c}</div>'
    if lay == "flow":
        parts = []
        for b in s["boxes"]:
            g = " gate" if b.get("gate") else ""
            w = "ok" if b.get("gate") else ""
            parts.append(f'<div class="box{g}"><div class="who {w}">{b["who"]}</div><div class="m">{b["m"]}</div><div class="d">{b["d"]}</div></div>')
        arrow = '<div class="arr">›</div>'
        return f'{k}<h2>{s["h2"]}</h2><div class="flow">{arrow.join(parts)}</div><div class="under">{s["under"]}</div>'
    if lay == "tiles":
        t = "".join(f'<div class="tile"><div class="t">{x["t"]}</div><div class="big">{x["big"]}</div><div class="d">{x["d"]}</div></div>' for x in s["tiles"])
        return f'{k}<h2>{s["h2"]}</h2><div class="tiles">{t}</div>'
    if lay == "recipe":
        def node(x: dict) -> str:
            return nd(x["id"], x["m"], x["d"], "cmd" if x.get("cmd") else "", "" if x.get("cmd") else "a")

        out = []
        for r in s["rows"]:
            row = '<div class="row">' + "".join(node(x) for x in r["nodes"]) + "</div>"
            out.append(f'<div class="loop"><div class="lb">{r["loop"]}</div>{row}</div>' if r.get("loop") else row)
        return f'{k}<h2>{s["h2"]}</h2><div class="rec">{"".join(out)}</div>'
    if lay == "punch":
        return f'{k}<div class="punch">{s["punch"]}</div><p class="sub">{s["sub"]}</p>'
    if lay == "stats":
        c = "".join(f'<div class="s"><div class="v {x.get("cls", "")}">{x["v"]}</div><div class="c">{x["c"]}</div></div>' for x in s["stats"])
        return f'{k}<div class="stat">{c}</div><p class="sub" style="margin-top:44px">{s["sub"]}</p>'
    if lay == "table":
        th = "".join(f"<th>{h}</th>" for h in s["head"])
        rows = "".join("<tr>" + "".join(f'<td class="{"kiro" if i == 1 else ""}">{c}</td>' for i, c in enumerate(r)) + "</tr>" for r in s["rows"])
        foot = f'<div class="foot">{s["foot"]}</div>' if s.get("foot") else ""
        return f'{k}<h2>{s["h2"]}</h2><table class="cmp"><tr>{th}</tr>{rows}</table>{foot}'
    if lay == "refs":
        li = "".join(f"<li>{r}</li>" for r in s["refs"])
        foot = f'<div class="foot">{s["foot"]}</div>' if s.get("foot") else ""
        return f'{k}<h2>{s["h2"]}</h2><ol class="refs">{li}</ol>{foot}'
    sys.exit(f"unknown layout {lay!r}")


def build_html(deck: dict, f: dict[str, str]) -> str:
    css = (OUT / "deck.css").read_text()
    sl = []
    for n, s in enumerate(deck["slides"], 1):
        src = f'<div class="src">{s["src"]}</div>' if s.get("src") else ""
        sl.append(f'<!-- {n} -->\n<section class="slide{" on" if n == 1 else ""}">{body(s, f)}{src}<div class="n">{n}</div></section>')
    js = (
        "const slides=[...document.querySelectorAll('.slide')];let i=0;"
        "const show=n=>{i=Math.max(0,Math.min(slides.length-1,n));slides.forEach((s,k)=>s.classList.toggle('on',k===i))};"
        "document.addEventListener('keydown',e=>{if(['ArrowRight','PageDown',' '].includes(e.key))show(i+1);"
        "if(['ArrowLeft','PageUp'].includes(e.key))show(i-1)});"
        "const q=Number((location.hash||'').slice(1));if(q)show(q-1);"
    )
    html = (
        f'<!doctype html>\n<html lang="en"><head><meta charset="utf-8"><title>{deck["title"]}</title>\n'
        f"<!-- GENERATED by scripts/build_deck.py from deck.json and deck.css. Edit those, not this file. -->\n"
        f'<style>\n{css}</style></head><body><div class="hint">arrow keys to move</div>\n' + "\n".join(sl) + f"\n<script>{js}</script></body></html>\n"
    )
    return fill(html, f)


# ---------------------------------------------------------------- notes
def build_notes(deck: dict, f: dict[str, str]) -> str:
    total = sum(s.get("secs", 0) for s in deck["slides"])
    out = [f'# Speaker notes: "{deck["title"]}"', "",
           f"GENERATED by scripts/build_deck.py from deck.json. About {total // 60}:{total % 60:02d} at a calm pace. Bold = keep if you cut for time.", ""]
    for n, s in enumerate(deck["slides"], 1):
        head = re.sub(r"<[^>]+>", "", s.get("k") or s.get("h2") or s.get("h1", "")).replace("\n", " ")
        out += [f'## {n}. {head} ({s.get("secs", 0)} s)', "", fill(s["say"], f), ""]
    return "\n".join(out)


# ---------------------------------------------------------------- browser outputs
def chromium():
    from playwright.sync_api import sync_playwright

    path = os.environ.get("CHROMIUM_PATH") or str(Path.home() / ".local/bin/chromium")
    pw = sync_playwright().start()
    return pw, pw.chromium.launch(executable_path=path, args=["--no-sandbox"])


def render(pdf: bool, png: bool, n_slides: int) -> list[Path]:
    pw, br = chromium()
    pngs: list[Path] = []
    try:
        pg = br.new_page(viewport={"width": W, "height": H})
        pg.goto((OUT / "deck.html").as_uri())
        if png:
            (OUT / "png").mkdir(exist_ok=True)
            for n in range(1, n_slides + 1):
                pg.goto(f"{(OUT / 'deck.html').as_uri()}#{n}")
                pg.reload()
                p = OUT / "png" / f"slide-{n:02d}.png"
                pg.screenshot(path=str(p))
                pngs.append(p)
        if pdf:
            pg.goto((OUT / "deck.html").as_uri())
            pg.pdf(path=str(OUT / "deck.pdf"), width=f"{W}px", height=f"{H}px", print_background=True)
    finally:
        br.close()
        pw.stop()
    return pngs


def video(deck: dict, pngs: list[Path]) -> None:
    lines = []
    for p, s in zip(pngs, deck["slides"]):
        secs = s.get("secs") or 8
        lines += [f"file '{p}'", f"duration {secs}"]
    lines.append(f"file '{pngs[-1]}'")
    lst = OUT / "png" / "list.txt"
    lst.write_text("\n".join(lines) + "\n")
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-threads", "2", "-r", "10", "-vf", "format=yuv420p", "-movflags", "+faststart", str(OUT / "deck.mp4")],
        check=True,
    )
    lst.unlink()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pdf", action="store_true")
    ap.add_argument("--png", action="store_true")
    ap.add_argument("--video", action="store_true", help="silent timed MP4 from the PNGs (uses each slide's secs)")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--check", action="store_true", help="print the computed numbers and exit")
    a = ap.parse_args()
    f = facts()
    if a.check:
        for k, v in sorted(f.items()):
            print(f"{k:16} {v}")
        return
    deck = json.loads((OUT / "deck.json").read_text())
    (OUT / "deck.html").write_text(build_html(deck, f))
    (OUT / "notes.md").write_text(build_notes(deck, f) + "\n")
    print(f"wrote deck.html and notes.md ({len(deck['slides'])} slides, {sum(s.get('secs', 0) for s in deck['slides'])} s)")
    pdf, png, vid = a.pdf or a.all, a.png or a.all or a.video, a.video or a.all
    if pdf or png:
        pngs = render(pdf, png, len(deck["slides"]))
        print("rendered", "pdf " if pdf else "", f"{len(pngs)} png" if png else "")
        if vid:
            video(deck, pngs)
            print("wrote deck.mp4")


if __name__ == "__main__":
    main()
