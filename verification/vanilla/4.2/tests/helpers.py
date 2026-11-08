"""Shared builders for the vanilla 4.2 suite. All values here are synthetic test data."""
from __future__ import annotations

import copy
import uuid
from typing import Any

# Synthetic stand-ins, not real credentials. Each is >= 8 chars as redaction requires.
FAKE_SECRET_A = "unit-test-fake-value-aaaa1111"
FAKE_SECRET_B = "unit-test-fake-value-bbbb2222"

# Every key the Verification_Log schema requires (Req 25.6).
EVENT_FIELDS: tuple[str, ...] = (
    "event_id", "ts_utc", "project_id", "task_id", "task_title", "tier", "stage",
    "oracle_type", "mr_class", "requirement_ids", "oracle_name", "outcome",
    "counterexample", "hypothesis_examples_tried", "hypothesis_shrink_steps",
    "stage_wall_clock_ms", "mutation_kill_rate", "surviving_mutants",
    "vanilla_shadow_missed", "false_positive_reason", "arbiter_resolution",
    "token_cost_usd", "langfuse_trace_id", "notes",
)

# Req 25.8: these must be non-null.
NON_NULL_FIELDS: tuple[str, ...] = (
    "event_id", "ts_utc", "project_id", "task_id", "task_title", "tier", "stage",
    "oracle_type", "requirement_ids", "oracle_name", "outcome",
)

NULLABLE_FIELDS: tuple[str, ...] = tuple(f for f in EVENT_FIELDS if f not in NON_NULL_FIELDS)

COMPARISON_FIELDS: tuple[str, ...] = (
    "vanilla_test_count", "vanilla_tests_passed", "vanilla_tests_failed",
    "vanilla_line_coverage_pct", "vanilla_branch_coverage_pct", "vanilla_mutation_kill_rate",
    "vanilla_execution_time_ms", "vanilla_test_type_breakdown", "vanilla_cost_usd",
    "hardened_pbt_examples_tried", "hardened_mutation_kill_rate", "hardened_execution_time_ms",
    "hardened_cost_usd", "pre_fix_snapshot",
)

PROPERTY_ORACLE_TYPES: tuple[str, ...] = (
    "PBT_INVARIANT", "METAMORPHIC", "ALLEN_TEMPORAL", "RECTANGLE_ALGEBRA",
    "SET_CONTAINMENT", "BELNAP_BILATTICE", "BOTTLENECK_SEMIRING",
)

ALL_ORACLE_TYPES: tuple[str, ...] = (
    *PROPERTY_ORACLE_TYPES, "MUTATION_GATE", "STAGE0_CONTRADICTION", "ARBITER_DISPUTE",
    "VANILLA_BASELINE", "JEV_EVAL",
)


def make_event(**overrides: Any) -> dict[str, Any]:
    """A valid non-vanilla event dict with every key present. Keyword args override fields."""
    ev: dict[str, Any] = {
        "event_id": str(uuid.uuid4()),
        "ts_utc": "2025-01-02T03:04:05+00:00",
        "project_id": "proj-test",
        "task_id": "4.2",
        "task_title": "Redaction, log writer, gate status, scope",
        "tier": 2,
        "stage": 3,
        "oracle_type": "PBT_INVARIANT",
        "mr_class": None,
        "requirement_ids": ["25.1", "25.2"],
        "oracle_name": "append_only",
        "outcome": "PASSED",
        "counterexample": None,
        "hypothesis_examples_tried": None,
        "hypothesis_shrink_steps": None,
        "stage_wall_clock_ms": 12,
        "mutation_kill_rate": None,
        "surviving_mutants": None,
        "vanilla_shadow_missed": None,
        "false_positive_reason": None,
        "arbiter_resolution": None,
        "token_cost_usd": None,
        "langfuse_trace_id": None,
        "notes": None,
    }
    ev.update(copy.deepcopy(overrides))
    return ev


def make_vanilla_event(**overrides: Any) -> dict[str, Any]:
    """A valid VANILLA_BASELINE event with all comparison fields present."""
    ev = make_event(oracle_type="VANILLA_BASELINE", outcome="PASSED", oracle_name="vanilla_summary")
    ev.update(
        vanilla_test_count=10,
        vanilla_tests_passed=9,
        vanilla_tests_failed=1,
        vanilla_line_coverage_pct=88.5,
        vanilla_branch_coverage_pct=70.0,
        vanilla_mutation_kill_rate=0.5,
        vanilla_execution_time_ms=1500,
        vanilla_test_type_breakdown={"unit": 6, "integration": 2, "example_based": 2},
        vanilla_cost_usd=0.12,
        hardened_pbt_examples_tried=1000,
        hardened_mutation_kill_rate=0.9,
        hardened_execution_time_ms=9000,
        hardened_cost_usd=0.4,
        pre_fix_snapshot="fe747ee",
    )
    ev.update(copy.deepcopy(overrides))
    return ev


def make_caught_bug(oracle_type: str = "PBT_INVARIANT", **overrides: Any) -> dict[str, Any]:
    """A valid CAUGHT_BUG event for a property-style oracle."""
    return make_event(
        oracle_type=oracle_type,
        outcome="CAUGHT_BUG",
        counterexample="x=0",
        hypothesis_examples_tried=57,
        hypothesis_shrink_steps=4,
        **overrides,
    )
