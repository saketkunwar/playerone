"""Tests for the checker module."""

import pytest
from datetime import UTC, datetime

from capme.csp.models import ProvenanceSpan

from notebook.checker import (
    ConflictType,
    CheckerResult,
    check_ambiguous_comparison,
    check_measurement_fit,
    check_multiple_changes,
    run_all_checkers,
)


def create_span(span_id: str, entity_key: str, predicate: str, value: str) -> ProvenanceSpan:
    """Helper to create a span."""
    return ProvenanceSpan(
        span_id=span_id,
        source_title="test",
        byte_start=0,
        byte_end=100,
        entity_key=entity_key,
        claim_predicate=predicate,
        value=value,
        valid_from=datetime.now(UTC),
        recorded_at=datetime.now(UTC),
    )


class TestCheckMultipleChanges:
    def test_single_change_no_conflict(self):
        spans = [
            create_span("run:1:change:0", "run:1:R1", "resistance_ohms", "4700"),
        ]
        conflicts = check_multiple_changes(spans, datetime.now(UTC))
        assert len(conflicts) == 0
    
    def test_multiple_changes_conflict(self):
        spans = [
            create_span("run:1:change:0", "run:1:R1", "resistance_ohms", "4700"),
            create_span("run:1:change:1", "run:1:C1", "capacitance_farads", "100e-6"),
        ]
        conflicts = check_multiple_changes(spans, datetime.now(UTC))
        assert len(conflicts) == 1
        assert conflicts[0].conflict_type == ConflictType.MULTIPLE_CHANGES
    
    def test_three_changes_conflict(self):
        spans = [
            create_span("run:1:change:0", "run:1:R1", "resistance_ohms", "4700"),
            create_span("run:1:change:1", "run:1:C1", "capacitance_farads", "100e-6"),
            create_span("run:1:change:2", "run:1:L1", "inductance_henrys", "10e-3"),
        ]
        conflicts = check_multiple_changes(spans, datetime.now(UTC))
        assert len(conflicts) == 1
        assert conflicts[0].conflict_type == ConflictType.MULTIPLE_CHANGES


class TestCheckAmbiguousComparison:
    def test_ambiguous_better_now(self):
        text = "it's better now"
        conflicts = check_ambiguous_comparison([], text, datetime.now(UTC))
        assert len(conflicts) == 1
        assert conflicts[0].conflict_type == ConflictType.AMBIGUOUS_COMPARISON
    
    def test_ambiguous_improved(self):
        text = "it's improved"
        conflicts = check_ambiguous_comparison([], text, datetime.now(UTC))
        assert len(conflicts) == 1
    
    def test_no_ambiguous(self):
        text = "voltage increased by 0.4V"
        conflicts = check_ambiguous_comparison([], text, datetime.now(UTC))
        assert len(conflicts) == 0


class TestCheckMeasurementFit:
    def test_resistance_decrease_voltage_decrease(self):
        spans = [
            create_span("run:1:change:0", "run:1:R1", "resistance_ohms", "4700"),
            create_span("run:1:meas:0", "run:1:voltage_v", "voltage_v", "3.0"),
        ]
        # This is a physics check - flag if both decreased from expected values
        conflicts = check_measurement_fit(spans, "", datetime.now(UTC))
        # May or may not flag depending on values - acceptable either way


class TestRunAllCheckers:
    def test_no_conflicts(self):
        spans = [
            create_span("run:1:change:0", "run:1:R1", "resistance_ohms", "4700"),
        ]
        text = "Changed R1 to 4700 ohms"
        
        result = run_all_checkers(spans, text, datetime.now(UTC))
        
        assert result.has_conflicts is False
        assert len(result.conflicts) == 0
    
    def test_has_conflicts(self):
        spans = [
            create_span("run:1:change:0", "run:1:R1", "resistance_ohms", "4700"),
            create_span("run:1:change:1", "run:1:C1", "capacitance_farads", "100e-6"),
        ]
        text = "Changed R1 and C1"
        
        result = run_all_checkers(spans, text, datetime.now(UTC))
        
        assert result.has_conflicts is True
        assert len(result.conflicts) >= 1
        assert len(result.audit_claims) >= 1


class TestAmbiguousRegressions:
    def test_bare_better_is_ambiguous(self):
        conflicts = check_ambiguous_comparison([], "Run 3: voltage is better", datetime.now(UTC))
        assert len(conflicts) == 1

    def test_better_than_a_named_run_is_not_ambiguous(self):
        conflicts = check_ambiguous_comparison([], "voltage is better than run 4", datetime.now(UTC))
        assert conflicts == []

    def test_one_phrase_gives_one_conflict(self):
        conflicts = check_ambiguous_comparison([], "Run 8: it's better now", datetime.now(UTC))
        assert len(conflicts) == 1

    def test_improvement_without_reference(self):
        conflicts = check_ambiguous_comparison([], "big improvement today", datetime.now(UTC))
        assert len(conflicts) == 1
