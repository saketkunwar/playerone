"""Causal tracer to answer "which change caused the improvement?"."""

from __future__ import annotations

from dataclasses import dataclass, field
from collections.abc import Collection, Iterable
from typing import NamedTuple

from capme.csp.models import AuditClaim, EpistemicDerivation, ProvenanceSpan


TIE_TOLERANCE = 1e-6
MAX_CAUSAL_CONFIDENCE = 0.9


class ImprovementTrace(NamedTuple):
    """Trace of what caused an improvement."""
    improved_metric: str  # e.g., "voltage_v"
    previous_value: float
    current_value: float
    delta: float
    span_ids: list[str]  # Change spans of the improving run, then the two measurement spans
    run_numbers: list[int]
    change_entities: list[str]  # Entities changed in the improving run, e.g. ["run:2:R1"]


@dataclass
class CausalAnswer:
    """Answer to a causal query."""
    question: str
    answer: str
    improvement_traces: list[ImprovementTrace]
    audit_claim: AuditClaim
    isolated: bool = False  # True when exactly one change can be named as the cause
    set_aside: list[int] = field(default_factory=list)  # runs that improved but contradict earlier runs
    best_traces: list[ImprovementTrace] = field(default_factory=list)  # Largest gain, ties included


def find_cause_of_improvement(
    spans: list[ProvenanceSpan],
    metric: str = "voltage_v",
    better: str = "higher",
    set_aside_runs: Collection[int] = (),
) -> CausalAnswer | None:
    """Find which change caused the improvement in the given metric.

    A run counts as an improvement only when the metric moved in the "better" direction over
    the run just before it ("higher" or "lower"; any other value means there is no improvement
    to trace) and the run recorded at least one change. A run in ``set_aside_runs`` (one the engine
    found contradictory) is not blamed or credited: it is reported as set aside instead. Runs with no recorded change are skipped,
    because there is nothing to blame.

    The answer names one run only when it has the largest gain, alone, with a single
    change. Equal gains or several changes in the best run are reported as not isolated.

    Args:
        spans: List of provenance spans from multiple runs
        metric: The metric to trace (e.g., "voltage_v")

    Returns:
        CausalAnswer with the cause, or None if no improvement found
    """
    if better not in ("higher", "lower"):
        return None
    run_spans = _group_by_run(spans)

    improvements: list[ImprovementTrace] = []
    readings: dict[int, tuple[ProvenanceSpan, float]] = {}

    for run_num in sorted(run_spans):
        reading = _metric_reading(run_spans[run_num], metric)
        if reading is None:
            continue
        readings[run_num] = reading
        previous = readings.get(run_num - 1)
        if previous is None:
            continue
        gain = reading[1] - previous[1] if better == "higher" else previous[1] - reading[1]
        if gain <= 0:
            continue

        change_spans = [s for s in run_spans[run_num] if ":change:" in s.span_id]
        if not change_spans:
            continue

        improvements.append(ImprovementTrace(
            improved_metric=metric,
            previous_value=previous[1],
            current_value=reading[1],
            delta=gain,
            span_ids=[s.span_id for s in change_spans] + [previous[0].span_id, reading[0].span_id],
            run_numbers=[run_num - 1, run_num],
            change_entities=sorted({s.entity_key for s in change_spans if s.entity_key}),
        ))

    set_aside = [t.run_numbers[1] for t in improvements if t.run_numbers[1] in set_aside_runs]
    improvements = [t for t in improvements if t.run_numbers[1] not in set_aside_runs]
    if not improvements:
        return None

    # Rank by size of gain. Gains within TIE_TOLERANCE count as equal, so float noise
    # (5.4 - 5.2 vs 5.6 - 5.4) cannot decide the winner.
    top_delta = max(t.delta for t in improvements)
    best = [t for t in improvements if top_delta - t.delta <= TIE_TOLERANCE]
    candidates = sum(max(len(t.change_entities), 1) for t in best)
    isolated = candidates == 1

    if isolated:
        trace = best[0]
        answer_text = (
            f"Run {trace.run_numbers[1]} improved {metric} by {trace.delta:.2f} "
            f"from {trace.previous_value:.2f} to {trace.current_value:.2f}, "
            f"the largest gain. Cause: spans {', '.join(trace.span_ids)}"
        )
    elif len(best) == 1:
        trace = best[0]
        answer_text = (
            f"Run {trace.run_numbers[1]} gave the largest gain in {metric}, "
            f"{trace.delta:.2f}, but it made {len(trace.change_entities)} changes "
            f"({', '.join(trace.change_entities)}), so the cause is not isolated. "
            f"Cited spans: {', '.join(trace.span_ids)}"
        )
    else:
        run_list = _join_runs([t.run_numbers[1] for t in best])
        answer_text = (
            f"Runs {run_list} each improved {metric} by {best[0].delta:.2f}, "
            f"so the cause is not isolated to one change. "
            f"Cited spans: {', '.join(_unique(i for t in best for i in t.span_ids))}"
        )

    if set_aside:
        answer_text += (
            f". Run {_join_runs(set_aside)} also improved {metric} but is set aside, "
            f"because the engine found it contradicts the earlier runs"
        )

    cited = _unique(i for t in best for i in t.span_ids)
    # Computed, not supplied: full trust in a lone candidate, shared evenly across ties.
    confidence = round(MAX_CAUSAL_CONFIDENCE / candidates, 2)

    audit_claim = AuditClaim(
        statement=answer_text,
        derivation=EpistemicDerivation.MULTI_HOP_INFERENCE,
        cited_span_ids=cited,
        confidence=confidence,
    )

    return CausalAnswer(
        question="which change actually caused the improvement?",
        answer=answer_text,
        improvement_traces=improvements,
        audit_claim=audit_claim,
        isolated=isolated,
        set_aside=set_aside,
        best_traces=best,
    )


def _unique(items: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(items))


def _join_runs(numbers: list[int]) -> str:
    if len(numbers) <= 2:
        return " and ".join(str(n) for n in numbers)
    return ", ".join(str(n) for n in numbers[:-1]) + f" and {numbers[-1]}"


def _metric_reading(
    run_span_list: list[ProvenanceSpan],
    metric: str,
) -> tuple[ProvenanceSpan, float] | None:
    """The first span in the run that holds a numeric value for the metric."""
    for span in run_span_list:
        if span.claim_predicate == metric and span.value is not None:
            try:
                return span, float(span.value)
            except (ValueError, TypeError):
                continue
    return None


def _group_by_run(spans: list[ProvenanceSpan]) -> dict[int, list[ProvenanceSpan]]:
    """Group spans by run number."""
    run_spans: dict[int, list[ProvenanceSpan]] = {}

    for span in spans:
        if span.span_id and span.span_id.startswith("run:"):
            parts = span.span_id.split(":")
            if len(parts) >= 2:
                try:
                    run_num = int(parts[1])
                except ValueError:
                    continue
                run_spans.setdefault(run_num, []).append(span)

    return run_spans
