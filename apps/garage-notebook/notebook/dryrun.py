"""Try a profile on a sentence without saving anything.

Used by the ``profile test`` command, the test endpoint and the profile editor in the audit UI. It
answers "what would this profile do with what I just said?" so a new domain can be tuned before
any real run is stored.
"""

from __future__ import annotations

from typing import Any

from capme.epistemic.allen import interval_of, relation
from capme.epistemic.belnap import dominant, node_value
from capme.epistemic.conflicts import classified_pairs

from . import parse, service
from .profiles import Profile
from .state import RunState, span_kind, state_from_spans

MAX_EARLIER = 20


def rule_matches(profile: Profile, text: str) -> list[dict[str, Any]]:
    """Every rule that matches the (cleaned) sentence, with the words it matched.

    A match here may still be skipped when a rule that ran earlier already used the same words.
    """
    cleaned = parse.normalize_speech(text, profile)
    compiled = parse._compiled(profile)
    found: list[dict[str, Any]] = []
    for change in compiled.changes:
        for m in change.regex.finditer(cleaned):
            found.append({
                "kind": "change", "rule": change.rule.id, "matched": m.group(0),
                "groups": {k: v for k, v in m.groupdict().items() if v is not None},
            })
    for measurement in compiled.measurements:
        for m in measurement.regex.finditer(cleaned):
            found.append({
                "kind": "measurement", "rule": measurement.rule.id, "matched": m.group(0),
                "groups": {k: v for k, v in m.groupdict().items() if v is not None},
            })
    return found


def _build_state(profile: Profile, earlier: list[str]) -> tuple[RunState, list[str]]:
    """Run the earlier sentences in order and keep what they established. Returns the notes too."""
    notes: list[str] = []
    entries: list[service.BuiltEntry] = []
    for index, line in enumerate(earlier[:MAX_EARLIER], start=1):
        spans = [s for e in entries for s in e.csp.provenance_ledger]
        state = state_from_spans(spans, profile, {e.run_number: e.text for e in entries})
        try:
            entries.append(service.build_entry(line, len(entries) + 1, profile, state))
        except service.NarrationError as exc:
            notes.append(f"Earlier sentence {index} was not understood and was skipped: {exc.message}")
    spans = [s for e in entries for s in e.csp.provenance_ledger]
    return state_from_spans(spans, profile, {e.run_number: e.text for e in entries}), notes


def dry_run(profile: Profile, text: str, earlier: list[str] | None = None) -> dict[str, Any]:
    """What ``profile`` would make of ``text``, given optional earlier sentences as the runs before it."""
    state, notes = _build_state(profile, earlier or [])
    result: dict[str, Any] = {
        "profile": profile.id,
        "cleaned": parse.normalize_speech(text, profile),
        "matches": rule_matches(profile, text),
        "notes": notes,
    }
    try:
        entry = service.build_entry(text, state.last_run + 1 if state.last_run else 1, profile, state)
    except service.NarrationError as exc:
        result.update(accepted=False, error={"code": exc.code, "message": exc.message, "spoken": exc.spoken})
        return result

    csp = entry.csp
    cue = csp.epistemic_summary.earcon_cue
    result.update(
        accepted=True,
        run_number=entry.run_number,
        earcon=cue.name if cue else None,
        headline=csp.spoken_projection.bluf_headline,
        has_conflict=csp.epistemic_summary.has_unresolved_conflict,
        clarifying_question=service.CLARIFYING_QUESTION if service.needs_clarification(csp) else None,
        spans=[
            {"id": s.span_id, "kind": span_kind(s) or "context", "entity": s.entity_key,
             "predicate": s.claim_predicate, "value": s.value, "text": s.text}
            for s in csp.provenance_ledger
        ],
        claims=[
            {"derivation": c.derivation.name, "statement": c.statement, "cites": c.cited_span_ids}
            for c in csp.audit_claims
        ],
        allen=[
            {"a": a.span_id, "b": b.span_id, "relation": relation(interval_of(a), interval_of(b)).name,
             "class": pair_class.name}
            for a, b, pair_class in classified_pairs(csp.provenance_ledger)
        ],
        belnap={n.id: node_value(n).value for n in (csp.visual_topology.nodes if csp.visual_topology else [])},
        dominant=dominant(csp).name,
    )
    return result
