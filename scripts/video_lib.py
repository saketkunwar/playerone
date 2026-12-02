"""Helpers for the demo videos: title cards, a visible cursor, a timeline whose scene lengths come from the
narration, and the WebM to MP4 step. Used by capture_garage_video.py and capture_capme_video.py.

No model calls, no network. The browser records one continuous video. Cards are overlays inside the same page,
so a page's state (a live session, for example) survives between scenes.
"""
from __future__ import annotations

import html as _html
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from playwright.sync_api import Page

WORDS_PER_SECOND = 2.3  # a calm narration pace, about 138 words a minute
PAD_SECONDS = 1.2

INIT_JS = r"""
(() => {
  if (window !== window.top) return;
  const css = `
  #__ov{position:fixed;inset:0;z-index:2147483646;display:flex;flex-direction:column;justify-content:center;
    align-items:center;text-align:center;padding:6vh 8vw;opacity:0;pointer-events:none;transition:opacity .7s ease;
    background:radial-gradient(1200px 700px at 50% 35%,#1d2a3f 0%,#0e1522 70%);color:#f3efe8;
    font-family:'Noto Sans','DejaVu Sans',Arial,sans-serif}
  #__ov.on{opacity:1}
  #__ov .k{letter-spacing:.28em;text-transform:uppercase;font-size:1.5vw;color:#ff9a4d;margin-bottom:2.2vh}
  #__ov h1{font-size:5.2vw;line-height:1.08;margin:0 0 2.6vh;font-weight:700}
  #__ov p{font-size:2.2vw;line-height:1.35;margin:0;color:#cfd6e2;max-width:70vw}
  #__ov .row{display:flex;gap:5vw;align-items:center;justify-content:center;width:100%}
  #__ov .row img{height:84vh;border-radius:26px;box-shadow:0 20px 70px #000a;border:3px solid #2b3850}
  #__ov .row .t{text-align:left;max-width:42vw}
  #__ov .row .t div{font-size:2.9vw;font-weight:700;margin:0 0 3.2vh;line-height:1.15}
  #__ov .row .t div span{color:#ff9a4d}
  #__ov .bar{position:absolute;left:0;bottom:0;height:.8vh;background:#ff9a4d;width:0;transition:width 1s linear}
  #__cur{position:fixed;z-index:2147483647;width:26px;height:26px;margin:-13px 0 0 -13px;border-radius:50%;
    background:#ff7a1a55;border:3px solid #ff7a1a;box-shadow:0 0 0 2px #fff9;pointer-events:none;left:-60px;top:-60px;
    transition:left .65s cubic-bezier(.3,.7,.2,1),top .65s cubic-bezier(.3,.7,.2,1),transform .15s}
  .__pulse{outline:4px solid #ff9a4d !important;outline-offset:5px;border-radius:14px;transition:outline .25s}
  #__cur.dn{transform:scale(.6)}
  #__ov.on ~ #__cur{opacity:0}
  #__cur{opacity:1}
  #__chip{position:fixed;z-index:2147483645;left:18px;bottom:16px;background:#0e1522e6;color:#f3efe8;
    font:600 15px/1 'Noto Sans','DejaVu Sans',Arial,sans-serif;padding:10px 14px;border-radius:999px;
    border:1px solid #ff9a4d;opacity:0;transition:opacity .4s}
  #__chip.on{opacity:1}`;
  const need = () => {
    if (!document.getElementById('__st')) {
      const s = document.createElement('style'); s.id = '__st'; s.textContent = css;
      (document.head || document.documentElement).appendChild(s);
    }
    for (const [id, tag] of [['__ov','div'],['__cur','div'],['__chip','div']]) {
      if (!document.getElementById(id)) {
        const e = document.createElement(tag); e.id = id; (document.body || document.documentElement).appendChild(e);
      }
    }
  };
  window.__card = (inner) => { need(); const o = document.getElementById('__ov'); o.innerHTML = inner; o.classList.add('on'); };
  window.__uncard = () => { need(); document.getElementById('__ov').classList.remove('on'); };
  window.__cur = (x, y) => { need(); const c = document.getElementById('__cur'); c.style.left = x + 'px'; c.style.top = y + 'px'; };
  window.__down = (on) => { need(); document.getElementById('__cur').classList.toggle('dn', on); };
  window.__chip = (t) => { need(); const c = document.getElementById('__chip'); if (t) { c.textContent = t; c.classList.add('on'); } else c.classList.remove('on'); };
  document.addEventListener('DOMContentLoaded', need);
})();
"""


def card_html(kicker: str, title: str, sub: str = "") -> str:
    parts = [f'<div class="k">{_html.escape(kicker)}</div>', f"<h1>{_html.escape(title)}</h1>"]
    if sub:
        parts.append(f"<p>{_html.escape(sub)}</p>")
    return "".join(parts)


def phone_card_html(image_url: str, lines: list[tuple[str, str]]) -> str:
    """A phone screenshot on the left and short lines on the right. Each line is (plain, accent)."""
    rows = "".join(f"<div>{_html.escape(a)} <span>{_html.escape(b)}</span></div>" for a, b in lines)
    return f'<div class="row"><img src="{image_url}" alt="phone"><div class="t">{rows}</div></div>'


def install(page: Page) -> None:
    page.add_init_script(INIT_JS)


def show_card(page: Page, inner: str) -> None:
    page.evaluate("(h) => window.__card(h)", inner)


def hide_card(page: Page) -> None:
    page.evaluate("() => window.__uncard()")


def chip(page: Page, text: str | None) -> None:
    page.evaluate("(t) => window.__chip(t)", text)


def move_to(page: Page, x: float, y: float) -> None:
    page.evaluate("([x, y]) => window.__cur(x, y)", [x, y])
    page.wait_for_timeout(700)
    page.mouse.move(x, y)


def click(page: Page, locator: Any, pause: float = 0.4) -> None:
    """Glide the visible cursor to the element, press, release. The pointer is drawn by the page, because
    a recorded video does not include the system cursor."""
    locator.scroll_into_view_if_needed()
    box = locator.bounding_box()
    if box is None:
        raise RuntimeError("element has no box to click")
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    move_to(page, x, y)
    page.evaluate("() => window.__down(true)")
    page.wait_for_timeout(120)
    page.mouse.click(x, y)
    try:
        page.evaluate("() => window.__down(false)")
    except Exception:  # the click navigated away; the new page starts with a fresh cursor
        pass
    page.wait_for_timeout(int(pause * 1000))


def pulse(page: Page, selector: str, seconds: float = 1.6) -> None:
    """Outline an element for a moment, to draw the eye."""
    page.evaluate("""([sel, ms]) => { const e = document.querySelector(sel); if (!e) return;
        e.classList.add('__pulse'); setTimeout(() => e.classList.remove('__pulse'), ms); }""",
                  [selector, int(seconds * 1000)])


def smooth_scroll(frame: Any, top: int, seconds: float = 2.0) -> None:
    """Scroll a frame (or page) to ``top`` over about ``seconds``, in small steps so the video shows it."""
    start = frame.evaluate("() => window.scrollY")
    steps = max(1, int(seconds * 20))
    for i in range(1, steps + 1):
        y = start + (top - start) * (i / steps)
        frame.evaluate("(y) => window.scrollTo(0, y)", y)
        time.sleep(seconds / steps)


@dataclass
class Scene:
    name: str
    start: float
    end: float
    narration: str


@dataclass
class Timeline:
    """Records when each scene starts and ends. A scene lasts as long as its narration needs."""

    t0: float = field(default_factory=time.monotonic)
    scenes: list[Scene] = field(default_factory=list)
    wps: float = WORDS_PER_SECOND  # narration pace used to size scenes, in words a second
    pad: float = PAD_SECONDS

    def now(self) -> float:
        return time.monotonic() - self.t0

    def scene(self, name: str, narration: str, minimum: float = 4.0) -> "_SceneCtx":
        words = len(narration.split())
        return _SceneCtx(self, name, narration, max(minimum, words / self.wps + self.pad))


class _SceneCtx:
    def __init__(self, tl: Timeline, name: str, narration: str, budget: float) -> None:
        self.tl, self.name, self.narration, self.budget = tl, name, narration, budget
        self.start = 0.0

    def __enter__(self) -> "_SceneCtx":
        self.start = self.tl.now()
        return self

    def elapsed(self) -> float:
        return self.tl.now() - self.start

    def wait_until(self, seconds_into_scene: float) -> None:
        left = seconds_into_scene - self.elapsed()
        if left > 0:
            time.sleep(left)

    def __exit__(self, *exc: object) -> None:
        if exc[0] is not None:
            return
        used = self.elapsed()
        if used > self.budget:
            print(f"  WARNING scene {self.name}: actions took {used:.1f}s, narration budget {self.budget:.1f}s")
        else:
            time.sleep(self.budget - used)
        self.tl.scenes.append(Scene(self.name, self.start, self.tl.now(), self.narration))


def stamp(seconds: float) -> str:
    return f"{int(seconds // 60):02d}:{int(seconds % 60):02d}"


def write_narration(path: Path, title: str, intro: str, scenes: list[Scene]) -> None:
    lines = [f"# {title}: narration", "", intro, "",
             "Each block is one scene. The time is when the scene starts in the video. The scene lasts until the next",
             "block, so the text is paced to fit. Read it at a calm pace, about 140 words a minute.", ""]
    for s in scenes:
        lines += [f"## {stamp(s.start)}  ({s.end - s.start:.0f} s)", "", s.narration, ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def to_mp4(webm: Path, mp4: Path, trim_start: float = 0.0) -> None:
    if shutil.which("ffmpeg") is None:
        raise RuntimeError("ffmpeg is not installed")
    mp4.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{trim_start:.2f}", "-i", str(webm),
           "-vf", "scale=1920:1080:flags=lanczos,format=yuv420p", "-r", "30",
           "-c:v", "libx264", "-preset", "slow", "-crf", "17", "-movflags", "+faststart", "-an", str(mp4)]
    subprocess.run(cmd, check=True)
