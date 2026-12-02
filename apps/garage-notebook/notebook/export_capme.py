"""The data behind Demo 3: the mallet recording in the shape the CAPME desktop audit page reads.

The CAPME audit page (vendored in ``showcase/garage/capme/src/audit`` at the repository root) reads a session from a REST API: an index of
turns and ledger entries, one record per turn, stored CSPs with their spans, the bytes a span rests on,
and check runs. This module writes the same responses for the recorded mallet session as one JSON file,
which the demo's page serves to the vendored code in place of a backend.

What maps to what (nothing here is invented; each item comes from the recording):

- a turn and a ledger entry per run: the run's narration, its stored CSP and the event that logged it
- a stored CSP: the CSP's audit claims and provenance spans; a span's bytes are the narration's own bytes
- a check run per run: the engine validator's verdict, computed again when the fixture is made
- an action without approval: each item the model proposed and the verifier accepted
- the Agent_Action: the profile draft the owner approved, with the request, the decision and the diff hashes
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from .csp_validator import validate_csp_wrapper
from .export_site import ExportError, Recording, load_recording
from .llm import draft as drafting
from .profiles import ProfileError, registry
from .storage import StoredDraft, StoredRun

FIXTURE_FORMAT = "capme-audit-fixture-1"
SESSION_ID = "joinery-mallet"
FIXTURE_PATH = Path(__file__).resolve().parents[3] / "showcase" / "garage" / "capme" / "public" / "data" / "fixture.json"


def _epoch(moment: str) -> float:
    return datetime.fromisoformat(moment).timestamp()


def _span(span: Any) -> dict[str, Any]:
    return {"span_id": span.span_id, "source_id": span.source_title, "source_title": span.source_title,
            "start": span.byte_start, "end": span.byte_end, "text": span.text}


def _csp_record(run: StoredRun) -> dict[str, Any]:
    csp = run.csp
    return {
        "message_id": str(csp.message_id),
        "claims": [{"statement": c.statement, "cited_span_ids": list(c.cited_span_ids)} for c in csp.audit_claims],
        "audit_claims": [{"derivation": c.derivation.name} for c in csp.audit_claims],
        "spans": [_span(s) for s in csp.provenance_ledger],
    }


def _check(run: StoredRun, by_run: dict[int, StoredRun], event: dict[str, Any]) -> dict[str, Any]:
    earlier = {n: r.narration_text for n, r in by_run.items() if n < run.run_number}
    started = _epoch(str(event["at"]))
    try:
        validate_csp_wrapper(run.csp, run.narration_text, run.run_number, earlier)
        result, code, output = "passed", 0, f"The engine's validator accepted run {run.run_number}: every span's words were fetched from the narration it cites."
    except ValueError as exc:
        result, code, output = "failed", 1, f"The engine's validator rejected run {run.run_number}: {exc}"
    spans = len(run.csp.provenance_ledger)
    output += f"\nSpans: {spans}. Claims: {len(run.csp.audit_claims)}. Earcon: {run.csp.epistemic_summary.earcon_cue.name if run.csp.epistemic_summary.earcon_cue else 'none'}."
    return {"check_run_id": f"validate-run-{run.run_number}", "name": "engine validator",
            "argv": ["capme.csp.validator.validate_and_splice", f"run:{run.run_number}"], "result": result, "exit_code": code,
            "started_at": started, "ended_at": started, "output": output}


def _turn(run: StoredRun, event: dict[str, Any], llm: dict[str, Any] | None) -> dict[str, Any]:
    ungated = []
    for item in (llm or {}).get("accepted", []):
        ungated.append({
            "ungated_id": f"model:{run.run_number}:{item['span_id']}", "source": "model proposal, checked by code and stored without asking",
            "detail": f"{item['variable']} = {item['new']} from \"{item['quote']}\" (span {item['span_id']})",
            "ledger_entry_id": f"run:{run.run_number}",
        })
    return {
        "turn_index": run.run_number, "record_sha256": str(event["hash"]), "csp_message_id": str(run.csp.message_id),
        "lines": [run.narration_text], "work_diff": {"available": False, "entries": []},
        "actions": [], "permission_requests": [], "ungated": ungated,
    }


def _draft_turn(data: Recording, draft: StoredDraft, index: int, session_id: str) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """The turn, the ledger entry and the check run for the approved profile draft."""
    decision = next((e for e in data.events if e["seq"] == draft.decision_seq), None)
    if draft.status != "approved" or decision is None:
        raise ExportError(f"The draft {draft.seq} in the recording was not approved, so it is not shown as an action.")
    payload = json.loads(str(decision["payload"]))
    saved = f"profiles/{draft.new_id}.json"
    entries = [
        {"path": f"{saved} (the diff)", "change": "added", "entry_sha256": draft.diff_sha256},
        {"path": saved, "change": "created", "entry_sha256": str(payload["content_hash"])},
    ]
    variables = ", ".join(f"{v['id']} ({v['kind']})" for v in draft.diff["variables"])
    summary = f"Add {variables} to {draft.base_id} as the new profile {draft.new_id}"
    request_key = f"{session_id}:draft-{draft.seq}"
    turn = {
        "turn_index": index, "record_sha256": str(decision["hash"]), "csp_message_id": None, "lines": [draft.description],
        "work_diff": {"available": True, "entries": entries},
        "actions": [{
            "action_kind": "profile_draft", "summary": summary, "outcome": "approved",
            "permission": {"surface": "audit_ui", "option_kind": "approve_once", "request_id": f"draft-{draft.seq}"},
            "diff_entries": entries,
        }],
        "permission_requests": [{"request_key": request_key, "state": "approved", "option_sent": "approve",
                                 "received_at": _epoch(draft.at), "answered_at": _epoch(str(decision["at"]))}],
        "ungated": [],
    }
    ledger = {"entry_id": f"draft:{draft.seq}", "bluf_headline": f"Approved: {summary}.", "status": "APPROVED"}
    try:
        rebuilt = drafting.apply_diff(registry.get(draft.base_id), draft.new_id, draft.diff)
        ok = rebuilt.content_hash() == draft.profile_sha256 and drafting.diff_hash(draft.diff) == draft.diff_sha256
        output = ("The draft's diff matches its logged hash, and the profile built from it is valid and matches the logged profile hash."
                  if ok else "The draft no longer matches its logged hashes.")
    except (ProfileError, KeyError) as exc:
        ok, output = False, f"The profile built from the draft is not valid: {exc}"
    started = _epoch(draft.at)
    check = {"check_run_id": "draft-profile-valid", "name": "profile from the draft", "argv": ["notebook.llm.draft.apply_diff", draft.new_id],
             "result": "passed" if ok else "failed", "exit_code": 0 if ok else 1, "started_at": started, "ended_at": started, "output": output}
    return turn, ledger, check


MALLET_LABEL = "Recorded replay of the mallet demo. Illustrative placeholder numbers. No live model calls."
HAMMER_LABEL = "Recorded replay of the hammer session: the owner's own words, then illustrative sanding numbers. No live model calls."
HAMMER_ID = "hammer-nepal"
HAMMER_FIXTURE_PATH = FIXTURE_PATH.with_name("hammer.json")


def build_fixture(data: Recording, session_id: str = SESSION_ID, demo_id: str = SESSION_ID, label: str = MALLET_LABEL) -> dict[str, Any]:
    """The whole session as the audit page's REST responses."""
    by_run = {r.run_number: r for r in data.runs}
    turns: dict[str, Any] = {}
    ledger: list[dict[str, Any]] = []
    checks: dict[str, Any] = {}
    csps: dict[str, Any] = {}
    sources: dict[str, str] = {}
    index_turns: list[dict[str, Any]] = []
    for run in data.runs:
        event = data.run_events[run.run_number]
        if event is None:
            raise ExportError(f"Run {run.run_number} has no event in the recording.")
        llm = json.loads(str(event["payload"])).get("llm")
        turn = _turn(run, event, llm)
        turns[str(run.run_number)] = turn
        index_turns.append({"turn_index": run.run_number, "csp_message_id": turn["csp_message_id"], "presenter_status": None, "record_sha256": turn["record_sha256"]})
        conflict = run.csp.epistemic_summary.has_unresolved_conflict
        ledger.append({"entry_id": f"run:{run.run_number}", "bluf_headline": run.csp.spoken_projection.bluf_headline,
                       "status": "CONFLICT" if conflict else "VERIFIED", "message_id": turn["csp_message_id"]})
        checks[f"validate-run-{run.run_number}"] = _check(run, by_run, event)
        csp = _csp_record(run)
        csps[csp["message_id"]] = csp
        sources[f"voice:narration:{run.run_number}"] = run.narration_text
    approved = [d for d in data.drafts if d.status == "approved"]
    jump: list[dict[str, Any]] = []
    conflict_run = next((r.run_number for r in data.runs if "was" in r.csp.spoken_projection.bluf_headline and r.csp.epistemic_summary.has_unresolved_conflict and "says it was" in r.csp.spoken_projection.bluf_headline), None)
    modelled = next((int(k) for k, t in turns.items() if t["ungated"]), None)
    if conflict_run is not None:
        jump.append({"label": f"Turn {conflict_run}: a real conflict the engine found", "target": {"kind": "turn", "turn": conflict_run}})
        jump.append({"label": f"Check run for run {conflict_run}: the engine validator", "target": {"kind": "check", "checkRunId": f"validate-run-{conflict_run}"}})
    if modelled is not None:
        jump.append({"label": f"Turn {modelled}: an item the model proposed and the verifier kept", "target": {"kind": "turn", "turn": modelled}})
    if approved:
        draft = approved[0]
        turn, entry, check = _draft_turn(data, draft, len(data.runs) + 1, session_id)
        turns[str(turn["turn_index"])] = turn
        index_turns.append({"turn_index": turn["turn_index"], "csp_message_id": None, "presenter_status": None, "record_sha256": turn["record_sha256"]})
        ledger.append(entry)
        checks[check["check_run_id"]] = check
        jump.append({"label": f"Turn {turn['turn_index']}: the profile change you approved", "target": {"kind": "turn", "turn": turn["turn_index"]}})
        jump.append({"label": "The diff hash of that approval", "target": {"kind": "diff", "turn": turn["turn_index"], "path": turn["work_diff"]["entries"][0]["path"]}})
        jump.append({"label": "Check run: the profile built from the draft", "target": {"kind": "check", "checkRunId": check["check_run_id"]}})
    return {
        "format": FIXTURE_FORMAT, "session_id": session_id, "demo_id": demo_id,
        "label": label,
        "event_log_head": data.report.head_hash, "events": data.report.events,
        "audit": {"turns": index_turns, "ledger": ledger},
        "turns": turns, "checks": checks, "csps": csps, "sources": sources, "jump": jump,
    }


def fixture_text(fixture: dict[str, Any]) -> str:
    return json.dumps(fixture, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def write_fixture(recorded: Path, path: Path = FIXTURE_PATH) -> Path:
    """Make the fixture from the mallet recording and write it. Raises ExportError."""
    import asyncio

    data = asyncio.run(load_recording("joinery-mallet", recorded))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(fixture_text(build_fixture(data)), encoding="utf-8")
    if (recorded / f"{HAMMER_ID}.sqlite3").is_file():
        hammer = asyncio.run(load_recording(HAMMER_ID, recorded))
        HAMMER_FIXTURE_PATH.write_text(fixture_text(build_fixture(hammer, HAMMER_ID, HAMMER_ID, HAMMER_LABEL)), encoding="utf-8")
    return path

