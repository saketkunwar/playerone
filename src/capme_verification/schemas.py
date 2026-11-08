"""Tool input and output models shared by the Verification_MCP tools (design "Data Models").

Only the models needed so far are defined here. Later tasks add the rest.
"""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from capme_verification.log.schema import MrClass, OracleType

Language = Literal["python", "typescript", "kotlin"]
OracleOutcome = Literal["PASSED", "FAILED", "ERROR"]


class HarnessFile(BaseModel):
    """A locked file: repo-relative POSIX path and SHA-256 (Req 24.3)."""

    model_config = ConfigDict(extra="forbid")
    path: str
    sha256: str
    language: Language


class LockHarnessOut(BaseModel):
    """Result of ``lock_harness`` (Req 24.3)."""

    model_config = ConfigDict(extra="forbid")
    ir_path: str
    harness_files: list[HarnessFile]


class OracleResult(BaseModel):
    """One oracle outcome with Hypothesis_Telemetry (Req 24.4, 25.9)."""

    model_config = ConfigDict(extra="forbid")
    oracle_name: str
    property_id: int
    oracle_type: OracleType
    mr_class: MrClass | None
    requirement_ids: list[str]
    language: Language
    outcome: OracleOutcome
    counterexample: str | None
    hypothesis_examples_tried: Annotated[int, Field(ge=0)] | None
    hypothesis_shrink_steps: Annotated[int, Field(ge=0)] | None
    seed: str | None
    wall_clock_ms: Annotated[int, Field(ge=0)]


class RunHarnessOut(BaseModel):
    """Result of ``run_locked_harness`` (Req 24.4)."""

    model_config = ConfigDict(extra="forbid")
    passed: bool
    harness_tampered: bool
    oracles: list[OracleResult]


MutantStatus = Literal["KILLED", "SURVIVED", "TIMEOUT", "NO_COVERAGE", "ERROR"]


class Mutant(BaseModel):
    """One mutant in the shared, tool-independent form (design V-4)."""

    model_config = ConfigDict(extra="forbid")
    file: str
    line: int
    operator: str
    status: MutantStatus
    patch: str


class ToolErrorOut(BaseModel):
    """Error result of an MCP_Tool; ``message`` is redacted."""

    model_config = ConfigDict(extra="forbid")
    code: str
    message: str


class LogEventOut(BaseModel):
    """Result of ``log_oracle_event`` (Req 24.7)."""

    model_config = ConfigDict(extra="forbid")
    event_id: str


class MutationOut(BaseModel):
    """Result of ``run_mutation_gate`` (Req 24.5, 24.23)."""

    model_config = ConfigDict(extra="forbid")
    mutation_kill_rate: float | None
    mutants_total: int
    killed: int
    surviving_mutants: list[Mutant]
    passed: bool
