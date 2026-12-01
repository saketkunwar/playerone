"""Service logic shared by the HTTP API and the command-line app. No web code lives here."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from collections.abc import Collection
from typing import TYPE_CHECKING, Any

from capme.csp.models import CSP, ProvenanceSpan
from capme.csp.validator import csp_to_json

from . import csp_builder, parse, tracer, views
from .advisor import Advisor, AdvisorError, apply_advice
from .checker import AMBIGUOUS_COMPARISON_PREFIX
from .profiles import DEFAULT_PROFILE_ID, Profile, registry
from .state import RunState, entity_of, span_kind, state_from_spans
from .storage import StoredClarification, StoredRun

if TYPE_CHECKING:
    from .llm.fallback import Proposer

# One fixed user for now. Multi-user support later replaces this at the API edge.
DEFAULT_USER_ID = "default"
MAX_NARRATION_CHARS = 1000
CLARIFYING_QUESTION = "better than which run?"
DEMO_NARRATIONS_PATH = Path(__file__).with_name("demo_narrations.txt")
DEMO_DIR = Path(__file__).with_name("demos")

_NARRATION_LINE = re.compile(r"^\s*run\s*\d+\b", re.IGNORECASE)
_NUMBER = re.compile(r"\d+")


class NarrationError(Exception):
    """A narration that cannot be stored. ``spoken`` is safe to read aloud to the user."""

    def __init__(self, code: str, message: str, spoken: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.spoken = spoken


@dataclass(frozen=True)
class BuiltEntry:
    run_number: int
    text: str  # The text the CSP was built from (run number prefixed when the user gave none)
    csp: CSP
    llm: dict[str, Any] | None = None  # what the model did for this run (see LLMOutcome.record), None when it was not asked


def is_narration_line(line: str) -> bool:
    """True for a line that starts like a narration, for example "Run 3: ..."."""
    return bool(_NARRATION_LINE.match(line))


def narration_lines(content: str) -> list[str]:
    """Narration lines from a file: blank lines, comments and non-narration lines are dropped."""
    lines = [ln.strip() for ln in content.splitlines()]
    return [ln for ln in lines if ln and not ln.startswith("#") and is_narration_line(ln)]


class NoDemo(LookupError):
    """The profile has no seeded demo narrations."""


def demo_path(profile_id: str) -> Path:
    """The seeded demo for a profile. Electronics keeps its original file."""
    if profile_id == DEFAULT_PROFILE_ID:
        return DEMO_NARRATIONS_PATH
    return DEMO_DIR / f"{profile_id}.txt"


def load_demo_narrations(profile_id: str = DEFAULT_PROFILE_ID) -> list[str]:
    path = demo_path(profile_id)
    if not path.is_file():
        raise NoDemo(profile_id)
    return narration_lines(path.read_text(encoding="utf-8"))


def build_entry(
    text: str,
    next_run_number: int,
    profile: Profile | None = None,
    previous: RunState | None = None,
    advisor: Advisor | None = None,
    proposer: Proposer | None = None,
) -> BuiltEntry:
    """Turn one narration into a validated CSP, or raise NarrationError.

    With a ``proposer`` the model is asked about text the rules did not understand. Without one the
    result is exactly what the rules read.
    """
    cleaned = text.strip()
    if not cleaned:
        raise NarrationError("empty_narration", "The narration is empty.", "I did not hear anything.")
    if len(cleaned) > MAX_NARRATION_CHARS:
        raise NarrationError(
            "narration_too_long",
            f"The narration is longer than {MAX_NARRATION_CHARS} characters.",
            "That was too long. Please say it again in a shorter form.",
        )

    profile = profile or registry.get(DEFAULT_PROFILE_ID)
    run_number = parse.find_run_number(parse.normalize_speech(cleaned, profile))
    heard = cleaned
    if run_number is None:
        run_number = next_run_number
        cleaned = f"Run {run_number}: {cleaned}"

    try:
        csp, outcome = csp_builder.build_csp_with_llm(cleaned, profile, previous, proposer)
    except ValueError as exc:
        raise NarrationError("validation_failed", str(exc), "I could not record that run.") from exc
    if not own_spans(csp) and not csp.audit_claims:
        raise NarrationError(
            "nothing_heard",
            "Nothing but a run number or filler words was found in the narration.",
            "I did not catch anything to note. I heard: " + heard[:200],
        )
    if advisor is not None:
        try:
            csp = apply_advice(csp, advisor.advise(profile, cleaned, csp, previous or RunState()))
        except AdvisorError as exc:
            raise NarrationError("advisor_refused", str(exc), "I could not record that run.") from exc
    return BuiltEntry(run_number=run_number, text=cleaned, csp=csp, llm=outcome.record() if outcome is not None else None)


def own_spans(csp: CSP) -> list[ProvenanceSpan]:
    """The spans a run states itself: changes, measurements and notes, not carried copies or evidence."""
    return [s for s in csp.provenance_ledger if span_kind(s) in ("change", "meas", "note")]


def _is_change(span: ProvenanceSpan) -> bool:
    return span_kind(span) == "change"


def _is_measurement(span: ProvenanceSpan) -> bool:
    return span_kind(span) == "meas"


def _entity_name(span: ProvenanceSpan) -> str:
    return entity_of(span)


def needs_clarification(csp: CSP) -> bool:
    return any(c.statement.startswith(AMBIGUOUS_COMPARISON_PREFIX) for c in csp.audit_claims)


def entry_response(
    user_id: str,
    run_number: int,
    request_id: str,
    csp: CSP,
    *,
    duplicate: bool = False,
    profile_id: str = DEFAULT_PROFILE_ID,
    project_id: str | None = None,
) -> dict[str, Any]:
    """The JSON body returned for one narration."""
    return {
        "user_id": user_id,
        "profile": profile_id,
        "project": project_id or profile_id,
        "kind": "run",
        "run_number": run_number,
        "request_id": request_id,
        "duplicate": duplicate,
        "message_id": str(csp.message_id),
        "earcon": csp.epistemic_summary.earcon_cue.name if csp.epistemic_summary.earcon_cue else None,
        "has_conflict": csp.epistemic_summary.has_unresolved_conflict,
        "bluf_headline": csp.spoken_projection.bluf_headline,
        "voice_options": csp.spoken_projection.voice_options_prompt,
        "grammar_triggers": [
            {"phrase": t.phrase, "mapped_action_id": t.mapped_action_id}
            for t in csp.spoken_projection.grammar_triggers
        ],
        "clarifying_question": CLARIFYING_QUESTION if needs_clarification(csp) else None,
        "audits": [
            {
                "derivation": claim.derivation.name,
                "statement": claim.statement,
                "confidence": claim.confidence,
                "spans": claim.cited_span_ids,
            }
            for claim in csp.audit_claims
        ],
        "spans": [
            {
                "id": span.span_id,
                "kind": span_kind(span) or "context",
                "entity": span.entity_key,
                "predicate": span.claim_predicate,
                "value": span.value,
                "valid_from": span.valid_from.isoformat() if span.valid_from else None,
                "valid_to": span.valid_to.isoformat() if span.valid_to else None,
                "source": span.source_title,
                "bytes": [span.byte_start, span.byte_end],
            }
            for span in csp.provenance_ledger
        ],
    }


SESSION_GAP = timedelta(hours=3)


def sessions(runs: list[StoredRun]) -> dict[int, int]:
    """Session number (from 1) of each run, by run number.

    A session is a stretch of entries with no gap longer than three hours between one and the next.
    It is worked out from the capture times each time, never stored.
    """
    numbered: dict[int, int] = {}
    current, last = 0, None
    for run in sorted(runs, key=lambda r: (_when(r.captured_at), r.run_number)):
        moment = _when(run.captured_at)
        if last is None or moment - last > SESSION_GAP:
            current += 1
        numbered[run.run_number] = current
        last = moment
    return numbered


def _when(text: str) -> datetime:
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return datetime.min.replace(tzinfo=UTC)
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def run_summary(stored: StoredRun, session: int | None = None) -> dict[str, Any]:
    """Short description of a stored run for the timeline."""
    csp = stored.csp
    return {
        "user_id": stored.user_id,
        "profile": stored.profile_id,
        "project": stored.scope,
        "session": session,
        "run_number": stored.run_number,
        "captured_at": stored.captured_at,
        "earcon": csp.epistemic_summary.earcon_cue.name if csp.epistemic_summary.earcon_cue else None,
        "has_conflict": csp.epistemic_summary.has_unresolved_conflict,
        "bluf_headline": csp.spoken_projection.bluf_headline,
        "changes": [
            {"entity": _entity_name(s), "predicate": s.claim_predicate, "value": s.value}
            for s in csp.provenance_ledger
            if _is_change(s)
        ],
        "measurements": [
            {"predicate": s.claim_predicate, "value": s.value}
            for s in csp.provenance_ledger
            if _is_measurement(s)
        ],
    }


def run_detail(stored: StoredRun, clarification: StoredClarification | None) -> dict[str, Any]:
    detail = run_summary(stored)
    detail["narration_text"] = stored.narration_text
    detail["profile_hash"] = stored.profile_hash
    detail["csp"] = json.loads(csp_to_json(stored.csp))
    detail["clarification"] = (
        None
        if clarification is None
        else {
            "reference_run": clarification.reference_run,
            "answer_text": clarification.answer_text,
            "captured_at": clarification.captured_at,
        }
    )
    return detail


def _number(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _values_by_attribute(csp: CSP) -> dict[str, str | None]:
    return {_entity_name(s): s.value for s in csp.provenance_ledger if _is_change(s) or _is_measurement(s)}


def diff_runs(user_id: str, a: StoredRun, b: StoredRun, profile: Profile | None = None) -> dict[str, Any]:
    """Side-by-side values for two runs, one row per changed parameter or measurement."""
    values_a = _values_by_attribute(a.csp)
    values_b = _values_by_attribute(b.csp)
    rows: list[dict[str, Any]] = []
    for attribute in sorted(set(values_a) | set(values_b)):
        raw_a = values_a.get(attribute)
        raw_b = values_b.get(attribute)
        num_a, num_b = _number(raw_a), _number(raw_b)
        rows.append(
            {
                "attribute": attribute,
                "a": raw_a,
                "b": raw_b,
                "delta": None if num_a is None or num_b is None else num_b - num_a,
                "differs": raw_a != raw_b,
            }
        )
    profile = profile or registry.get(DEFAULT_PROFILE_ID)
    matrix = views.comparison_matrix(a, b, profile)
    return {
        "user_id": user_id,
        "profile": profile.id,
        "a": a.run_number,
        "b": b.run_number,
        "rows": rows,
        "matrix": None if matrix is None else matrix.model_dump(mode="json"),
        "view": views.diff_document(a, b, rows, profile).model_dump(mode="json", by_alias=True),
    }


def runs_response(user_id: str, runs: list[StoredRun], profile: Profile | None = None) -> dict[str, Any]:
    """The timeline: a summary of each run, and the engine view document to render it from."""
    profile = profile or registry.get(DEFAULT_PROFILE_ID)
    numbered = sessions(runs)
    return {
        "user_id": user_id,
        "profile": profile.id,
        "runs": [run_summary(r, numbered.get(r.run_number)) for r in runs],
        "view": views.timeline_document(runs, profile).model_dump(mode="json", by_alias=True),
    }


def reference_run_from_answer(answer: str) -> int | None:
    """The run number in a clarification such as "better than run 6", or None."""
    found = _NUMBER.search(answer)
    return int(found.group(0)) if found else None


def _most_measured(spans: list[ProvenanceSpan]) -> str | None:
    """The measurement named in the most runs. Used when a profile declares no default metric."""
    counts: dict[str, int] = {}
    for span in spans:
        if span_kind(span) == "meas" and span.claim_predicate:
            counts[span.claim_predicate] = counts.get(span.claim_predicate, 0) + 1
    return max(counts, key=lambda name: (counts[name], name)) if counts else None


def state_before(runs: list[StoredRun], run_number: int, profile: Profile) -> RunState:
    """The last known values from every stored run numbered below ``run_number``."""
    earlier = [r for r in runs if r.run_number < run_number]
    spans = [s for r in earlier for s in r.csp.provenance_ledger]
    return state_from_spans(spans, profile, {r.run_number: r.narration_text for r in earlier})


def causal_response(
    user_id: str, runs: list[StoredRun], metric: str | None = None, profile: Profile | None = None
) -> dict[str, Any]:
    spans = [s for r in runs for s in r.csp.provenance_ledger]
    contradicted = {r.run_number for r in runs if r.csp.epistemic_summary.has_unresolved_conflict}
    return causal_response_from_spans(user_id, spans, metric, profile, contradicted)


def causal_response_from_spans(
    user_id: str,
    spans: list[ProvenanceSpan],
    metric: str | None = None,
    profile: Profile | None = None,
    set_aside_runs: Collection[int] = (),
) -> dict[str, Any]:
    profile = profile or registry.get(DEFAULT_PROFILE_ID)
    metric = metric or profile.metric or _most_measured(spans)
    if metric is None:
        return {
            "user_id": user_id,
            "profile": profile.id,
            "metric": None,
            "found": False,
            "answer": "Nothing has been measured yet, so there is nothing to trace.",
            "traces": [],
            "audit": None,
        }
    variable = profile.variable(metric)
    better = variable.better if variable is not None else "higher"
    result = tracer.find_cause_of_improvement(
        spans, metric=metric, better=better, set_aside_runs=set_aside_runs
    )
    if result is None:
        return {
            "user_id": user_id,
            "profile": profile.id,
            "metric": metric,
            "found": False,
            "answer": f"No improvement in {metric} with a recorded change was found.",
            "traces": [],
            "audit": None,
        }
    return {
        "user_id": user_id,
        "profile": profile.id,
        "metric": metric,
        "found": True,
        "question": result.question,
        "answer": result.answer,
        "isolated": result.isolated,
        "set_aside": result.set_aside,
        "best_runs": [t.run_numbers[1] for t in result.best_traces],
        "traces": [
            {
                "run_numbers": t.run_numbers,
                "previous_value": t.previous_value,
                "current_value": t.current_value,
                "delta": t.delta,
                "span_ids": t.span_ids,
                "change_entities": t.change_entities,
            }
            for t in result.improvement_traces
        ],
        "audit": {
            "derivation": result.audit_claim.derivation.name,
            "statement": result.audit_claim.statement,
            "confidence": result.audit_claim.confidence,
            "spans": result.audit_claim.cited_span_ids,
        },
    }
