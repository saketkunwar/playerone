#!/usr/bin/env python3
"""Turn a slide PDF into a 1920x1080 MP4, one slide per segment, with short crossfades.

    .venv/bin/python scripts/pdf_to_video.py docs/presentation/dec2.pdf --durations 16.6,15.1,7.7,5,11.6,4
    .venv/bin/python scripts/pdf_to_video.py docs/presentation/dec2.pdf --audio narration.mp3
    .venv/bin/python scripts/pdf_to_video.py --html docs/presentation/dec2.html --durations ...

--html        render this HTML (one <section class="slide"> per 1920x1080 page) to a PDF next to it first.

--durations   seconds per slide, comma separated (one per page).
--audio       a narration file: the durations are scaled to its length and the audio is muxed in.
--crop        keep the middle 16:9 band of each page (default; drops the page footer). --no-crop letterboxes instead.

Needs pdftoppm and ffmpeg. No Python dependencies.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

W, H, FPS, FADE = 1920, 1080, 30, 0.5


def probe_seconds(path: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, check=True).stdout
    return float(out.strip())


def html_to_pdf(html: Path, pdf: Path) -> None:
    import os

    from playwright.sync_api import sync_playwright

    exe = os.environ.get("CHROMIUM_PATH") or str(Path.home() / ".local/bin/chromium")
    with sync_playwright() as pw:
        br = pw.chromium.launch(executable_path=exe, args=["--no-sandbox"])
        pg = br.new_page(viewport={"width": W, "height": H})
        pg.goto(html.resolve().as_uri(), wait_until="networkidle")
        pg.evaluate("document.fonts.ready")
        pg.pdf(path=str(pdf), width=f"{W}px", height=f"{H}px", print_background=True)
        br.close()
    print(f"wrote {pdf}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pdf", type=Path, nargs="?")
    ap.add_argument("--html", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--durations", default="")
    ap.add_argument("--audio", type=Path)
    ap.add_argument("--crop", action=argparse.BooleanOptionalAction, default=True)
    a = ap.parse_args()
    if a.html:
        a.pdf = a.pdf or a.html.with_suffix(".pdf")
        html_to_pdf(a.html, a.pdf)
    if not a.pdf:
        ap.error("give a PDF or --html")
    out = a.out or a.pdf.with_suffix(".mp4")

    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["pdftoppm", "-png", "-scale-to-x", str(W), "-scale-to-y", "-1", str(a.pdf), f"{tmp}/p"], check=True)
        pages = sorted(Path(tmp).glob("p-*.png"))
        n = len(pages)
        durs = [float(x) for x in a.durations.split(",")] if a.durations else [8.0] * n
        if len(durs) != n:
            print(f"{n} pages but {len(durs)} durations", file=sys.stderr)
            return 1
        if a.audio:
            scale = probe_seconds(a.audio) / sum(durs)
            durs = [d * scale for d in durs]
        # Each input but the last is lengthened by the fade, so slide i is fully visible for durs[i] - FADE
        # and the video length equals sum(durs).
        fit = (f"crop={W}:{H}:0:(ih-{H})/2" if a.crop
               else f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=0x0e1628")
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-threads", "2"]
        for i, (p, d) in enumerate(zip(pages, durs)):
            cmd += ["-loop", "1", "-framerate", str(FPS), "-t", f"{d + (FADE if i < n - 1 else 0):.3f}", "-i", str(p)]
        if a.audio:
            cmd += ["-i", str(a.audio)]
        parts = [f"[{i}:v]{fit},setsar=1,format=yuv420p[v{i}]" for i in range(n)]
        last, offset = "v0", 0.0
        for i in range(1, n):
            offset += durs[i - 1]
            parts.append(f"[{last}][v{i}]xfade=transition=fade:duration={FADE}:offset={offset:.3f}[x{i}]")
            last = f"x{i}"
        cmd += ["-filter_complex", ";".join(parts), "-map", f"[{last}]"]
        if a.audio:
            cmd += ["-map", f"{n}:a", "-c:a", "aac", "-b:a", "160k", "-shortest"]
        cmd += ["-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-x264-params", "rc-lookahead=10", "-pix_fmt", "yuv420p",
                "-movflags", "+faststart", str(out)]
        subprocess.run(cmd, check=True)

    print(f"wrote {out} ({probe_seconds(out):.1f} s): " + ", ".join(f"{d:.1f}" for d in durs))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
