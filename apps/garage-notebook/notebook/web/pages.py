"""Page renderers for the audit UI. Data in, safe markup out. No request handling here."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from capme.csp.models import CSP
from capme.epistemic.allen import interval_of, relation
from capme.epistemic.belnap import claim_value, dominant, node_value
from capme.epistemic.conflicts import classified_pairs

from ..state import CONTEXT_PREFIX, span_kind
from ..storage import StoredDraft, StoredRejection, StoredRun
from .markup import Markup, badge, esc, h, join, path_part, table, url

STYLE = Markup("""
:root { color-scheme: light dark; --bg:#fbfbfa; --fg:#1d1d1b; --muted:#6b6b66; --line:#d9d9d3; --card:#fff;
        --ok:#1f7a3d; --warn:#b26a00; --bad:#b3261e; --info:#245fa8; }
@media (prefers-color-scheme: dark) { :root { --bg:#171716; --fg:#ececea; --muted:#9a9a94; --line:#33332f; --card:#1f1f1d;
        --ok:#58c47d; --warn:#e0a040; --bad:#ff7b72; --info:#7aaeea; } }
* { box-sizing: border-box; }
body { margin:0; font:15px/1.5 system-ui, sans-serif; background:var(--bg); color:var(--fg); }
header { border-bottom:1px solid var(--line); padding:10px 20px; display:flex; gap:18px; align-items:center; flex-wrap:wrap; }
header a { color:var(--fg); text-decoration:none; }
header a.on { font-weight:600; border-bottom:2px solid var(--info); }
header .brand { font-weight:700; margin-right:8px; }
header form { margin-left:auto; }
main { padding:20px; max-width:1200px; margin:0 auto; }
h1 { font-size:22px; margin:0 0 4px; } h2 { font-size:17px; margin:26px 0 8px; } h3 { font-size:15px; margin:16px 0 6px; }
.sub { color:var(--muted); margin:0 0 16px; }
.card { background:var(--card); border:1px solid var(--line); border-radius:8px; padding:12px 16px; margin:10px 0; }
.grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(170px,1fr)); gap:10px; }
.tile { background:var(--card); border:1px solid var(--line); border-radius:8px; padding:10px 14px; }
.tile .n { font-size:26px; font-weight:700; } .tile .l { color:var(--muted); font-size:13px; }
table { border-collapse:collapse; width:100%; font-size:13.5px; background:var(--card); }
th, td { border:1px solid var(--line); padding:5px 8px; text-align:left; vertical-align:top; }
th { background:rgba(128,128,128,.12); font-weight:600; }
code, pre, .mono { font-family:ui-monospace, SFMono-Regular, Menlo, monospace; font-size:12.5px; }
pre { background:var(--card); border:1px solid var(--line); border-radius:6px; padding:10px; overflow:auto; max-height:420px; }
.quote { border-left:3px solid var(--line); padding:2px 10px; margin:6px 0; white-space:pre-wrap; word-break:break-word; }
.badge { display:inline-block; padding:1px 8px; border-radius:10px; font-size:12px; border:1px solid currentColor; }
.ok { color:var(--ok); } .warn { color:var(--warn); } .bad { color:var(--bad); } .info { color:var(--info); }
.banner { padding:10px 14px; border-radius:8px; border:1px solid currentColor; margin:10px 0; }
.muted { color:var(--muted); }
a { color:var(--info); }
input[type=text], input[type=password], input[type=search], select { padding:6px 8px; border:1px solid var(--line); border-radius:6px; background:var(--card); color:var(--fg); }
button { padding:6px 12px; border:1px solid var(--line); border-radius:6px; background:var(--card); color:var(--fg); cursor:pointer; }
button.primary { border-color:var(--info); color:var(--info); }
.filters { display:flex; gap:10px; flex-wrap:wrap; align-items:end; margin:10px 0; }
.filters label { display:flex; flex-direction:column; font-size:12px; color:var(--muted); gap:2px; }
tr.conflict td { background:rgba(179,38,30,.08); }
""")

NAV = [("/admin", "Dashboard"), ("/admin/runs", "Runs"), ("/admin/compare", "Compare"), ("/admin/causal", "Cause"),
       ("/admin/projects", "Projects"), ("/admin/questions", "Questions"), ("/admin/rejections", "Refused"), ("/admin/events", "Event log"), ("/admin/profiles", "Profiles"), ("/admin/drafts", "Drafts")]

NOT_COMPUTED = "not computed (needs a span-entailment classifier, see docs/engine-usage.md)"


def layout(title: str, body: Markup, active: str = "", csrf: str | None = None) -> Markup:
    links = join(
        h('<a href="{}"{}>{}</a>', path, Markup(' class="on"') if path == active else Markup(""), label)
        for path, label in NAV
    )
    logout = (
        h('<form method="post" action="/admin/logout"><input type="hidden" name="csrf" value="{}"><button>Log out</button></form>', csrf)
        if csrf else Markup("")
    )
    nav = h('<header><span class="brand">Notebook audit</span>{}{}</header>', links, logout) if csrf else Markup("")
    return h(
        '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
        "<title>{} - Notebook audit</title><style>{}</style></head><body>{}<main>{}</main></body></html>",
        title, STYLE, nav, body,
    )


def message_page(title: str, message: str, kind: str = "info") -> Markup:
    return layout(title, h('<h1>{}</h1><div class="banner {}">{}</div>', title, kind, message))


def login_page(error: str | None = None, disabled_reason: str | None = None) -> Markup:
    if disabled_reason:
        return message_page("Admin is off", disabled_reason, "warn")
    problem = h('<div class="banner bad">{}</div>', error) if error else Markup("")
    return layout("Log in", h(
        '<h1>Log in</h1><p class="sub">Enter the admin token (the value of NOTEBOOK_ADMIN_TOKEN).</p>{}'
        '<form method="post" action="/admin/login"><p><input type="password" name="token" autocomplete="current-password" autofocus size="40"></p>'
        '<p><button class="primary">Log in</button></p></form>', problem))


def _tile(label: str, value: Any, kind: str = "") -> Markup:
    return h('<div class="tile"><div class="n {}">{}</div><div class="l">{}</div></div>', kind, value, label)


@dataclass(frozen=True)
class DashboardData:
    runs_by_profile: dict[str, int]
    conflicts_by_profile: dict[str, int]
    rejections: int
    events: int
    verify_ok: bool
    verify_problems: list[str]
    head_hash: str
    backfilled: int
    profiles: list[tuple[str, str, int, bool]]  # id, name, version, built_in
    profile_problems: dict[str, str]
    advisor: str
    engine_version: str
    csp_version: str
    db_path: str


def dashboard(data: DashboardData, csrf: str) -> Markup:
    total = sum(data.runs_by_profile.values())
    conflicts = sum(data.conflicts_by_profile.values())
    tiles = join([
        _tile("Stored runs (CSPs)", total),
        _tile("With a conflict", conflicts, "warn" if conflicts else ""),
        _tile("Refused narrations", data.rejections, "warn" if data.rejections else ""),
        _tile("Events logged", data.events),
        _tile("Event log", "intact" if data.verify_ok else "BROKEN", "ok" if data.verify_ok else "bad"),
        _tile("Profiles", len(data.profiles)),
    ])
    per_profile = table(
        ["Project", "Runs", "With a conflict"],
        [[h('<a href="{}">{}</a>', url("/admin/runs", profile=p), p), n, data.conflicts_by_profile.get(p, 0)]
         for p, n in sorted(data.runs_by_profile.items())] or [["(none yet)", 0, 0]],
    )
    verify = (
        h('<p class="ok">The chain is intact and every stored run matches its event.</p>') if data.verify_ok
        else h('<div class="banner bad"><strong>Problems found:</strong><ul>{}</ul></div>',
               join(h("<li>{}</li>", p) for p in data.verify_problems))
    )
    notes = []
    if data.backfilled:
        notes.append(h('<p class="muted">{} run(s) were logged only when the event log was introduced. '
                       "If they were altered before then, the log cannot know.</p>", data.backfilled))
    profiles = table(
        ["Id", "Name", "Version", "Kind"],
        [[h('<a href="{}">{}</a>', "/admin/profiles/" + path_part(pid), pid), name, v, "built-in" if b else "yours"]
         for pid, name, v, b in data.profiles],
    )
    broken = (
        h('<div class="banner warn"><strong>Profile files that did not load:</strong><ul>{}</ul></div>',
          join(h("<li><code>{}</code>: <pre>{}</pre></li>", n, m) for n, m in data.profile_problems.items()))
        if data.profile_problems else Markup("")
    )
    system = table(["Part", "State"], [
        ["Classifier (JEV / tev1)", h("{} {}", data.advisor, badge("not configured", "warn") if data.advisor == "NullAdvisor" else badge("on", "ok"))],
        ["Engine (capme)", data.engine_version],
        ["CSP version written", data.csp_version],
        ["Database", h("<code>{}</code>", data.db_path)],
        ["Event log head", h("<code>{}</code>", data.head_hash)],
    ])
    body = h(
        '<h1>Dashboard</h1><p class="sub">Everything the notebook has stored, and whether it still checks out.</p>'
        '<div class="grid">{}</div><h2>Runs by project</h2>{}<h2>Integrity</h2>{}{}<h2>Profiles</h2>{}{}<h2>System</h2>{}',
        tiles, per_profile, verify, join(notes), profiles, broken, system,
    )
    return layout("Dashboard", body, "/admin", csrf)


def projects_page(rows: list[dict[str, Any]], csrf: str) -> Markup:
    body_rows = [
        [h('<a href="{}">{}</a>', url("/admin/runs", profile=r["id"]), r["id"]), r["name"], r["profile"], r["runs"],
         r["conflicts"], r["sessions"], r["last"][:19].replace("T", " "), "archived" if r["archived"] else ""]
        for r in rows
    ]
    body = h(
        '<h1>Projects</h1><p class="sub">Each project keeps its own runs, numbered from 1, and is checked only against itself. '
        "A session is a stretch of entries with no gap over three hours.</p>{}",
        table(["Project", "Name", "Kind", "Runs", "With a conflict", "Sessions", "Last entry", ""], body_rows)
        if body_rows else h('<p class="muted">No projects yet.</p>'),
    )
    return layout("Projects", body, "/admin/projects", csrf)


_ANSWER_BADGE = {"notebook": "ok", "advice": "info", "unverified": "warn", "unavailable": "bad"}


def questions_page(events: list[dict[str, Any]], csrf: str) -> Markup:
    rows = []
    for event in events:
        project = str(event.get("project", ""))
        for item in event.get("answers", []):
            cites = join(
                (h('<a href="{}"><code>{}</code></a>', f"/admin/runs/{path_part(project)}/{str(c).split(':')[1]}#span-{c}", c)
                 for c in item.get("cites", []) if str(c).startswith("run:")),
                " ",
            )
            kind = str(item.get("kind"))
            rows.append([
                str(event["at"])[:19].replace("T", " "), project, item.get("question"),
                badge(kind, _ANSWER_BADGE.get(kind, "info")), item.get("answer"), cites or "",
                f"{item.get('model') or ''} {item.get('latency_s') or ''}s".strip() if item.get("model") else "",
                item.get("reason") or "",
            ])
    body = h(
        "<h1>Questions</h1><p class=\"sub\">Every question that was answered, newest first. "
        "<strong>notebook</strong> answers cite stored spans and every number in them was checked against those spans. "
        "<strong>advice</strong> is the model's general knowledge: it cites nothing, is spoken with a label and changes nothing. "
        "<strong>unverified</strong> means the model claimed the notebook but the check failed.</p>{}",
        table(["When", "Project", "Question", "Kind", "Answer", "Cites", "Model", "Why not verified"], rows)
        if rows else h('<p class="muted">No questions yet.</p>'),
    )
    return layout("Questions", body, "/admin/questions", csrf)


def _earcon_badge(csp: CSP) -> Markup:
    cue = csp.epistemic_summary.earcon_cue
    name = cue.name if cue else "none"
    return badge(name, "bad" if name == "ALERT_CONFLICT" else "ok" if name == "CHIME_VERIFIED" else "info")


def runs_list(
    rows: list[StoredRun], profiles: list[str], profile: str | None, conflict: str, earcon: str,
    query: str, offset: int, limit: int, total: int, csrf: str,
) -> Markup:
    def option(value: str, label: str, current: str | None) -> Markup:
        return h('<option value="{}"{}>{}</option>', value, Markup(" selected") if value == (current or "") else Markup(""), label)

    filters = h(
        '<form class="filters" method="get" action="/admin/runs">'
        '<label>Project<select name="profile">{}</select></label>'
        '<label>Conflict<select name="conflict">{}</select></label>'
        '<label>Earcon<select name="earcon">{}</select></label>'
        '<label>Words in the narration<input type="search" name="q" value="{}" maxlength="100"></label>'
        "<button class=\"primary\">Filter</button></form>",
        join([option("", "all", profile)] + [option(p, p, profile) for p in profiles]),
        join(option(v, label, conflict) for v, label in [("", "any"), ("yes", "with a conflict"), ("no", "without")]),
        join(option(v, v or "any", earcon) for v in ["", "CHIME_VERIFIED", "ALERT_CONFLICT", "TONE_INFERRED", "TONE_SPECULATIVE"]),
        query,
    )
    body_rows = []
    for run in rows:
        csp = run.csp
        flagged = csp.epistemic_summary.has_unresolved_conflict
        link = h('<a href="{}">{}</a>', f"/admin/runs/{path_part(run.scope)}/{run.run_number}", f"{run.scope} #{run.run_number}")
        body_rows.append(h(
            '<tr class="{}"><td>{}</td><td>{}</td><td class="mono">{}</td><td>{}</td><td>{}</td></tr>',
            "conflict" if flagged else "", link, _earcon_badge(csp), run.captured_at[:19].replace("T", " "),
            run.narration_text[:160] + ("…" if len(run.narration_text) > 160 else ""), csp.spoken_projection.bluf_headline,
        ))
    pager = []
    if offset > 0:
        pager.append(h('<a href="{}">← newer</a>', url("/admin/runs", profile=profile, conflict=conflict, earcon=earcon, q=query, offset=max(offset - limit, 0))))
    if offset + limit < total:
        pager.append(h('<a href="{}">older →</a>', url("/admin/runs", profile=profile, conflict=conflict, earcon=earcon, q=query, offset=offset + limit)))
    body = h(
        '<h1>Runs</h1><p class="sub">{} match. Newest first.</p>{}'
        '<table><thead><tr><th>Run</th><th>Earcon</th><th>Captured</th><th>What was said</th><th>What was spoken back</th></tr></thead><tbody>{}</tbody></table><p>{}</p>',
        total, filters, join(body_rows) or h('<tr><td colspan="5" class="muted">No runs match.</td></tr>'), join(pager, " · "),
    )
    return layout("Runs", body, "/admin/runs", csrf)


def _span_link(span_id: str) -> Markup:
    return h('<a href="#span-{}"><code>{}</code></a>', span_id, span_id)


def _kind_of(span_id: str, span: Any) -> str:
    if span_id.startswith(CONTEXT_PREFIX):
        return "carried from an earlier run"
    return {"change": "change", "meas": "measurement", "prior": "stated old value", "phrase": "quoted phrase",
            "note": "note"}.get(
        span_kind(span) or "", "other")


def _llm_record(event: dict[str, Any] | None) -> dict[str, Any] | None:
    """What the model did for this run, from the run's event. None when the model was not asked."""
    if event is None:
        return None
    try:
        record = json.loads(str(event["payload"])).get("llm")
    except (ValueError, KeyError, AttributeError):
        return None
    return record if isinstance(record, dict) else None


def _model_section(record: dict[str, Any] | None) -> Markup:
    """The model's proposals for a run, each with the verifier's verdict. Shown only when the model was on."""
    if record is None:
        return Markup("")
    if record.get("error") == "nothing_to_ask":
        return h('<h2>Model proposals and the verifier\'s verdict</h2><p class="muted">The model was not asked: the rules read every part of this run that can hold a value.</p>')
    reply_made = record.get("input_tokens") is not None
    if reply_made:
        cost = record.get("cost")
        where = "answered from the saved cache" if record.get("cached") else "a live call"
        facts = h(
            '<p class="muted">Model <code>{}</code>, prompt <code>{}</code>: {}. Tokens in/out: {} / {}. Latency of the call: {} s. Cost: {}.</p>',
            record.get("model"), record.get("prompt_version"), where, record.get("input_tokens"), record.get("output_tokens"),
            record.get("latency_s"), f"${cost:.5f}" if isinstance(cost, (int, float)) else "not computed (no price configured)",
        )
    else:
        facts = h('<p class="muted">Model <code>{}</code>, prompt <code>{}</code>: no answer was received.</p>', record.get("model"), record.get("prompt_version"))
    problem = h('<div class="banner warn">The model was not used for this run ({}). The rules alone read it.</div>', record["error"]) if record.get("error") else Markup("")
    asked = h('<p>Text sent to the model (only what no rule understood):</p>{}', join(h('<div class="quote">{}</div>', t) for t in record.get("asked", []))) if record.get("asked") else Markup("")
    accepted = [[h('<a href="#span-{}"><code>{}</code></a>', a["span_id"], a["span_id"]), a["variable"], "" if a.get("old") is None else a["old"], a["new"],
                 h('<div class="quote">{}</div>', a["quote"]), badge("accepted", "ok")] for a in record.get("accepted", [])]
    refused = [["", r["variable"], "", r["new"], h('<div class="quote">{}</div>', r["quote"]), badge(f"refused: {r['reason']}", "bad")] for r in record.get("rejected", [])]
    table_html = table(["Span", "Variable", "Old", "New", "Quote", "Verifier"], accepted + refused) if accepted or refused else h('<p class="muted">The model proposed nothing.</p>')
    return h(
        "<h2>Model proposals and the verifier's verdict</h2>"
        '<p class="muted">The model only proposes. An item is stored only if its quote is in the narration, its value is read again from the quote, and the profile allows it.</p>{}{}{}{}',
        facts, problem, asked, table_html,
    )


def run_detail(
    run: StoredRun, event: dict[str, Any] | None, event_matches: bool | None, clarification: Any,
    banner: tuple[str, str] | None, csrf: str,
) -> Markup:
    csp = run.csp
    model_html = _model_section(_llm_record(event))
    summary = csp.epistemic_summary
    spans = {s.span_id: s for s in csp.provenance_ledger}

    status = join([
        _earcon_badge(csp), " ",
        badge("conflict" if summary.has_unresolved_conflict else "no conflict", "bad" if summary.has_unresolved_conflict else "ok"), " ",
        badge(f"dominant: {summary.dominant_derivation.name if summary.dominant_derivation else 'none'}", "info"),
    ])
    head = h(
        '<h1>{} run {}</h1><p class="sub"><a href="/admin/runs">All runs</a> · captured {} · request <code>{}</code> · '
        'profile <a href="{}">{}</a> {}</p><p>{}</p>',
        run.scope, run.run_number, run.captured_at, run.request_id, "/admin/profiles/" + path_part(run.profile_id), run.profile_id,
        h("(version hash <code>{}</code>)", run.profile_hash[:12]) if run.profile_hash else h('<span class="muted">(recorded before profile hashes existed)</span>'),
        status,
    )
    alert = h('<div class="banner {}">{}</div>', banner[0], banner[1]) if banner else Markup("")
    said = h('<h2>What was said</h2><div class="quote">{}</div>', run.narration_text)
    spoken = h(
        '<h2>What was spoken back</h2><div class="quote">{}</div><p class="muted">Follow-up prompt: {}</p><p class="muted">Voice commands: {}</p>',
        csp.spoken_projection.bluf_headline, csp.spoken_projection.voice_options_prompt,
        join((h("<code>{}</code> → <code>{}</code>", t.phrase, t.mapped_action_id) for t in csp.spoken_projection.grammar_triggers), "; "),
    )

    from_model = {a["span_id"] for a in (_llm_record(event) or {}).get("accepted", [])}
    span_rows = []
    for s in csp.provenance_ledger:
        span_rows.append(h(
            '<tr id="span-{}"><td><code>{}</code></td><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td class="mono">{}</td><td class="mono">{}</td><td>{}</td></tr>',
            s.span_id, s.span_id,
            h('{} <span class="badge info">from the model</span>', _kind_of(s.span_id, s)) if s.span_id in from_model else _kind_of(s.span_id, s),
            s.entity_key, s.claim_predicate, s.value,
            s.valid_from.isoformat() if s.valid_from else "−∞", s.valid_to.isoformat() if s.valid_to else "+∞",
            h('<div class="quote">{}</div><span class="muted">{} bytes {}–{}</span>', s.text, s.source_title, s.byte_start, s.byte_end),
        ))
    spans_html = h(
        '<h2>Spans: the facts, and the exact words that support each</h2><p class="muted">The engine\'s validator fetched each span\'s words from the narration it cites.</p>'
        '<table><thead><tr><th>Span</th><th>Kind</th><th>Entity</th><th>Predicate</th><th>Value</th><th>Valid from</th><th>Valid to</th><th>Evidence</th></tr></thead><tbody>{}</tbody></table>',
        join(span_rows) or h('<tr><td colspan="8" class="muted">No spans.</td></tr>'),
    )

    pair_rows = []
    for a, b, pair_class in classified_pairs(csp.provenance_ledger):
        rel = relation(interval_of(a), interval_of(b))
        kind = {"CONFLICT_DETECTED": "bad", "TEMPORAL_EVOLUTION": "info", "CONSISTENT": "ok"}[pair_class.name]
        pair_rows.append([_span_link(a.span_id), _span_link(b.span_id), h("{} <code>{}</code>", rel.name.replace("_", " ").lower(), rel.value),
                          h("{} → {}", a.value, b.value), badge(pair_class.name, kind)])
    allen = h(
        "<h2>Allen: how pairs of spans relate in time</h2>"
        '<p class="muted">The engine compares every two spans about the same thing. A different value over overlapping time is a contradiction. A different value one after the other is a legitimate change.</p>{}',
        table(["Span A", "Span B", "A relates to B", "Values", "Engine's verdict"], pair_rows) if pair_rows else h('<p class="muted">No two spans are about the same thing.</p>'),
    )

    nodes = csp.visual_topology.nodes if csp.visual_topology else []
    node_rows = [[_span_link(n.id), n.label, badge(n.status.name, "bad" if n.status.name == "CONFLICT" else ""), n.epistemic_type.name,
                  h("<strong>{}</strong>", node_value(n).value), n.criticality_weight] for n in nodes]
    edges = csp.visual_topology.edges if csp.visual_topology else []
    belnap = h(
        "<h2>Belnap: what the engine concluded about each fact</h2>"
        '<p class="muted">T = established, N = unverified, B = both true and false (a contradiction). The dominant derivation is the join of all values: <strong>{}</strong>.</p>{}'
        "<h3>Edges the engine drew (PRECEDES)</h3>{}",
        dominant(csp).name,
        table(["Node", "Label", "Status", "Derivation", "Belnap", "Weight"], node_rows) if node_rows else h('<p class="muted">No nodes.</p>'),
        table(["From", "To", "Kind"], [[_span_link(e.source), _span_link(e.target), e.kind.name] for e in edges]) if edges else h('<p class="muted">None.</p>'),
    )

    claim_rows = []
    for c in csp.audit_claims:
        claim_rows.append([
            badge(c.derivation.name, "bad" if c.derivation.name == "CONFLICT_DETECTED" else "info"), claim_value(c, csp).value, c.statement,
            join((_span_link(i) for i in c.cited_span_ids), " "),
            h("{}", c.confidence) if c.confidence is not None else h('<span class="muted">{}</span>', NOT_COMPUTED),
        ])
    claims = h("<h2>Audit claims</h2>{}", table(["Derivation", "Belnap", "Statement", "Cites", "Confidence"], claim_rows) if claim_rows else h('<p class="muted">No claims.</p>'))

    matrix = Markup("")
    if csp.comparative_matrix:
        m = csp.comparative_matrix
        matrix = h("<h2>Comparative matrix</h2>{}", table(
            ["Entity", "Attribute", "Value", "Unit", "Cites"],
            [[next((e.label for e in m.entities if e.entity_id == c.entity_id), c.entity_id),
              next((a.label for a in m.attributes if a.attribute_id == c.attribute_id), c.attribute_id), c.value,
              next((a.unit for a in m.attributes if a.attribute_id == c.attribute_id), ""),
              join((_span_link(i) for i in c.provenance_span_ids), " ")] for c in m.cells]))
    glossary = Markup("")
    if csp.glossary:
        glossary = h("<h2>Glossary</h2>{}", table(["Term", "Meaning"], [[g.concept_key, g.definition] for g in csp.glossary]))
    clar = Markup("")
    if clarification is not None:
        clar = h('<h2>Clarification</h2><p>Answered "{}" (better than run <strong>{}</strong>) at {}.</p>', clarification.answer_text, clarification.reference_run, clarification.captured_at)

    if event is None:
        event_html = h('<div class="banner bad">This run has no event in the log.</div>')
    else:
        verdict = (h('<span class="ok">matches the run as stored</span>') if event_matches
                   else h('<span class="bad">DOES NOT match: the run changed after it was logged</span>'))
        event_html = h("<p>Logged as event <strong>{}</strong> at {}; its hash <code>{}</code>. The event's record of this run {}.</p>",
                       event["seq"], event["at"], str(event["hash"])[:16] + "…", verdict)
    integrity = h(
        '<h2>Integrity</h2>{}<form method="post" action="{}"><input type="hidden" name="csrf" value="{}">'
        '<button class="primary">Validate again with the engine</button></form>',
        event_html, f"/admin/runs/{path_part(run.scope)}/{run.run_number}/validate", csrf,
    )
    raw = h('<h2>Raw CSP (JSON)</h2><pre>{}</pre>', json.dumps(json.loads(_csp_json(csp)), indent=2, ensure_ascii=False))
    return layout(f"{run.scope} run {run.run_number}", join([head, alert, said, model_html, spoken, spans_html, allen, belnap, claims, matrix, glossary, clar, integrity, raw]), "/admin/runs", csrf)


def _csp_json(csp: CSP) -> str:
    from capme.csp.validator import csp_to_json

    return csp_to_json(csp).decode("utf-8")


def rejections_page(rows: list[StoredRejection], csrf: str) -> Markup:
    body = h(
        '<h1>Refused narrations</h1><p class="sub">What the phone sent that the notebook could not use, newest first. This is what to look at when "it says it did not catch that".</p>{}',
        table(["When", "Profile", "Request", "Error", "What was heard", "Why"],
              [[r.captured_at[:19].replace("T", " "), r.profile_id, h("<code>{}</code>", r.request_id), r.error_code,
                h('<div class="quote">{}</div>', r.narration_text), r.message] for r in rows])
        if rows else h('<p class="muted">Nothing has been refused.</p>'),
    )
    return layout("Refused narrations", body, "/admin/rejections", csrf)


# ---- Task 10: compare, cause, event log, profiles ---------------------------------------------


def _profile_select(profiles: list[str], current: str, name: str = "profile") -> Markup:
    return h(
        '<label>Project<select name="{}">{}</select></label>', name,
        join(h('<option value="{}"{}>{}</option>', p, Markup(" selected") if p == current else Markup(""), p) for p in profiles),
    )


def _run_select(runs: list[StoredRun], name: str, current: int | None, label: str) -> Markup:
    return h(
        '<label>{}<select name="{}">{}</select></label>', label, name,
        join(h('<option value="{}"{}>Run {}</option>', r.run_number, Markup(" selected") if r.run_number == current else Markup(""), r.run_number)
             for r in runs),
    )


def compare_page(
    profiles: list[str], profile: str, runs: list[StoredRun], a: int | None, b: int | None,
    result: dict[str, Any] | None, error: str | None, csrf: str,
) -> Markup:
    form = h(
        '<form class="filters" method="get" action="/admin/compare">{}{}{}<button class="primary">Compare</button></form>',
        _profile_select(profiles, profile), _run_select(runs, "a", a, "First run"), _run_select(runs, "b", b, "Second run"),
    )
    body = h("<h1>Compare two runs</h1><p class=\"sub\">Side by side, from the engine's comparative matrix. Each value cites the span it came from.</p>{}", form)
    if error:
        body = join([body, h('<div class="banner warn">{}</div>', error)])
    elif result is not None:
        rows = [[r["attribute"], r["a"], r["b"], r["delta"] if r["delta"] is not None else "", badge("differs", "warn") if r["differs"] else badge("same", "ok")]
                for r in result["rows"]]
        matrix = result.get("matrix")
        cells = ""
        if matrix:
            cells = table(["Run", "Attribute", "Value", "Unit", "Cites"], [
                [next((e["label"] for e in matrix["entities"] if e["entity_id"] == c["entity_id"]), c["entity_id"]),
                 next((x["label"] for x in matrix["attributes"] if x["attribute_id"] == c["attribute_id"]), c["attribute_id"]),
                 c["value"], next((x["unit"] or "" for x in matrix["attributes"] if x["attribute_id"] == c["attribute_id"]), ""),
                 join((h('<a href="{}"><code>{}</code></a>', f"/admin/runs/{path_part(profile)}/{c['provenance_span_ids'][0].split(':')[1] if c['provenance_span_ids'] else a}#span-{i}", i)
                       for i in c["provenance_span_ids"]), " ")] for c in matrix["cells"]])
        view = result["view"]
        body = join([body, h(
            '<h2>Run {} against run {}</h2>{}<h2>Matrix cells and their evidence</h2>{}'
            '<p class="muted">Rendered from the engine view <code>{}</code>, data hash <code>{}</code>.</p>',
            result["a"], result["b"], table(["What", f"Run {result['a']}", f"Run {result['b']}", "Change", ""], rows),
            cells or h('<p class="muted">Nothing to show.</p>'), view["spec"]["template_id"], view["data_sha256"][:16] + "…")])
    return layout("Compare", body, "/admin/compare", csrf)


def causal_page(profiles: list[str], profile: str, metric: str, result: dict[str, Any], csrf: str) -> Markup:
    form = h('<form class="filters" method="get" action="/admin/causal">{}<label>Measurement (blank = the profile\'s default)'
             '<input type="text" name="metric" value="{}" maxlength="40"></label><button class="primary">Ask</button></form>',
             _profile_select(profiles, profile), metric)
    answer = h('<div class="card"><strong>{}</strong></div>', result["answer"])
    if not result["found"]:
        return layout("Cause", join([h("<h1>Which change caused it?</h1>{}", form), answer]), "/admin/causal", csrf)
    verdict = badge("one cause isolated", "ok") if result["isolated"] else badge("not isolated", "warn")
    traces = table(["Runs", "Metric", "Moved", "Cites"], [
        [f"{t['run_numbers'][0]} → {t['run_numbers'][1]}", f"{t['previous_value']:g} → {t['current_value']:g}", f"{t['delta']:+.2f}",
         join((h('<a href="{}"><code>{}</code></a>', f"/admin/runs/{path_part(profile)}/{i.split(':')[1]}#span-{i}", i) for i in t["span_ids"]), " ")]
        for t in result["traces"]])
    audit = result["audit"]
    body = h(
        "<h1>Which change caused it?</h1>{}{}<p>{} Runs with the largest gain: <strong>{}</strong>. Set aside because the engine found them contradictory: <strong>{}</strong>.</p>"
        "<h2>Every improvement, with the spans it rests on</h2>{}"
        '<h2>The audit claim</h2><p>{} derivation, confidence <strong>{}</strong>.</p>'
        '<p class="muted">This confidence is the notebook\'s own number: 0.9 divided by the number of candidate changes. It is not the engine\'s computed confidence (see docs/engine-usage.md).</p>',
        form, answer, verdict, ", ".join(map(str, result["best_runs"])) or "none", ", ".join(map(str, result["set_aside"])) or "none",
        traces, audit["derivation"], audit["confidence"],
    )
    return layout("Cause", body, "/admin/causal", csrf)


def events_page(events: list[dict[str, Any]], report: Any, offset: int, limit: int, csrf: str) -> Markup:
    if report.ok:
        status = h('<div class="banner ok"><strong>Intact.</strong> {} events, {} stored runs checked against them. Head <code>{}</code>.</div>',
                   report.events, report.runs_checked, report.head_hash)
    else:
        status = h('<div class="banner bad"><strong>Problems found:</strong><ul>{}</ul></div>', join(h("<li>{}</li>", p.message) for p in report.problems))
    rows = []
    for e in events:
        try:
            summary = json.dumps(json.loads(str(e["payload"])), ensure_ascii=False)
        except ValueError:
            summary = str(e["payload"])
        rows.append([e["seq"], str(e["at"])[:19].replace("T", " "), badge(e["kind"], "info"), e["profile_id"], h("<code>{}</code>", e["subject"]),
                     h('<span class="mono">{}</span>', summary[:200]), h("<code>{}…</code>", str(e["hash"])[:14])])
    pager = []
    if offset > 0:
        pager.append(h('<a href="{}">← newer</a>', url("/admin/events", offset=max(offset - limit, 0))))
    if len(events) == limit:
        pager.append(h('<a href="{}">older →</a>', url("/admin/events", offset=offset + limit)))
    body = h(
        '<h1>Event log</h1><p class="sub">Every run stored, narration refused, clarification and profile save, each holding the hash of the one before it. Newest first.</p>{}{}<p>{}</p>'
        '<p class="muted">The log cannot show that the newest events were cut off the end. Note the head hash somewhere else to catch that.</p>',
        status, table(["#", "When", "Kind", "Profile", "Subject", "What was recorded", "Hash"], rows) if rows else h('<p class="muted">No events yet.</p>'),
        join(pager, " · "),
    )
    return layout("Event log", body, "/admin/events", csrf)


def profiles_page(infos: list[Any], problems: dict[str, str], csrf: str) -> Markup:
    rows = [[h('<a href="{}">{}</a>', "/admin/profiles/" + path_part(i.id), i.id), i.name, i.version, badge("built-in", "info") if i.built_in else badge("yours", "ok"),
             i.description, h("<code>{}</code>", i.content_hash[:12])] for i in infos]
    broken = (h('<div class="banner warn"><strong>Files that did not load:</strong><ul>{}</ul></div>',
                join(h("<li><code>{}</code><pre>{}</pre></li>", n, m) for n, m in problems.items())) if problems else Markup(""))
    new = h('<h2>Start a new domain</h2><form class="filters" method="get" action="/admin/profiles/new">'
            '<label>Id (lowercase letters, digits, underscores)<input type="text" name="id" pattern="[a-z][a-z0-9_]{{0,39}}" maxlength="40" required></label>'
            '<button class="primary">Start from the template</button></form>')
    body = h('<h1>Profiles</h1><p class="sub">A profile is the vocabulary and rules of one kind of project. Built-in profiles are read-only.</p>{}{}{}',
             table(["Id", "Name", "Version", "Kind", "Description", "Hash"], rows), broken, new)
    return layout("Profiles", body, "/admin/profiles", csrf)


def dry_run_panel(result: dict[str, Any]) -> Markup:
    matches = table(["Kind", "Rule", "Matched words"], [[m["kind"], m["rule"], h('<code>{}</code>', m["matched"])] for m in result["matches"]]) \
        if result["matches"] else h('<p class="muted">No rule matched.</p>')
    head = h("<h3>Result</h3><p class=\"muted\">After speech clean-up the sentence reads: <code>{}</code></p>{}<h3>Rules that matched</h3>{}",
             result["cleaned"], join(h('<div class="banner warn">{}</div>', n) for n in result.get("notes", [])), matches)
    if not result["accepted"]:
        return join([head, h('<div class="banner bad"><strong>Not understood</strong> ({}): {}</div>', result["error"]["code"], result["error"]["message"])])
    spans = table(["Span", "Kind", "Entity", "Predicate", "Value", "Cites"], [
        [h("<code>{}</code>", s["id"]), s["kind"], s["entity"], s["predicate"], s["value"], h('<div class="quote">{}</div>', s["text"])] for s in result["spans"]])
    claims = table(["Derivation", "Statement", "Cites"], [[c["derivation"], c["statement"], ", ".join(c["cites"])] for c in result["claims"]]) \
        if result["claims"] else h('<p class="muted">No claims: nothing was flagged.</p>')
    allen = table(["Span A", "Span B", "Relation", "Verdict"], [[a["a"], a["b"], a["relation"], a["class"]] for a in result["allen"]]) \
        if result["allen"] else h('<p class="muted">No two spans are about the same thing.</p>')
    return join([head, h(
        '<div class="card"><p>Earcon {} · {} · dominant <strong>{}</strong></p><p>Spoken: <strong>{}</strong></p>{}</div>'
        "<h3>Spans and the words they cite</h3>{}<h3>Claims</h3>{}<h3>Allen pairs</h3>{}<h3>Belnap values</h3><p><code>{}</code></p>",
        badge(result["earcon"], "bad" if result["has_conflict"] else "ok"), badge("conflict" if result["has_conflict"] else "no conflict", "bad" if result["has_conflict"] else "ok"),
        result["dominant"], result["headline"],
        h("<p>Question asked: <strong>{}</strong></p>", result["clarifying_question"]) if result.get("clarifying_question") else Markup(""),
        spans, claims, allen, json.dumps(result["belnap"]))])


def profile_editor(
    profile_id: str, built_in: bool, text: str, version: int | None, sentence: str, earlier: str,
    banner: tuple[str, str] | None, result: dict[str, Any] | None, is_new: bool, csrf: str,
) -> Markup:
    alert = h('<div class="banner {}">{}</div>', banner[0], banner[1]) if banner else Markup("")
    kind = "built-in (read-only)" if built_in else ("new, not saved yet" if is_new else f"yours, version {version}")
    head = h('<h1>Profile: {}</h1><p class="sub"><a href="/admin/profiles">All profiles</a> · {}</p>{}', profile_id, kind, alert)
    base = f"/admin/profiles/{path_part(profile_id)}"
    if built_in:
        return layout(profile_id, join([head, h("<h2>Definition</h2><pre>{}</pre>", text)]), "/admin/profiles", csrf)
    editor = h(
        '<form method="post" action="{}"><input type="hidden" name="csrf" value="{}">'
        '<h2>Definition (JSON)</h2><p><textarea name="profile" rows="26" cols="110" spellcheck="false" style="width:100%;font-family:monospace;font-size:12.5px">{}</textarea></p>'
        '<h2>Try it on a sentence</h2><p class="muted">Nothing is saved when you test. Earlier sentences, one per line, are treated as the runs before it.</p>'
        '<p><input type="text" name="sentence" value="{}" size="90" maxlength="1000" placeholder="what you would say"></p>'
        '<p><textarea name="earlier" rows="3" cols="90" placeholder="earlier sentences, one per line">{}</textarea></p>'
        '<p><button class="primary" formaction="{}/test">Test without saving</button> <button formaction="{}/save">Save</button></p></form>',
        base, csrf, text, sentence, earlier, base, base,
    )
    return layout(profile_id, join([head, editor, dry_run_panel(result) if result else Markup("")]), "/admin/profiles", csrf)


# ---- profile drafts (the model drafts vocabulary; the owner approves) --------------------------------------------


def _draft_badge(status: str) -> Markup:
    return badge(status, {"pending": "warn", "approved": "ok", "rejected": "bad"}.get(status, ""))


def drafts_page(drafts: list[StoredDraft], model_on: bool, csrf: str) -> Markup:
    rows = [[h('<a href="/admin/drafts/{}">{}</a>', d.seq, d.seq), d.at[:19].replace("T", " "), d.base_id, h("<code>{}</code>", d.new_id),
             ", ".join(str(v["id"]) for v in d.diff.get("variables", [])), _draft_badge(d.status), h("<code>{}…</code>", d.diff_sha256[:12])] for d in drafts]
    note = Markup("") if model_on else h('<div class="banner warn">The model is off, so new drafts cannot be made. Set <code>NOTEBOOK_LLM=on</code> and restart the server.</div>')
    body = h(
        '<h1>Profile drafts</h1><p class="sub">The model can suggest new variables for a profile. Nothing is saved until you approve it here. '
        'A draft always becomes a new profile of your own. A built-in profile is never changed. <a href="/admin/drafts/new">Make a draft</a></p>{}{}',
        note, table(["#", "When", "Based on", "New profile", "New variables", "Status", "Diff hash"], rows) if rows else h('<p class="muted">No drafts yet.</p>'),
    )
    return layout("Drafts", body, "/admin/drafts", csrf)


def draft_new_page(profile_ids: list[str], model_on: bool, form: dict[str, str], banner: tuple[str, str] | None, csrf: str) -> Markup:
    options = join(h('<option value="{}"{}>{}</option>', i, Markup(" selected") if i == form.get("base") else Markup(""), i) for i in profile_ids)
    alert = h('<div class="banner {}">{}</div>', banner[0], banner[1]) if banner else Markup("")
    off = Markup("") if model_on else h('<div class="banner warn">The model is off. Set <code>NOTEBOOK_LLM=on</code> and restart the server.</div>')
    body = h(
        '<h1>Make a draft</h1><p class="sub"><a href="/admin/drafts">All drafts</a></p>{}{}'
        '<form method="post" action="/admin/drafts/new"><input type="hidden" name="csrf" value="{}">'
        '<p><label>Start from the profile <select name="base">{}</select></label></p>'
        '<p><label>Name of the new profile (lower case letters, digits, underscores) <input type="text" name="new_id" value="{}" maxlength="40"></label></p>'
        '<p><label>What do you want to record? <br><textarea name="description" rows="5" cols="70" maxlength="1000">{}</textarea></label></p>'
        '<button class="primary">Ask the model for a draft</button></form>'
        '<p class="muted">Only your description and the names of the existing variables are sent to the model.</p>',
        off, alert, csrf, options, form.get("new_id", ""), form.get("description", ""),
    )
    return layout("Make a draft", body, "/admin/drafts", csrf)


def draft_detail(draft: StoredDraft, base_ok: bool, banner: tuple[str, str] | None, csrf: str) -> Markup:
    alert = h('<div class="banner {}">{}</div>', banner[0], banner[1]) if banner else Markup("")
    variables = [[h("<code>{}</code>", v["id"]), v["label"], v["kind"], ", ".join(v.get("allowed", [])), ", ".join(v.get("aliases", [])),
                  ", ".join(v.get("unit_words", [])) + (f" ({v['unit']})" if v.get("unit") else "")] for v in draft.diff.get("variables", [])]
    rules = [[r["id"], r.get("variable", ""), h("<code>{}</code>", r["pattern"])] for r in [*draft.diff.get("change_rules", []), *draft.diff.get("measurement_rules", [])]]
    model = draft.model
    facts = h('<p class="muted">Drafted by <code>{}</code> (prompt <code>{}</code>), {} / {} tokens in/out, {}.</p>', model.get("model"), model.get("prompt_version"),
              model.get("input_tokens", "-"), model.get("output_tokens", "-"), "from the saved cache" if model.get("cached") else "a live call")
    if draft.status == "pending":
        actions = (
            h('<form method="post" action="/admin/drafts/{0}/approve" style="display:inline"><input type="hidden" name="csrf" value="{1}"><button class="primary">Approve and save as {2}</button></form> '
              '<form method="post" action="/admin/drafts/{0}/reject" style="display:inline"><input type="hidden" name="csrf" value="{1}"><button>Reject</button></form>', draft.seq, csrf, draft.new_id)
            if base_ok else h('<div class="banner bad">The profile this was based on has changed since the draft was made, so it cannot be approved. Make a new draft.</div>'))
    else:
        actions = h('<p>{} at {} (event {}).</p>', _draft_badge(draft.status), draft.decided_at, draft.decision_seq)
    body = h(
        '<h1>Draft {}: {}</h1><p class="sub"><a href="/admin/drafts">All drafts</a> · based on <code>{}</code> · becomes the new profile <code>{}</code> · {}</p>{}'
        '<h2>What you asked for</h2><div class="quote">{}</div>{}'
        '<h2>New variables</h2>{}<h2>Rules made from fixed templates (the model wrote none)</h2>{}'
        '<h2>Integrity</h2><p>SHA-256 of this diff: <code>{}</code><br>SHA-256 of the resulting profile: <code>{}</code><br>Logged as event <strong>{}</strong>, hash <code>{}…</code>.</p>'
        '<h2>Decision</h2>{}',
        draft.seq, draft.new_id, draft.base_id, draft.new_id, _draft_badge(draft.status), alert,
        draft.description, facts,
        table(["Id", "Label", "Kind", "Allowed words", "Said as", "Unit words"], variables),
        table(["Rule", "Variable", "Pattern"], rules) if rules else h('<p class="muted">None.</p>'),
        draft.diff_sha256, draft.profile_sha256, draft.seq, draft.event_hash[:16], actions,
    )
    return layout(f"Draft {draft.seq}", body, "/admin/drafts", csrf)
