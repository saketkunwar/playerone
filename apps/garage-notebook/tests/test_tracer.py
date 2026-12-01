"""Tests for the tracer module."""

import pytest
from datetime import UTC, datetime

from capme.csp.models import ProvenanceSpan

from notebook.tracer import (
    CausalAnswer,
    find_cause_of_improvement,
    ImprovementTrace,
)


def create_span(
    span_id: str,
    entity_key: str,
    predicate: str,
    value: str,
    timestamp: datetime,
) -> ProvenanceSpan:
    """Helper to create a span."""
    return ProvenanceSpan(
        span_id=span_id,
        source_title="test",
        byte_start=0,
        byte_end=100,
        entity_key=entity_key,
        claim_predicate=predicate,
        value=value,
        valid_from=timestamp,
        recorded_at=timestamp,
    )


class TestFindCauseOfImprovement:
    def test_single_improvement(self):
        now = datetime.now(UTC)
        
        spans = [
            # Run 1 - baseline
            create_span("run:1:meas:0", "run:1:voltage_v", "voltage_v", "5.0", now),
            # Run 2 - improved
            create_span("run:2:change:0", "run:2:R1", "resistance_ohms", "4700", now),
            create_span("run:2:meas:0", "run:2:voltage_v", "voltage_v", "5.5", now),
        ]
        
        result = find_cause_of_improvement(spans, metric="voltage_v")
        
        assert result is not None
        assert result.improvement_traces[0].delta == pytest.approx(0.5)
        assert result.improvement_traces[0].improved_metric == "voltage_v"
    
    def test_no_improvement(self):
        now = datetime.now(UTC)
        
        spans = [
            create_span("run:1:meas:0", "run:1:voltage_v", "voltage_v", "5.0", now),
            create_span("run:2:meas:0", "run:2:voltage_v", "voltage_v", "4.5", now),
        ]
        
        result = find_cause_of_improvement(spans, metric="voltage_v")
        
        assert result is None
    
    def test_multiple_improvements(self):
        now = datetime.now(UTC)
        
        spans = [
            # Run 1 - baseline
            create_span("run:1:meas:0", "run:1:voltage_v", "voltage_v", "5.0", now),
            # Run 2 - improved
            create_span("run:2:change:0", "run:2:R1", "resistance_ohms", "4700", now),
            create_span("run:2:meas:0", "run:2:voltage_v", "voltage_v", "5.5", now),
            # Run 3 - improved again
            create_span("run:3:change:0", "run:3:R1", "resistance_ohms", "2200", now),
            create_span("run:3:meas:0", "run:3:voltage_v", "voltage_v", "5.8", now),
        ]
        
        result = find_cause_of_improvement(spans, metric="voltage_v")
        
        assert result is not None
        assert len(result.improvement_traces) == 2
    
    def test_causal_answer_structure(self):
        now = datetime.now(UTC)
        
        spans = [
            create_span("run:1:meas:0", "run:1:voltage_v", "voltage_v", "5.0", now),
            create_span("run:2:change:0", "run:2:R1", "resistance_ohms", "4700", now),
            create_span("run:2:meas:0", "run:2:voltage_v", "voltage_v", "5.5", now),
        ]
        
        result = find_cause_of_improvement(spans, metric="voltage_v")
        
        assert result is not None
        assert result.question == "which change actually caused the improvement?"
        assert result.audit_claim.derivation.name == "MULTI_HOP_INFERENCE"
        assert result.audit_claim.confidence == pytest.approx(0.9)
        assert result.isolated


class TestTracerCauses:
    def test_cause_cites_change_span_of_improving_run(self):
        now = datetime.now(UTC)
        spans = [
            create_span("run:1:meas:0", "run:1:voltage_v", "voltage_v", "5.0", now),
            create_span("run:2:change:0", "run:2:R1", "resistance_ohms", "4700", now),
            create_span("run:2:meas:0", "run:2:voltage_v", "voltage_v", "5.2", now),
        ]

        result = find_cause_of_improvement(spans, metric="voltage_v")

        assert result is not None
        trace = result.improvement_traces[0]
        assert trace.span_ids[0] == "run:2:change:0"
        assert "run:1:meas:0" in trace.span_ids
        assert "run:2:meas:0" in trace.span_ids
        assert trace.run_numbers == [1, 2]
        assert result.audit_claim.cited_span_ids == trace.span_ids

    def test_run_without_recorded_change_is_not_an_improvement(self):
        now = datetime.now(UTC)
        spans = [
            create_span("run:1:meas:0", "run:1:voltage_v", "voltage_v", "5.0", now),
            create_span("run:2:meas:0", "run:2:voltage_v", "voltage_v", "5.2", now),
        ]

        assert find_cause_of_improvement(spans, metric="voltage_v") is None

    def test_only_runs_with_changes_are_listed(self):
        now = datetime.now(UTC)
        spans = [
            create_span("run:1:meas:0", "run:1:voltage_v", "voltage_v", "5.0", now),
            create_span("run:2:meas:0", "run:2:voltage_v", "voltage_v", "5.2", now),
            create_span("run:3:change:0", "run:3:R1", "resistance_ohms", "2200", now),
            create_span("run:3:meas:0", "run:3:voltage_v", "voltage_v", "5.4", now),
        ]

        result = find_cause_of_improvement(spans, metric="voltage_v")

        assert result is not None
        assert [t.run_numbers[1] for t in result.improvement_traces] == [3]

    def test_multiple_changes_in_improving_run_are_noted(self):
        now = datetime.now(UTC)
        spans = [
            create_span("run:1:meas:0", "run:1:voltage_v", "voltage_v", "5.0", now),
            create_span("run:2:change:0", "run:2:R1", "resistance_ohms", "4700", now),
            create_span("run:2:change:1", "run:2:C1", "capacitor_value", "None", now),
            create_span("run:2:meas:0", "run:2:voltage_v", "voltage_v", "5.2", now),
        ]

        result = find_cause_of_improvement(spans, metric="voltage_v")

        assert result is not None
        assert "not isolated" in result.answer


class TestSingleCause:
    def _spans(self, readings: list[str], changes: dict[int, int] | None = None):
        now = datetime.now(UTC)
        changes = changes or {}
        spans = []
        for run, value in enumerate(readings, start=1):
            for i in range(changes.get(run, 0 if run == 1 else 1)):
                spans.append(create_span(f"run:{run}:change:{i}", f"run:{run}:X{i}", "resistance_ohms", "100", now))
            spans.append(create_span(f"run:{run}:meas:0", f"run:{run}:voltage_v", "voltage_v", value, now))
        return spans

    def test_largest_gain_wins_alone(self):
        result = find_cause_of_improvement(self._spans(["5.0", "5.2", "5.7"]), metric="voltage_v")
        assert result is not None
        assert result.isolated
        assert [t.run_numbers[1] for t in result.best_traces] == [3]
        assert result.answer.startswith("Run 3 improved")
        assert "run:3:change:0" in result.audit_claim.cited_span_ids
        assert "run:2:change:0" not in result.audit_claim.cited_span_ids

    def test_equal_gains_are_not_isolated_despite_float_noise(self):
        result = find_cause_of_improvement(self._spans(["5.0", "5.2", "5.4", "5.6"]), metric="voltage_v")
        assert result is not None
        assert not result.isolated
        assert [t.run_numbers[1] for t in result.best_traces] == [2, 3, 4]
        assert "Runs 2, 3 and 4 each improved" in result.answer
        assert "not isolated" in result.answer
        assert result.audit_claim.confidence == pytest.approx(0.3)
        for run in (2, 3, 4):
            assert f"run:{run}:change:0" in result.audit_claim.cited_span_ids

    def test_best_run_with_two_changes_is_not_isolated(self):
        result = find_cause_of_improvement(
            self._spans(["5.0", "5.5"], changes={2: 2}), metric="voltage_v"
        )
        assert result is not None
        assert not result.isolated
        assert "not isolated" in result.answer
        assert result.audit_claim.confidence == pytest.approx(0.45)


class TestSetAsideRuns:
    def spans(self):
        now = datetime.now(UTC)
        return [
            create_span("run:1:meas:0", "voltage_v", "voltage_v", "5.0", now),
            create_span("run:2:change:0", "R1", "resistance_ohms", "4700", now),
            create_span("run:2:meas:0", "voltage_v", "voltage_v", "5.2", now),
            create_span("run:3:change:0", "R1", "resistance_ohms", "1000", now),
            create_span("run:3:meas:0", "voltage_v", "voltage_v", "5.9", now),
        ]

    def test_a_contradicted_run_is_not_credited_with_the_gain(self):
        result = find_cause_of_improvement(self.spans(), metric="voltage_v", set_aside_runs={3})
        assert result is not None
        assert [t.run_numbers[1] for t in result.best_traces] == [2]
        assert result.isolated
        assert result.set_aside == [3]
        assert "Run 3 also improved" in result.answer
        assert not any("run:3" in span for span in result.audit_claim.cited_span_ids)

    def test_without_set_aside_the_big_gain_wins(self):
        result = find_cause_of_improvement(self.spans(), metric="voltage_v")
        assert result is not None
        assert [t.run_numbers[1] for t in result.best_traces] == [3]

    def test_nothing_left_means_no_answer(self):
        assert find_cause_of_improvement(self.spans(), metric="voltage_v", set_aside_runs={2, 3}) is None
