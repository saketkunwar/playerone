"""What the notebook knew after the earlier runs: the last stated value of each variable.

A run states a value only when something changes or is measured, so "what was R1 before this
run?" is answered by the last run that set it. The fit rules compare against this state.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime

from capme.csp.models import ProvenanceSpan

from .profiles import Profile


CONTEXT_PREFIX = "ctx:"


def run_of_id(span_id: str) -> int | None:
    """The run in a span id: "run:7:change:0" and its carried copy "ctx:run:7:change:0" are run 7."""
    parts = span_id.removeprefix(CONTEXT_PREFIX).split(":")
    if len(parts) >= 2 and parts[0] == "run" and parts[1].isdigit():
        return int(parts[1])
    return None


def span_run_number(span: ProvenanceSpan) -> int | None:
    """The run a span belongs to. Carried copies of earlier runs' spans belong to no run here."""
    if span.span_id.startswith(CONTEXT_PREFIX):
        return None
    return run_of_id(span.span_id)


def span_kind(span: ProvenanceSpan) -> str | None:
    """"change", "meas", "prior", "note" or "phrase", read from the span id."""
    parts = span.span_id.split(":")
    return parts[2] if len(parts) >= 4 and parts[0] == "run" else None


def context_id(span: ProvenanceSpan) -> str:
    """Id of the copy of an earlier run's span that a later run carries ("ctx:run:9:change:0")."""
    return f"{CONTEXT_PREFIX}{span.span_id}"


def entity_of(span: ProvenanceSpan) -> str:
    """The component a span is about ("R1"), without the run it was said in."""
    return (span.entity_key or span.span_id).split(":")[-1]


@dataclass
class RunState:
    """What the earlier runs established.

    ``parameters`` and ``measurements`` are the last stated values (keyed by (entity, variable id)
    and by variable id). ``latest`` holds the span that stated each one, ``texts`` the narration of
    every earlier run (a span is checked against the words it cites), and ``last_time`` the latest
    span time, so the next run can be placed after it.
    """

    parameters: dict[tuple[str, str], float | str] = field(default_factory=dict)
    measurements: dict[str, float] = field(default_factory=dict)
    last_run: int = 0
    latest: dict[tuple[str, str], ProvenanceSpan] = field(default_factory=dict)
    texts: dict[int, str] = field(default_factory=dict)
    last_time: datetime | None = None


def _number(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def state_from_spans(
    spans: Iterable[ProvenanceSpan],
    profile: Profile,
    texts: Mapping[int, str] | None = None,
) -> RunState:
    """Fold the spans of earlier runs, oldest first, into the last known values.

    ``texts`` maps a run number to its narration. Spans carried over from earlier runs cite those
    words, so the validator needs them.
    """
    state = RunState(texts=dict(texts or {}))
    ordered = sorted(
        (s for s in spans if span_run_number(s) is not None),
        key=lambda s: (span_run_number(s) or 0),
    )
    for span in ordered:
        run = span_run_number(span) or 0
        state.last_run = max(state.last_run, run)
        for moment in (span.valid_from, span.valid_to, span.recorded_at):
            if moment is not None and (state.last_time is None or moment > state.last_time):
                state.last_time = moment
        kind = span_kind(span)
        variable = profile.variable(span.claim_predicate or "")
        # A choice variable holds a word, every other variable a number.
        value: float | str | None = span.value if variable is not None and variable.kind == "choice" else _number(span.value)
        predicate = span.claim_predicate
        if predicate is None or value is None or kind == "note":
            continue
        # A variable the profile declares has a kind. One the profile built from the narration
        # (a generic profile's "heater_setting") is a parameter if it was changed, else a measurement.
        is_parameter = variable.kind in ("parameter", "choice") if variable is not None else kind == "change"
        if kind == "change" and is_parameter:
            state.parameters[(entity_of(span), predicate)] = value
            state.latest[(entity_of(span), predicate)] = span
        elif kind == "meas" and not is_parameter and isinstance(value, float):
            state.measurements[predicate] = value
            state.latest[(entity_of(span), predicate)] = span
    return state
