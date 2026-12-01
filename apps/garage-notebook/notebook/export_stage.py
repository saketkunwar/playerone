"""The stage: the phone and the desktop audit of one recorded session, side by side, on one timeline.

Left, a phone frame that shows exactly what the Android app showed and said for each sentence (made
from the replies saved when the session was recorded). Right, the notebook's own audit pages for the
same moment, shown in a frame: the run page with the engine's verdict and the verifier's checks, or a
page for an answer, plus the event log, the comparison and the cause pages. One play button, a speed
selector and the arrow keys move both sides together.

Everything is rendered once, at export time, from the recording. The page makes no request except for
the frames and files of its own site. The only script is ``stage.js``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import eventlog
from .web import pages
from .web.markup import Markup, h, join

STAGE_PAGE = "stage.html"
TABS = (("turn", "This moment"), ("answer", "The answer"), ("events", "Event log"), ("compare", "Compare runs"), ("cause", "What caused it"))


def _lines(text: str) -> Markup:
    """Text with its paragraph breaks kept, as separate blocks."""
    parts = [p.strip() for p in str(text).split("\n\n") if p.strip()]
    return join(h("<p>{}</p>", p) for p in parts)


def _phone_step(index: int, step: dict[str, Any]) -> Markup:
    """What the phone showed, and what it said, for one sentence."""
    reply = step["reply"]
    answers = reply.get("answers") or []
    full = [str(a.get("full") or a.get("spoken") or "") for a in answers]
    headline = str(reply.get("bluf_headline") or "")
    shown = full if reply.get("kind") == "answer" else [headline, *full]
    spoken = [headline] if reply.get("kind") == "run" and not full else []
    spoken += [str(a.get("spoken") or "") for a in answers] if reply.get("kind") == "run" else [headline]
    spoken = [s for s in spoken if s]
    chips: list[Markup] = []
    if reply.get("earcon"):
        chips.append(h('<span class="chip {}">♪ {}</span>', "bad" if reply["earcon"] == "ALERT_CONFLICT" else "ok", reply["earcon"]))
    if reply.get("kind") == "run":
        chips.append(h('<span class="chip">run {}</span>', reply.get("run_number")))
    else:
        chips.append(h('<span class="chip">no run stored</span>'))
    for a in answers:
        chips.append(h('<span class="chip">{}</span>', {"advice": "general advice", "notebook": "from your notebook", "unverified": "unverified"}.get(a.get("kind"), a.get("kind"))))
        if a.get("heard"):
            chips.append(h('<span class="chip warn">heard “{}” → “{}”</span>', a["heard"][0], a["heard"][1]))
        if a.get("repaired_from"):
            chips.append(h('<span class="chip warn">replayed with “{}”</span>', a["repaired_from"]["meant"]))
    buttons = [h('<span class="pill">Read it</span>')] if any(a.get("chunks") for a in answers) else []
    buttons += [h('<span class="pill">{}</span>', t.get("phrase")) for t in reply.get("grammar_triggers") or []][:3]
    return h(
        '<section class="ph-step" id="ph-{}" hidden>'
        '<div class="ph-card said"><small>YOU SAID</small><p>{}</p></div>'
        '<div class="ph-card reply {}"><small>NOTEBOOK</small>{}</div>'
        '<div class="ph-spoken"><small>🔊 SAID ALOUD</small><p>{}</p></div>'
        '<div class="ph-chips">{}</div><div class="ph-btns">{}</div></section>',
        index, step["said"], "conflict" if reply.get("has_conflict") else "", join(_lines(t) for t in shown if t),
        " ".join(spoken), join(chips), join(buttons),
    )


def _turn_page(index: int, step: dict[str, Any], event: dict[str, Any] | None, title: str) -> str:
    """The audit page of a sentence that stored no run: the question, the answer and what was checked."""
    reply = step["reply"]
    rows = []
    for a in reply.get("answers") or []:
        verdict = {
            "advice": "Accepted as general advice: it cites nothing, is spoken with a label and is never stored as a fact.",
            "notebook": "Accepted as a notebook answer: every cited span exists, and every number in it appears in those spans.",
            "unverified": "Not accepted as a notebook answer: " + str(a.get("reason") or "a check failed") + ".",
            "unavailable": "No answer was given: " + str(a.get("reason") or "the model was not available") + ".",
        }.get(str(a.get("kind")), "")
        repair = ""
        if a.get("heard"):
            repair = f"The model proposed that “{a['heard'][0]}” was meant as “{a['heard'][1]}”. Code accepted it because the two words sound alike and neither is a number."
        if a.get("repaired_from"):
            fixed = a["repaired_from"]
            repair = f"The owner corrected an earlier sentence: “{fixed['wrong']}” → “{fixed['meant']}”. Code replayed it. The original words are untouched."
        rows.append(h(
            '<div class="card"><h2>{}</h2><p><strong>Asked:</strong> {}</p><p><strong>Kind:</strong> {} ({})</p>'
            '<p><strong>Checked by code:</strong> {}</p>{}'
            '<p><strong>Full answer</strong></p><div class="quote">{}</div><p><strong>Said aloud</strong> (32 words at most, never cut):</p><div class="quote">{}</div>'
            '<p class="muted">Model {} · {} input and {} output tokens · {} s · {}</p></div>',
            "Answer to a question" if a.get("asked") != "request" else "Answer to a request for a plan",
            a.get("question"), a.get("kind"), a.get("asked"), verdict, h("<p>{}</p>", repair) if repair else Markup(""),
            a.get("full"), a.get("spoken"), a.get("model") or "none", a.get("input_tokens"), a.get("output_tokens"),
            a.get("latency_s"), "the live model call made when this was recorded, replayed from the saved answer",
        ))
    log = (
        h('<p class="muted">Logged in the tamper-evident event log as <code>question_answered</code>, event {} · hash <code>{}</code></p>',
          event.get("seq"), str(event.get("hash"))[:24] + "…") if event else Markup("")
    )
    body = h(
        "<h1>Step {}: no run was stored</h1><p class=\"sub\">The owner said: “{}”</p>{}{}",
        index, step["said"], join(rows), log,
    )
    return str(pages.layout(f"{title}: step {index}", body))


def tamper_page(slug: str, ok: eventlog.VerifyReport, bad: eventlog.VerifyReport, before: str, after: str, run: int) -> str:
    """The audit's answer to someone who changes the record: the intact log verifies, the edited copy does not."""
    problems = join(h("<li>{}</li>", f"event {p.seq}: {p.message}" if p.seq is not None else p.message) for p in bad.problems)
    body = h(
        "<h1>Try to cheat the notebook</h1>"
        '<p class="sub">Every stored sentence is hashed into a chain of events. Change one stored word and the chain no longer matches.</p>'
        '<div class="card"><h2>The recording as it was made</h2><p><span class="badge ok">verifies</span> {} events, {} runs checked.</p>'
        "<p class=\"muted\">Head hash <code>{}</code></p></div>"
        '<div class="card"><h2>The same recording after one edit</h2>'
        "<p>In the stored copy of run {}, the owner's words <strong>“{}”</strong> were changed to <strong>“{}”</strong>, "
        "as if someone wanted the 100 inch handle to look sensible.</p>"
        '<p><span class="badge bad">does not verify</span></p><ul>{}</ul>'
        '<p class="muted">The check ran when this site was built, on a throwaway copy. Nothing in the recording was changed.</p></div>'
        '<p><a href="stage.html">← Back to the stage</a> · <a href="events.html">The event log</a></p>',
        ok.events, ok.runs_checked, ok.head_hash, run, before, after, problems,
    )
    return str(pages.layout("Try to cheat the notebook", body))


def _step_title(step: dict[str, Any]) -> str:
    text = str(step["said"])
    return text if len(text) <= 70 else text[:67].rsplit(" ", 1)[0] + "…"


def stage_page(replies: dict[str, Any], slug: str, targets: dict[int, dict[str, str]], head_hash: str, events: int, capme_link: str = "", shots: list[str] | None = None) -> str:
    """The whole stage. ``targets`` maps each step to the page that audits it, relative to the stage page."""
    steps = replies["steps"]
    capme_anchor = h('<a href="{}">The same session in CAPME\'s own audit page</a>', capme_link) if capme_link else Markup("")
    real = join(
        h('<figure class="real"><img src="{}" alt="The notebook app, version 0.4.0, on the owner\'s phone: project, a record button and a typed-text box" width="220"><figcaption>The real phone, Android 0.4.0 (a screenshot, not a copy)</figcaption></figure>', src)
        for src in (shots or [])
    )
    phones = join(_phone_step(i, s) for i, s in enumerate(steps, 1))
    notes = join(h('<li id="note-{}" hidden>{}</li>', i, s.get("note") or "") for i, s in enumerate(steps, 1))
    buttons = join(
        h('<button type="button" class="step" data-step="{}" data-src="{}" data-answer="{}" data-compare="{}" title="{}">{}</button>',
          i, targets[i]["turn"], targets[i].get("answer", ""), targets[i].get("compare", "compare/index.html"), s["said"], i)
        for i, s in enumerate(steps, 1)
    )
    tabs = join(h('<button type="button" class="tab" data-tab="{}">{}</button>', key, label) for key, label in TABS)
    speeds = join(h('<option value="{}"{}>{}×</option>', v, Markup(" selected") if v == 1 else Markup(""), v) for v in (0.5, 1, 2, 4))
    body = h(
        '<div id="stage" data-total="{}" data-events="events.html" data-compare="compare/index.html" data-cause="cause/index.html">'
        '<div class="bar"><a href="../index.html">← All demos</a><strong>{}</strong><span class="muted">{}</span><a href="tamper.html">Try to cheat the notebook</a>{}</div>'
        '<div class="timeline"><div class="controls"><button type="button" id="play" class="primary" aria-pressed="false">▶ Play</button>'
        '<label>Speed <select id="speed">{}</select></label><span class="steps">{}</span><span id="status" class="muted" aria-live="polite"></span></div>'
        '<ul class="notes">{}</ul></div>'
        '<div class="split"><div class="phone-col"><div class="phone"><div class="ph-top"><b>Garage Lab Notebook</b></div>'
        '<div class="ph-project"><small>PROJECT</small><div>{}</div></div><div class="ph-mic">Tap to talk</div>'
        '<div class="ph-scroll">{}</div></div><p class="muted center">The phone: what the app showed and said.</p>{}</div>'
        '<div class="desk-col"><div class="tabs">{}</div><iframe id="desk" title="The notebook audit for this moment" src="{}"></iframe>'
        '<p class="muted">The desktop: the notebook\'s own audit pages. Event log head <code>{}</code>, {} events, verified when this site was built. '
        'Keys: ← → step, space plays or pauses. Recorded replay: no live model calls.</p></div></div></div>',
        len(steps), replies.get("title"), replies.get("label"), capme_anchor, speeds, buttons, notes, replies.get("project_name"), phones, real, tabs,
        targets[1]["turn"], head_hash, events,
    )
    page = str(pages.layout(f"{replies.get('title')}: phone and desktop", body))
    page = page.replace("</style>", STAGE_CSS + "</style>", 1)
    return page.replace("</body>", '<script type="module" src="../stage.js"></script></body>', 1)


STAGE_CSS = """
main{max-width:1400px}
#stage .bar{display:flex;gap:16px;align-items:baseline;flex-wrap:wrap;margin-bottom:10px}
#stage .split{display:grid;grid-template-columns:380px 1fr;gap:20px;align-items:start}
@media (max-width:900px){#stage .split{grid-template-columns:1fr}}
.center{text-align:center}
.phone{background:#14120F;color:#F2EDE6;border:8px solid #2A2621;border-radius:34px;padding:18px 16px;height:790px;display:flex;flex-direction:column;gap:10px;box-shadow:0 8px 30px rgba(0,0,0,.35)}
.phone small{font-size:10px;letter-spacing:.12em;color:#A39A8E;font-weight:700}
.ph-top b{font-size:19px}
.ph-project{background:#1F1C18;border:1px solid #3A352E;border-radius:16px;padding:10px 14px}
.ph-mic{align-self:center;width:92px;height:92px;border-radius:50%;background:#FF8A3D;color:#1A0F05;font-weight:700;font-size:13px;display:flex;align-items:center;justify-content:center;border:5px solid #C4601A;flex:none}
.ph-scroll{overflow:auto;display:flex;flex-direction:column;gap:8px;flex:1}
.ph-card{background:#1F1C18;border:1px solid #3A352E;border-radius:16px;padding:10px 14px}
.ph-card.reply{background:#2A2621}.ph-card.reply.conflict{border-color:#FF7B72}
.ph-card p{margin:.3em 0;font-size:13px;line-height:1.4;white-space:pre-wrap}
.ph-card.said p{font-style:italic;color:#A39A8E}
.ph-spoken p{margin:.2em 0;font-size:12.5px;color:#A39A8E}
.ph-chips{display:flex;flex-wrap:wrap;gap:5px}
.chip{background:#2A2621;border:1px solid #3A352E;border-radius:12px;padding:2px 8px;font-size:11px;color:#F2EDE6}
.chip.ok{border-color:#5FCB8A;color:#5FCB8A}.chip.bad{border-color:#FF7B72;color:#FF7B72}.chip.warn{border-color:#FFB454;color:#FFB454}
.ph-btns{display:flex;flex-wrap:wrap;gap:6px}
.pill{border:1px solid #3A352E;background:#2A2621;border-radius:20px;padding:6px 12px;font-size:12px}
#stage iframe{width:100%;height:730px;border:1px solid var(--line,#ccc);border-radius:8px;background:#fff}
#stage .tabs{display:flex;gap:6px;margin-bottom:6px;flex-wrap:wrap}
#stage .tab,#stage .step{cursor:pointer;border:1px solid #bbb;background:transparent;color:inherit;border-radius:14px;padding:4px 12px;font:inherit}
#stage .tab[aria-pressed=true],#stage .step[aria-pressed=true]{background:#FF8A3D;color:#1A0F05;border-color:#C4601A;font-weight:700}
#stage figure.real{margin:12px 0;text-align:center}#stage figure.real img{border-radius:14px;border:1px solid #3A352E;max-width:100%;height:auto}#stage figcaption{font-size:12px;color:#777}
#stage .timeline{margin:6px 0 14px}
#stage .controls{display:flex;flex-wrap:wrap;gap:10px;align-items:center}
#stage .steps{display:flex;flex-wrap:wrap;gap:5px}
#stage .notes{list-style:none;padding:0;margin:8px 0 0;font-weight:600;min-height:1.6em;color:#C4601A}
"""


def write_stage(out: Path, slug: str, replies: dict[str, Any], targets: dict[int, dict[str, str]], head_hash: str, events: int,
                turn_pages: dict[int, str], tamper: str, capme_link: str = "", shots: list[str] | None = None) -> int:
    """Write the stage page and the pages of the sentences that stored no run. Returns how many files."""
    base = out / slug
    written = 0
    for index, html in turn_pages.items():
        target = base / f"turn/{index}.html"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(html, encoding="utf-8")
        written += 1
    (base / STAGE_PAGE).write_text(stage_page(replies, slug, targets, head_hash, events, capme_link, shots or []), encoding="utf-8")
    (base / "tamper.html").write_text(tamper, encoding="utf-8")
    return written + 2


def load_replies(recorded: Path, session_id: str) -> dict[str, Any] | None:
    path = recorded / f"{session_id}.replies.json"
    if not path.is_file():
        return None
    loaded = json.loads(path.read_text(encoding="utf-8"))
    return loaded if isinstance(loaded, dict) else None
