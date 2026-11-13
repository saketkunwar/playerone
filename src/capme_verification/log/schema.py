"""Verification_Log event schema (design "Verification_Log writer"; Req 25.6-25.11).

No field has a default, so a missing key fails validation and nullable fields
must be present with an explicit ``null`` (Req 25.8).
"""
from __future__ import annotations

import json
from typing import Annotated, Any, Literal, Self

from pydantic import (
    UUID4,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

OracleType = Literal[
    "PBT_INVARIANT", "METAMORPHIC", "ALLEN_TEMPORAL", "RECTANGLE_ALGEBRA", "SET_CONTAINMENT",
    "BELNAP_BILATTICE", "BOTTLENECK_SEMIRING", "MUTATION_GATE", "STAGE0_CONTRADICTION",
    "ARBITER_DISPUTE", "VANILLA_BASELINE", "JEV_EVAL", "HARDENED_FALSE_NEGATIVE",
]
MrClass = Literal["INVERTIVE", "IDEMPOTENT", "PERMUTATIVE", "ADDITIVE", "INCLUSIVE", "DIFFERENTIAL"]
Outcome = Literal[
    "CAUGHT_BUG", "PASSED", "FALSE_POSITIVE", "ARBITER_INVOKED", "SPEC_DISPUTE",
    "HARDENED_FALSE_NEGATIVE",
]
Finder = Literal["vanilla", "live_test", "later_task"]
COUNTEREXAMPLE_TYPES: frozenset[str] = frozenset({
    "PBT_INVARIANT", "METAMORPHIC", "ALLEN_TEMPORAL", "RECTANGLE_ALGEBRA",
    "SET_CONTAINMENT", "BELNAP_BILATTICE", "BOTTLENECK_SEMIRING",
})


class Mutant(BaseModel):
    model_config = ConfigDict(extra="forbid")
    file: str
    line: int
    operator: str
    status: Literal["KILLED", "SURVIVED", "TIMEOUT", "NO_COVERAGE", "ERROR"]
    patch: str


class TestTypeBreakdown(BaseModel):
    __test__ = False  # not a pytest class
    model_config = ConfigDict(extra="forbid")
    unit: int
    integration: int
    example_based: int


class VerificationEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: UUID4
    ts_utc: AwareDatetime
    project_id: Annotated[str, Field(min_length=1)]
    task_id: str
    task_title: str
    tier: Literal[0, 1, 2]
    stage: Annotated[int, Field(ge=0, le=6)]
    oracle_type: OracleType
    mr_class: MrClass | None
    requirement_ids: list[str]
    oracle_name: str
    outcome: Outcome
    counterexample: str | None
    hypothesis_examples_tried: Annotated[int, Field(ge=0)] | None
    hypothesis_shrink_steps: Annotated[int, Field(ge=0)] | None
    stage_wall_clock_ms: Annotated[int, Field(ge=0)] | None
    mutation_kill_rate: Annotated[float, Field(ge=0, le=1)] | None
    surviving_mutants: list[Mutant] | None
    vanilla_shadow_missed: bool | None
    false_positive_reason: str | None
    arbiter_resolution: Literal["SPEC_UPDATED", "TEST_UPDATED", "BOTH", "WONTFIX"] | None
    token_cost_usd: Annotated[float, Field(ge=0)] | None
    langfuse_trace_id: str | None
    notes: str | None

    @field_validator("ts_utc")
    @classmethod
    def _utc_offset_zero(cls, v: AwareDatetime) -> AwareDatetime:
        offset = v.utcoffset()
        if offset is None or offset.total_seconds() != 0:
            raise ValueError("ts_utc must have UTC offset zero")
        return v

    @model_validator(mode="after")
    def _caught_bug_has_counterexample(self) -> Self:  # Req 25.9
        if self.outcome == "CAUGHT_BUG" and self.oracle_type in COUNTEREXAMPLE_TYPES:
            if (
                self.counterexample is None
                or self.hypothesis_examples_tried is None
                or self.hypothesis_shrink_steps is None
            ):
                raise ValueError(
                    "CAUGHT_BUG requires counterexample, hypothesis_examples_tried "
                    "and hypothesis_shrink_steps to be non-null"
                )
        return self


class VanillaComparison(BaseModel):
    """Req 26.10 comparison fields; all present, each may be null."""

    model_config = ConfigDict(extra="forbid")
    vanilla_test_count: int | None
    vanilla_tests_passed: int | None
    vanilla_tests_failed: int | None
    vanilla_line_coverage_pct: float | None
    vanilla_branch_coverage_pct: float | None
    vanilla_mutation_kill_rate: float | None
    vanilla_execution_time_ms: int | None
    vanilla_test_type_breakdown: TestTypeBreakdown | None
    vanilla_cost_usd: float | None
    hardened_pbt_examples_tried: int | None
    hardened_mutation_kill_rate: float | None
    hardened_execution_time_ms: int | None
    hardened_cost_usd: float | None
    pre_fix_snapshot: str | None


class VanillaBaselineEvent(VerificationEvent, VanillaComparison):  # Req 25.10
    oracle_type: Literal["VANILLA_BASELINE"]


class HardenedFalseNegativeFields(BaseModel):
    """Req 24.7 (capme-agent-frontend): a defect found after the task's Tier 2 gate PASSED."""

    model_config = ConfigDict(extra="forbid")
    spec: Annotated[str, Field(min_length=1)]
    violated_criterion: Annotated[str, Field(min_length=1)]
    defect_summary: Annotated[str, Field(min_length=1)]
    finder: Finder
    finder_ref: Annotated[str, Field(min_length=1)]  # the test or task id that found it
    fixing_task_id: Annotated[str, Field(min_length=1)]

    @field_validator("defect_summary")
    @classmethod
    def _one_line(cls, v: str) -> str:
        if "\n" in v or "\r" in v:
            raise ValueError("defect_summary must be one line")
        return v


class HardenedFalseNegativeEvent(VerificationEvent, HardenedFalseNegativeFields):
    oracle_type: Literal["HARDENED_FALSE_NEGATIVE"]
    outcome: Literal["HARDENED_FALSE_NEGATIVE"]
    tier: Literal[2]

    @model_validator(mode="after")
    def _task_id_is_in_spec(self) -> Self:
        # Events key a task by its ref: bare id for the engine spec, "<spec>/<id>" otherwise.
        owner, sep, _ = self.task_id.rpartition("/")
        if (owner if sep else "capme-engine") != self.spec:
            raise ValueError("task_id does not belong to spec")
        return self


AnyEvent = VerificationEvent | VanillaBaselineEvent | HardenedFalseNegativeEvent


def parse_event(d: dict[str, Any]) -> AnyEvent:
    """Validate ``d``; comparison fields are valid only on VANILLA_BASELINE events."""
    if d.get("oracle_type") == "VANILLA_BASELINE":
        return VanillaBaselineEvent.model_validate(d)
    if d.get("oracle_type") == "HARDENED_FALSE_NEGATIVE" or d.get("outcome") == "HARDENED_FALSE_NEGATIVE":
        return HardenedFalseNegativeEvent.model_validate(d)
    return VerificationEvent.model_validate(d)


def to_line(ev: AnyEvent) -> str:
    """Canonical single-line serialization ending in one newline; nulls are explicit."""
    return (
        json.dumps(
            ev.model_dump(mode="json"),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        + "\n"
    )
