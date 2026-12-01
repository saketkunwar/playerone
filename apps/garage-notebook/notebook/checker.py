"""Deterministic checkers for experiment contradictions."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import NamedTuple

from capme.csp.models import AuditClaim, EpistemicDerivation, ProvenanceSpan

from .profiles import DEFAULT_PROFILE_ID, Profile, registry
from .state import RunState, context_id, entity_of, span_kind, span_run_number

AMBIGUOUS_COMPARISON_PREFIX = "Ambiguous comparison:"

# Comparisons with no reference run. "better than run 6" names a reference, so it is not flagged.
AMBIGUOUS_PATTERNS = [
    r"\bit['’]?s better now\b",
    r"\bit['’]?s improved\b",
    r"\bit got better\b",
    r"\bbetter\b(?!\s+(?:than|compared|vs\.?|versus)\b)",
    r"\bimprovement\b(?!\s+(?:over|from|vs\.?|versus|compared)\b)",
]


class ConflictType(StrEnum):
    """Types of conflicts detected by checkers."""
    MEASUREMENT_MISMATCH = "MEASUREMENT_MISMATCH"  # (a) measurement doesn't fit claimed change
    MULTIPLE_CHANGES = "MULTIPLE_CHANGES"          # (b) two changes in one run
    AMBIGUOUS_COMPARISON = "AMBIGUOUS_COMPARISON"  # (c) ambiguous comparison phrase


@dataclass(frozen=True)
class Conflict:
    """A detected conflict with metadata."""
    conflict_type: ConflictType
    span_ids: list[str]
    message: str
    confidence: float = 1.0  # Deterministic checkers have full confidence


@dataclass(frozen=True)
class CheckerResult:
    """Result of running checkers on a set of spans.

    ``evidence_spans`` are spans the checkers added so a claim can cite the exact words it is
    about (for example the ambiguous phrase). The caller adds them to the CSP's ledger.
    """
    has_conflicts: bool
    conflicts: list[Conflict]
    audit_claims: list[AuditClaim]
    evidence_spans: list[ProvenanceSpan] = field(default_factory=list)


class AmbiguousPhrase(NamedTuple):
    """An ambiguous phrase found in text."""
    phrase: str
    position: int


def _profile(profile: Profile | None) -> Profile:
    return profile or registry.get(DEFAULT_PROFILE_ID)


def _number(value: str | None) -> float | None:
    try:
        return float(value) if value is not None else None
    except ValueError:
        return None


def _direction(old: float, new: float) -> str | None:
    if new > old:
        return "increase"
    if new < old:
        return "decrease"
    return None


def check_measurement_fit(
    spans: list[ProvenanceSpan],
    text: str,
    timestamp: datetime,
    profile: Profile | None = None,
    previous: RunState | None = None,
    stated_old: dict[tuple[str, str], float | str] | None = None,
) -> list[Conflict]:
    """Checker (a): does the measurement fit the claimed change?

    The profile's fit rules say which way a measurement should move when a parameter moves
    ("lower resistance should raise the voltage"). A rule is checked only when this run moves the
    parameter and measures the variable, and the earlier values are known: the parameter's old
    value (stated in the narration, else the last known) and the last measurement. Without them
    nothing is flagged, because nothing can be said.
    """
    profile = _profile(profile)
    previous = previous or RunState()
    stated_old = stated_old or {}
    conflicts: list[Conflict] = []

    for run_spans in _group_by_run(spans).values():
        changes = [s for s in run_spans if span_kind(s) == "change"]
        measured = {s.claim_predicate: s for s in run_spans if span_kind(s) == "meas"}
        for rule in profile.fit_rules:
            when_var, expect_var = rule.when.variable, rule.expect.variable
            measurement = measured.get(expect_var)
            before_value = previous.measurements.get(expect_var)
            after_value = _number(measurement.value) if measurement is not None else None
            if measurement is None or before_value is None or after_value is None:
                continue
            if _direction(before_value, after_value) in (None, rule.expect.direction):
                continue
            for change in changes:
                if change.claim_predicate != when_var:
                    continue
                entity = entity_of(change)
                new = _number(change.value)
                old = stated_old.get((entity, when_var), previous.parameters.get((entity, when_var)))
                if new is None or not isinstance(old, (int, float)) or _direction(old, new) != rule.when.direction:
                    continue
                when_label = profile.variable(when_var)
                expect_label = profile.variable(expect_var)
                earlier = [
                    context_id(span)
                    for span in (previous.latest.get((entity, when_var)), previous.latest.get((expect_var, expect_var)))
                    if span is not None and span_run_number(span) in previous.texts
                ]
                conflicts.append(Conflict(
                    conflict_type=ConflictType.MEASUREMENT_MISMATCH,
                    span_ids=[change.span_id, measurement.span_id, *earlier],
                    message=rule.message.format(
                        entity=entity.replace("_", " "),
                        when_old=old,
                        when_new=new,
                        expect_old=before_value,
                        expect_new=after_value,
                        when_label=when_label.label if when_label else when_var,
                        expect_label=expect_label.label if expect_label else expect_var,
                    ),
                    confidence=1.0,
                ))
    return conflicts


def check_multiple_changes(
    spans: list[ProvenanceSpan],
    timestamp: datetime,
) -> list[Conflict]:
    """Checker (b): two changes in one run, so the cause cannot be isolated.

    A change span is one the parser recorded as a change. Two or more different components
    changed in the same run is a conflict.
    """
    conflicts: list[Conflict] = []
    for run_num, run_span_list in _group_by_run(spans).items():
        changed = {entity_of(s) for s in run_span_list if span_kind(s) == "change"}
        if len(changed) > 1:
            conflicts.append(Conflict(
                conflict_type=ConflictType.MULTIPLE_CHANGES,
                span_ids=[s.span_id for s in run_span_list if span_kind(s) == "change"],
                message=f"Multiple changes in run {run_num}: {', '.join(sorted(n.replace('_', ' ') for n in changed))}. "
                        f"Cannot isolate cause.",
                confidence=1.0,
            ))
    return conflicts


def _phrase_span(
    text: str, match: re.Match[str], run_number: int, index: int, timestamp: datetime
) -> ProvenanceSpan:
    """A span for the exact words of an ambiguous phrase, so the claim cites them."""
    start = len(text[: match.start()].encode("utf-8"))
    end = len(text[: match.end()].encode("utf-8"))
    return ProvenanceSpan(
        span_id=f"run:{run_number}:phrase:{index}",
        source_title=f"voice:narration:{run_number}",
        byte_start=start,
        byte_end=end,
        entity_key="comparison",
        claim_predicate="ambiguous_comparison",
        value=match.group(0),
        valid_from=timestamp,
        valid_to=timestamp + timedelta(milliseconds=1),
        recorded_at=timestamp,
    )


def check_ambiguous_comparison(
    spans: list[ProvenanceSpan],
    text: str,
    timestamp: datetime,
    profile: Profile | None = None,
    run_number: int | None = None,
    evidence: list[ProvenanceSpan] | None = None,
) -> list[Conflict]:
    """Checker (c): a comparison with no reference run, such as "it's better now".

    The shared phrases apply to every profile. A profile can add its own ("smoother now"). When
    ``run_number`` is given, each phrase becomes a span appended to ``evidence`` that the conflict
    cites, so the claim points at the exact words.
    """
    patterns = [*AMBIGUOUS_PATTERNS, *(profile.ambiguity_phrases if profile else [])]
    conflicts: list[Conflict] = []
    accepted: list[tuple[int, int]] = []

    for pattern in patterns:
        for match in re.finditer(pattern, text, re.IGNORECASE):
            # One conflict per phrase, even when several patterns match the same words
            if any(match.start() < end and start < match.end() for start, end in accepted):
                continue
            accepted.append((match.start(), match.end()))
            cited = [s.span_id for s in spans]
            if run_number is not None and evidence is not None:
                phrase = _phrase_span(text, match, run_number, len(evidence), timestamp)
                evidence.append(phrase)
                cited = [phrase.span_id]
            conflicts.append(Conflict(
                conflict_type=ConflictType.AMBIGUOUS_COMPARISON,
                span_ids=cited,
                message=f"{AMBIGUOUS_COMPARISON_PREFIX} \"{match.group(0)}\" - better than which run?",
                confidence=1.0,
            ))

    return conflicts


def run_all_checkers(
    spans: list[ProvenanceSpan],
    text: str,
    timestamp: datetime,
    profile: Profile | None = None,
    previous: RunState | None = None,
    stated_old: dict[tuple[str, str], float | str] | None = None,
    run_number: int | None = None,
) -> CheckerResult:
    """Run all checkers and return combined results."""
    profile = _profile(profile)
    evidence: list[ProvenanceSpan] = []
    # Order matters: the first conflict is the one that is spoken. Problems with how the run was
    # set up (two changes, no reference run) come before a mismatch that depends on them.
    all_conflicts: list[Conflict] = []
    all_conflicts.extend(check_multiple_changes(spans, timestamp))
    all_conflicts.extend(check_ambiguous_comparison(spans, text, timestamp, profile, run_number, evidence))
    all_conflicts.extend(check_measurement_fit(spans, text, timestamp, profile, previous, stated_old))

    audit_claims = [
        AuditClaim(
            statement=conflict.message,
            derivation=EpistemicDerivation.CONFLICT_DETECTED,
            cited_span_ids=conflict.span_ids,
            confidence=None,  # computed by the engine, never set here
        )
        for conflict in all_conflicts
    ]
    return CheckerResult(
        has_conflicts=bool(all_conflicts),
        conflicts=all_conflicts,
        audit_claims=audit_claims,
        evidence_spans=evidence,
    )


def _group_by_run(spans: list[ProvenanceSpan]) -> dict[int, list[ProvenanceSpan]]:
    """Group spans by run number, read from the span id ("run:1:change:0" is run 1)."""
    run_spans: dict[int, list[ProvenanceSpan]] = {}
    for span in spans:
        run_num = span_run_number(span)
        if run_num is not None:
            run_spans.setdefault(run_num, []).append(span)
    return run_spans
