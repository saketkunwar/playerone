"""Export the recorded demos as a static site: the audit UI's own pages, rendered once, no server.

For each recorded demo the existing page functions (``notebook/web/pages.py``) are called with the
recording's data, exactly as the server calls them. Each page is then passed through ``staticize``
(forms dropped, links rewritten to files) and given a short notice, the event log's head hash and,
on a run page, previous/next links with a play button. The only script is ``replay.js``.

Nothing here talks to a model or a network. The site is made from the recorded databases.
"""

from __future__ import annotations

import asyncio
import json
import posixpath
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from importlib.metadata import version as package_version
from pathlib import Path
from typing import Any

from . import demo, eventlog, service
from .csp_builder import CSP_VERSION
from .csp_validator import validate_csp_wrapper
from .eval.run import DEMO_IDS, load_demo
from .profiles import Profile, registry
from . import export_stage
from .record import LABEL, RECORDED_DIR
from .service import DEFAULT_USER_ID
from .storage import RunStore, StoredRun
from .web import pages
from .web.markup import Markup, h, join
from .web.routes import PAGE_SIZE
from .web.staticize import staticize

# The demo site lives with the CAPME showcase at the repository root (showcase/garage); it is built into
# showcase/dist/garage, next to the CAPME tour, so the two deploy as one folder.
REPO_ROOT = Path(__file__).resolve().parents[3]
SITE_DIR = REPO_ROOT / "showcase" / "garage"
STATIC_DIR = SITE_DIR / "static"
AUDIO_SRC = SITE_DIR / "audio"
DEFAULT_OUT = REPO_ROOT / "showcase" / "dist" / "garage"
MARKER = ".notebook-site"  # a folder with this file may be emptied and rewritten by the export
FOOTER = "Recorded replay, no live model calls, numbers illustrative."
SLUGS = {"joinery-mallet": ("mallet", "Mallet"), "joinery-gada": ("gada", "Gada"), "hammer-nepal": ("hammer", "Hammer in Nepal")}
STAGE_ID = "hammer-nepal"  # the session shown on the phone-and-desktop stage
SPEEDS = (0.5, 1, 2, 4, 8, 16)
CSRF = "static-site"  # the pages show their navigation when given a value; nothing here is ever submitted

CSP_HEADER = (
    "default-src 'none'; style-src 'unsafe-inline'; script-src 'self'; media-src 'self'; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
# The audit pages of the hammer session are shown inside the stage, so only that folder may be framed, and only by this site.
FRAMED_CSP_HEADER = CSP_HEADER.replace("frame-ancestors 'none'", "frame-ancestors 'self'")
# The stage shows the audit pages in a frame, so it may frame pages of its own site and nothing else.
STAGE_CSP_HEADER = (
    "default-src 'none'; style-src 'unsafe-inline'; script-src 'self'; frame-src 'self'; img-src 'self'; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'self'"
)


CAPME_CSP_HEADER = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
CAPME_BUILD = SITE_DIR / "capme" / "build"


class ExportError(Exception):
    """The site could not be exported, and the message says why."""


@dataclass
class DemoExport:
    demo_id: str
    slug: str
    runs: int
    pages: int
    head_hash: str
    events: int
    audio_files: int


@dataclass
class ExportResult:
    out_dir: Path
    demos: list[DemoExport] = field(default_factory=list)
    pages: int = 0
    capme: bool = False
    stage: bool = False


def _rel(current: str, target: str) -> str:
    """The link from the page at ``current`` to ``target``, both paths from the site's root."""
    path, _, fragment = target.partition("#")
    relative = posixpath.relpath(path, start=posixpath.dirname(current) or ".")
    return relative + (f"#{fragment}" if fragment else "")


@dataclass
class _Site:
    """What one demo exports, and how a link in the audit UI maps to a file of this site."""

    slug: str
    profile_id: str
    run_numbers: list[int]
    metrics: list[str]
    draft_seqs: list[int]
    scope: str = ""  # what the audit pages call the run's project; the profile id when it is the default project

    def target(self, href: str) -> str | None:
        if href.startswith("#"):
            return href
        path, _, fragment = href.partition("#")
        path, _, query = path.partition("?")
        suffix = f"#{fragment}" if fragment else ""
        s = self.slug
        if path == "/admin":
            return f"{s}/index.html"
        match = re.fullmatch(r"/admin/runs/([^/]+)/(\d+)", path)
        if match:
            return f"{s}/run/{match.group(2)}.html{suffix}" if match.group(1) == (self.scope or self.profile_id) and int(match.group(2)) in self.run_numbers else None
        if path == "/admin/runs":
            return f"{s}/runs/index.html"
        if path == "/admin/compare":
            return f"{s}/compare/index.html"
        if path == "/admin/causal":
            wanted = re.search(r"(?:^|&)metric=([a-z0-9_]+)", query)
            return f"{s}/cause/{wanted.group(1)}.html" if wanted and wanted.group(1) in self.metrics else f"{s}/cause/index.html"
        fixed = {"/admin/rejections": "refused.html", "/admin/events": "events.html", "/admin/profiles": "profiles.html", "/admin/drafts": "drafts.html"}
        if path in fixed:
            return f"{s}/{fixed[path]}"
        if path == f"/admin/profiles/{self.profile_id}":
            return f"{s}/profile.html"
        match = re.fullmatch(r"/admin/drafts/(\d+)", path)
        if match and int(match.group(1)) in self.draft_seqs:
            return f"{s}/draft/{match.group(1)}.html"
        return None  # login, logout, new profile, other profiles: no static page

    def mapper(self, current: str) -> Any:
        def map_href(href: str) -> str | None:
            target = self.target(href)
            if target is None or target.startswith("#"):
                return target
            return _rel(current, target)

        return map_href


def _notice(site: _Site, title: str, runs: int, events: int, head_hash: str, current: str, extra: Markup = Markup("")) -> Markup:
    home = _rel(current, "index.html")
    return h(
        '<div class="banner info" id="site-notice"><a href="{}">← All demos</a> · Recorded replay of the <strong>{}</strong> demo ({} runs). {} '
        "Event log head <code>{}</code> ({} events, verified when this site was built).</div>{}",
        home, title, runs, LABEL, head_hash, events, extra,
    )


def _footer() -> Markup:
    return h('<p class="muted" id="site-footer">{}</p>', FOOTER)


def _wrap(page: str, notice: Markup, current: str, script: bool = False) -> str:
    """Put the notice after the opening of ``<main>`` and the footer before its end."""
    page = page.replace("<main>", f"<main>{notice}", 1).replace("</main>", f"{_footer()}</main>", 1)
    if script:
        page = page.replace("</body>", f'<script type="module" src="{_rel(current, "replay.js")}"></script></body>', 1)
    return page


def _replay_bar(site: _Site, number: int, total: int, phases: list[tuple[int, str]], audio: str | None, current: str) -> Markup:
    numbers = site.run_numbers
    here = numbers.index(number)
    prev_link = _rel(current, f"{site.slug}/run/{numbers[here - 1]}.html") if here > 0 else ""
    next_link = _rel(current, f"{site.slug}/run/{numbers[here + 1]}.html") if here < len(numbers) - 1 else ""
    current_phase = next(name for first, name in reversed(phases) if first <= number)
    phase_links = []
    for first, name in phases:
        link = _rel(current, f"{site.slug}/run/{first}.html")
        phase_links.append(h("<strong>{}</strong>", name) if name == current_phase else h('<a href="{}">{}</a>', link, name))
    options = join(h('<option value="{}"{}>{}×</option>', s, Markup(" selected") if s == 1 else Markup(""), s) for s in SPEEDS)
    previous = h('<a href="{}">◀ Previous run</a>', prev_link) if prev_link else h('<span class="muted">◀ Previous run</span>')
    following = h('<a href="{}">Next run ▶</a>', next_link) if next_link else h('<span class="muted">Next run ▶</span>')
    return h(
        '<div class="card" id="replay" data-index="{}" data-total="{}" data-prev="{}" data-next="{}" data-audio="{}">'
        '<p>{} <button type="button" id="replay-play" class="primary" aria-pressed="false">▶ Play</button> {} '
        '<label>Speed <select id="replay-speed">{}</select></label> <span id="replay-status" class="muted" aria-live="polite"></span></p>'
        '<p class="muted">Phase: {} · <span title="Left and right arrows step, space plays or pauses">keys: ← → space</span></p></div>',
        number, total, prev_link, next_link, audio or "", previous, following, options, join(phase_links, " · "),
    )


@dataclass
class Recording:
    """What a recorded demo's database holds, read once."""

    key: dict[str, Any]
    profile: Profile
    report: eventlog.VerifyReport
    runs: list[StoredRun]
    drafts: list[Any]
    events: list[dict[str, object]]
    run_events: dict[int, Any]
    clarifications: dict[int, Any]


async def load_recording(demo_id: str, recorded: Path) -> Recording:
    """Read a recorded demo. Raises ExportError when it is missing or its event log does not verify."""
    key = load_demo(demo_id)
    profile: Profile = registry.get(str(key["profile"]))
    db_path = recorded / f"{demo_id}.sqlite3"
    if not db_path.is_file():
        raise ExportError(f"No recording for {demo_id}: {db_path}. Make it with: app.py demo {demo_id} --record --llm")
    report = eventlog.verify_database(db_path)
    if not report.ok:
        raise ExportError(f"The recording of {demo_id} does not verify: " + "; ".join(p.message for p in report.problems))
    with tempfile.TemporaryDirectory() as scratch:
        copy = Path(scratch) / "recording.sqlite3"
        shutil.copy2(db_path, copy)  # the store opens its file for writing, so work on a copy
        store = await RunStore.open_runs(copy)
        try:
            runs = sorted(await store.list_runs(DEFAULT_USER_ID, profile.id), key=lambda r: r.run_number)
            drafts = await store.list_drafts()
            events = await store.list_events(100, 0)
            run_events = {r.run_number: await store.get_run_event(r.scope, r.run_number) for r in runs}
            clarifications = {
                r.run_number: await store.get_clarification(DEFAULT_USER_ID, r.run_number, profile.id, r.project_id or None)
                for r in runs
            }
        finally:
            await store.close()
    return Recording(key, profile, report, runs, drafts, events, run_events, clarifications)


async def _export_demo(demo_id: str, out: Path, recorded: Path, audio_present: set[str]) -> DemoExport:
    slug, title = SLUGS[demo_id]
    data = await load_recording(demo_id, recorded)
    key, profile, report, runs = data.key, data.profile, data.report, data.runs
    drafts, events, run_events, clarifications = data.drafts, data.events, data.run_events, data.clarifications
    by_run = {r.run_number: r for r in runs}
    numbers = [r.run_number for r in runs]
    measured = sorted({s.claim_predicate for r in runs for s in r.csp.provenance_ledger if s.span_id.startswith("run:") and ":meas:" in s.span_id and s.claim_predicate})
    site = _Site(slug, profile.id, numbers, measured, [d.seq for d in drafts], runs[0].scope if runs else "")
    phases: list[tuple[int, str]] = []
    for entry in key["runs"]:
        if not phases or phases[-1][1] != entry["phase"]:
            phases.append((int(entry["run"]), str(entry["phase"])))

    written = 0
    base = out / slug

    embedded = demo_id == STAGE_ID  # these pages are shown inside the stage, which has its own notice and controls

    def emit(rel_page: str, html: str, notice_extra: Markup = Markup(""), script: bool = False) -> None:
        nonlocal written
        current = f"{slug}/{rel_page}"
        page = staticize(html, site.mapper(current))
        if embedded:
            page = page.replace("</main>", f"{_footer()}</main>", 1)
        else:
            page = _wrap(page, _notice(site, title, len(runs), report.events, report.head_hash, current, notice_extra), current, script)
        target = base / rel_page
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(page, encoding="utf-8")
        written += 1

    # dashboard
    by_profile = {profile.id: len(runs)}
    conflicts = {profile.id: sum(1 for r in runs if r.csp.epistemic_summary.has_unresolved_conflict)}
    dashboard = pages.dashboard(pages.DashboardData(
        runs_by_profile=by_profile, conflicts_by_profile=conflicts, rejections=0, events=report.events, verify_ok=True,
        verify_problems=[], head_hash=report.head_hash, backfilled=report.backfilled,
        profiles=[(profile.id, profile.name, profile.version, True)], profile_problems={}, advisor="NullAdvisor",
        engine_version=package_version("capme"), csp_version=CSP_VERSION, db_path="the recorded demo",
    ), CSRF)
    start = h('<p><a href="{}"><strong>Start the replay at run {}</strong></a></p>', _rel(f"{slug}/index.html", f"{slug}/run/{numbers[0]}.html"), numbers[0])
    emit("index.html", str(dashboard), start)

    emit("runs/index.html", str(pages.runs_list(runs, [profile.id], profile.id, "", "", "", 0, PAGE_SIZE, len(runs), CSRF)))

    for run in runs:
        emit(f"run/{run.run_number}.html", _run_page(run, by_run, run_events, clarifications), _replay_bar(site, run.run_number, len(runs), phases, _audio_for(demo_id, run.run_number, audio_present), f"{slug}/run/{run.run_number}.html"), script=True)

    pairs = list(zip(numbers, numbers[1:], strict=False))
    for a, b in pairs:
        result = service.diff_runs(DEFAULT_USER_ID, by_run[a], by_run[b], profile)
        emit(f"compare/{a}-{b}.html", str(pages.compare_page([profile.id], profile.id, runs, a, b, result, None, CSRF)))
    pair_rows = join(h('<li><a href="{}">run {} and run {}</a></li>', f"{a}-{b}.html", a, b) for a, b in pairs)
    emit("compare/index.html", str(pages.layout("Compare", h("<h1>Compare two runs</h1><p class=\"sub\">Each run with the one before it.</p><ul>{}</ul>", pair_rows), "/admin/compare", CSRF)))

    for metric in ["", *measured]:
        result = service.causal_response(DEFAULT_USER_ID, runs, metric or None, profile)
        links = join(h('<a href="{}">{}</a>', "index.html" if not m else f"{m}.html", m or "default") for m in ["", *measured])
        emit(f"cause/{metric or 'index'}.html", str(pages.causal_page([profile.id], profile.id, metric, result, CSRF)), h('<p class="muted">Measurement: {}</p>', links))

    emit("refused.html", str(pages.rejections_page([], CSRF)))
    emit("events.html", str(pages.events_page(events, report, 0, 100, CSRF)))
    infos = [i for i in registry.list() if i.id == profile.id]
    emit("profiles.html", str(pages.profiles_page(infos, {}, CSRF)))
    text = json.dumps(profile.model_dump(mode="json", by_alias=True), indent=2, ensure_ascii=False)
    emit("profile.html", str(pages.profile_editor(profile.id, True, text, profile.version, "", "", None, None, False, CSRF)))
    emit("drafts.html", str(pages.drafts_page(drafts, True, CSRF)))
    for draft in drafts:
        emit(f"draft/{draft.seq}.html", str(pages.draft_detail(draft, False, None, CSRF)))

    audio_files = sum(1 for n in numbers if _audio_for(demo_id, n, audio_present))
    return DemoExport(demo_id, slug, len(runs), written, report.head_hash, report.events, audio_files)


async def _export_stage(out: Path, recorded: Path, replies: dict[str, Any], capme_built: bool = False) -> int:
    """The phone-and-desktop stage for the recorded session, and the audit pages of sentences that stored no run."""
    slug = SLUGS[STAGE_ID][0]
    data = await load_recording(STAGE_ID, recorded)
    numbers = [r.run_number for r in data.runs]
    answered = {str(e["subject"]): e for e in data.events if e["kind"] == eventlog.QUESTION_ANSWERED}
    targets: dict[int, dict[str, str]] = {}
    turn_pages: dict[int, str] = {}
    for index, step in enumerate(replies["steps"], 1):
        reply = step["reply"]
        run = reply.get("run_number")
        entry: dict[str, str] = {}
        event = answered.get(f"{STAGE_ID}-{index:02d}")
        page = export_stage._turn_page(index, step, event, "Hammer in Nepal")
        if run in numbers:
            entry["turn"] = f"run/{run}.html"
            at = numbers.index(run)
            if at > 0:
                entry["compare"] = f"compare/{numbers[at - 1]}-{run}.html"
            if reply.get("answers"):
                entry["answer"] = f"turn/{index}.html"
                turn_pages[index] = page
        else:
            entry["turn"] = f"turn/{index}.html"
            turn_pages[index] = page
        targets[index] = entry
    tamper = _tamper(recorded)
    shots = sorted((STATIC_DIR / "phone").glob("*.png")) if (STATIC_DIR / "phone").is_dir() else []
    for shot in shots:
        (out / slug / "phone").mkdir(parents=True, exist_ok=True)
        shutil.copy2(shot, out / slug / "phone" / shot.name)
    capme_link = "../capme/index.html?demo=hammer" if capme_built else ""
    return export_stage.write_stage(out, slug, replies, targets, data.report.head_hash, data.report.events, turn_pages, tamper, capme_link, [f"phone/{shot.name}" for shot in shots])


TAMPER = ("100 inch", "10 inch")


def _tamper(recorded: Path) -> str:
    """Verify the recording, then verify a throwaway copy with one stored narration edited."""
    import sqlite3

    source = recorded / f"{STAGE_ID}.sqlite3"
    intact = eventlog.verify_database(source)
    with tempfile.TemporaryDirectory() as scratch:
        copy = Path(scratch) / "edited.sqlite3"
        shutil.copy2(source, copy)
        db = sqlite3.connect(copy)
        try:
            row = db.execute("SELECT run_number FROM runs WHERE narration_text LIKE ? ORDER BY run_number LIMIT 1", (f"%{TAMPER[0]}%",)).fetchone()
            if row is None:
                raise ExportError(f"The recording has no run that says {TAMPER[0]!r}, so the tamper demo has nothing to edit.")
            db.execute("UPDATE runs SET narration_text = replace(narration_text, ?, ?) WHERE run_number = ?", (TAMPER[0], TAMPER[1], row[0]))
            db.commit()
        finally:
            db.close()
        edited = eventlog.verify_database(copy)
    if edited.ok or not intact.ok:
        raise ExportError("The tamper demo did not behave: the intact log must verify and the edited copy must not.")
    return export_stage.tamper_page(SLUGS[STAGE_ID][0], intact, edited, TAMPER[0], TAMPER[1], int(row[0]))


def _audio_for(demo_id: str, number: int, present: set[str]) -> str | None:
    name = f"audio/{demo_id}/{number:02d}.mp3"
    return f"../../{name}" if name in present else None


def _run_page(run: StoredRun, by_run: dict[int, StoredRun], events: dict[int, Any], clarifications: dict[int, Any]) -> str:
    event = events.get(run.run_number)
    matches: bool | None = None
    if event is not None:
        payload = json.loads(str(event["payload"]))
        from capme.csp.validator import csp_to_json

        matches = (payload.get("csp_sha256") == eventlog.sha256_text(csp_to_json(run.csp).decode("utf-8"))
                   and payload.get("narration_sha256") == eventlog.sha256_text(run.narration_text))
    earlier = {n: r.narration_text for n, r in by_run.items() if n < run.run_number}
    try:
        validate_csp_wrapper(run.csp, run.narration_text, run.run_number, earlier)
        banner = ("ok", "The engine's validator accepts this CSP against the narrations it cites (checked when this site was built).")
    except ValueError as exc:
        banner = ("bad", f"The engine's validator rejects this CSP: {exc}")
    return str(pages.run_detail(run, event, matches, clarifications.get(run.run_number), banner, CSRF))


def _landing(out: Path, results: list[DemoExport], capme: bool) -> None:
    cards = []
    if any(r.demo_id == STAGE_ID for r in results):
        cards.append(h(
            '<div class="card"><h2><a href="hammer/stage.html">Phone and desktop, side by side</a></h2>'
            "<p>One recorded session in a hammer project: what the phone showed and said, next to the notebook's audit of the same moment. "
            'One play button moves both. <a href="hammer/stage.html">Open the stage</a>.</p></div>'
        ))
    for r in results:
        _, title = SLUGS[r.demo_id]
        cards.append(h(
            '<div class="card"><h2><a href="{0}/index.html">{1}</a></h2><p>{2} recorded runs. The notebook\'s own audit pages, rendered from the recording. '
            '<a href="{0}/run/1.html">Start the replay</a>.</p><p class="muted">Event log head <code>{3}</code></p></div>',
            r.slug, title, r.runs, r.head_hash[:16] + "…",
        ))
    if capme:
        cards.append(h('<div class="card"><h2><a href="capme/index.html">CAPME audit</a></h2><p>The same garage story in the CAPME desktop audit: ledger, claims, spans, check runs and an approved profile change.</p></div>'))
    body = h(
        '<h1>Garage Lab Notebook: recorded demos</h1><p class="sub">A voice notebook where an LLM may propose what a rule parser missed, and deterministic code decides what is kept. '
        "Every kept value cites the speaker's exact words.</p>{}<div class=\"banner info\">{} Audio is not recorded yet: a run's clip plays only if its file exists.</div><p class=\"muted\">{}</p>",
        join(cards), LABEL, FOOTER,
    )
    (out / "index.html").write_text(str(pages.layout("Garage Lab Notebook: recorded demos", body)), encoding="utf-8")


def vercel_config() -> dict[str, Any]:
    """Headers for every file. The audit pages get the audit UI's own, with scripts and audio from the site itself.

    The CAPME demo under /capme/ is a small React app, so it also needs to read its recording from the site
    (connect-src) and its stylesheet. It still loads nothing from anywhere else.
    """
    common = [
        {"key": "X-Content-Type-Options", "value": "nosniff"},
        {"key": "X-Frame-Options", "value": "DENY"},
        {"key": "Referrer-Policy", "value": "no-referrer"},
    ]
    same_origin = [{**h, "value": "SAMEORIGIN"} if h["key"] == "X-Frame-Options" else h for h in common]
    return {
        "headers": [
            {"source": "/capme/(.*)", "headers": [{"key": "Content-Security-Policy", "value": CAPME_CSP_HEADER}, *common]},
            {"source": "/hammer/stage.html", "headers": [{"key": "Content-Security-Policy", "value": STAGE_CSP_HEADER}, *same_origin]},
            {"source": "/hammer/((?!stage\\.html$).*)", "headers": [{"key": "Content-Security-Policy", "value": FRAMED_CSP_HEADER}, *same_origin]},
            {"source": "/((?!capme/|hammer/).*)", "headers": [{"key": "Content-Security-Policy", "value": CSP_HEADER}, *common]},
        ],
    }


def _copy_capme(out: Path, recorded: Path, build: Path) -> bool:
    """Copy the built Demo 3 into the site, after checking that it holds today's recording. False when it is not built."""
    from .export_capme import build_fixture, fixture_text

    if not (build / "index.html").is_file():
        return False
    fresh = fixture_text(build_fixture(asyncio.run(load_recording("joinery-mallet", recorded))))
    built = build / "data" / "fixture.json"
    if not built.is_file() or built.read_text(encoding="utf-8") != fresh:
        raise ExportError("The CAPME demo was built from an older recording. Run: app.py export-site --build")
    if (recorded / f"{STAGE_ID}.sqlite3").is_file():
        from .export_capme import HAMMER_ID, HAMMER_LABEL

        hammer = fixture_text(build_fixture(asyncio.run(load_recording(STAGE_ID, recorded)), HAMMER_ID, HAMMER_ID, HAMMER_LABEL))
        built_hammer = build / "data" / "hammer.json"
        if not built_hammer.is_file() or built_hammer.read_text(encoding="utf-8") != hammer:
            raise ExportError("The CAPME demo was built from an older hammer recording. Run: app.py export-site --build")
    shutil.copytree(build, out / "capme")
    return True


def export_site(out: Path = DEFAULT_OUT, recorded: Path = RECORDED_DIR, demos: tuple[str, ...] = DEMO_IDS, capme_build: Path | None = None) -> ExportResult:
    """Write the static site into ``out``. A folder that is not empty must hold the export marker."""
    if out.exists() and any(out.iterdir()):
        if not (out / MARKER).is_file():
            raise ExportError(f"{out} is not empty and was not made by this export, so it was left alone.")
        for child in out.iterdir():
            shutil.rmtree(child) if child.is_dir() else child.unlink()
    out.mkdir(parents=True, exist_ok=True)
    (out / MARKER).write_text("Made by app.py export-site. This folder may be emptied and rewritten.\n", encoding="utf-8")
    present = {f"audio/{p.parent.name}/{p.name}" for p in AUDIO_SRC.glob("*/*.mp3")} if AUDIO_SRC.is_dir() else set()
    for name in present:
        (out / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(SITE_DIR / name, out / name)
    shutil.copy2(STATIC_DIR / "replay.js", out / "replay.js")
    shutil.copy2(STATIC_DIR / "stage.js", out / "stage.js")
    result = ExportResult(out)
    for demo_id in demos:
        result.demos.append(asyncio.run(_export_demo(demo_id, out, recorded, present)))
    replies = export_stage.load_replies(recorded, STAGE_ID)
    if replies is not None and (recorded / f"{STAGE_ID}.sqlite3").is_file():
        result.demos.append(asyncio.run(_export_demo(STAGE_ID, out, recorded, present)))
        result.demos[-1].pages += asyncio.run(_export_stage(out, recorded, replies, (capme_build if capme_build is not None else CAPME_BUILD).joinpath('index.html').is_file()))
        result.stage = True
    capme = "joinery-mallet" in demos and _copy_capme(out, recorded, capme_build if capme_build is not None else CAPME_BUILD)
    result.capme = capme
    _landing(out, result.demos, capme)
    (out / "vercel.json").write_text(json.dumps(vercel_config(), indent=2) + "\n", encoding="utf-8")
    result.pages = sum(d.pages for d in result.demos) + 1
    return result
