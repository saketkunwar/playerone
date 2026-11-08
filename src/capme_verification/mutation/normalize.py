"""Shared mutant normaliser (design V-4, "Mutation_Gate"; Req 24.5, 24.23).

Every language runner produces ``RawMutant`` values. This module maps tool statuses to the
shared ``Mutant`` statuses, drops invalid or skipped mutants, post-filters to the changed
lines of ``base..head`` and computes the kill rate. No LLM calls.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Literal

from capme_verification.schemas import Mutant, MutantStatus, MutationOut

MUTATION_KILL_THRESHOLD = 0.85

Tool = Literal["mutmut", "stryker", "pit"]

# A status mapped to None is excluded from every count (invalid or skipped mutant).
STATUS_MAP: dict[Tool, dict[str, MutantStatus | None]] = {
    "mutmut": {
        "ok_killed": "KILLED",
        "bad_timeout": "TIMEOUT",
        "bad_survived": "SURVIVED",
        "ok_suspicious": "SURVIVED",
        "untested": "NO_COVERAGE",
        "skipped": None,
    },
    "stryker": {
        "Killed": "KILLED",
        "Timeout": "TIMEOUT",
        "Survived": "SURVIVED",
        "NoCoverage": "NO_COVERAGE",
        "CompileError": None,
        "RuntimeError": None,
        "Ignored": None,
    },
    "pit": {
        "KILLED": "KILLED",
        "TIMED_OUT": "TIMEOUT",
        "SURVIVED": "SURVIVED",
        "NO_COVERAGE": "NO_COVERAGE",
        "MEMORY_ERROR": "KILLED",
        "RUN_ERROR": None,
    },
}

COUNTED: frozenset[str] = frozenset({"KILLED", "TIMEOUT", "SURVIVED", "NO_COVERAGE"})
KILLING: frozenset[str] = frozenset({"KILLED", "TIMEOUT"})
LISTED: frozenset[str] = frozenset({"SURVIVED", "NO_COVERAGE"})


@dataclass(frozen=True)
class RawMutant:
    """A mutant as a tool reported it: tool-specific status string, repo-relative file."""

    tool: Tool
    file: str
    line: int
    operator: str
    status: str
    patch: str = ""


def map_status(tool: Tool, status: str) -> MutantStatus | None:
    """Shared status for a tool status, or None when the mutant is excluded.

    An unknown status becomes ERROR, which is never counted but stays visible.
    """
    table = STATUS_MAP[tool]
    if status not in table:
        return "ERROR"
    return table[status]


def normalize(raw: Iterable[RawMutant]) -> list[Mutant]:
    out: list[Mutant] = []
    for r in raw:
        status = map_status(r.tool, r.status)
        if status is None:
            continue
        out.append(
            Mutant(file=_posix(r.file), line=r.line, operator=r.operator, status=status, patch=r.patch)
        )
    return out


def filter_to_lines(mutants: Iterable[Mutant], lines: Mapping[str, set[int]]) -> list[Mutant]:
    """Keep mutants on a changed line of their file (V-4)."""
    return [m for m in mutants if m.line in lines.get(m.file, ())]


def summarize(mutants: Iterable[Mutant], threshold: float = MUTATION_KILL_THRESHOLD) -> MutationOut:
    ms = list(mutants)
    killed = sum(1 for m in ms if m.status in KILLING)
    total = sum(1 for m in ms if m.status in COUNTED)
    rate = killed / total if total else None
    return MutationOut(
        mutation_kill_rate=rate,
        mutants_total=total,
        killed=killed,
        surviving_mutants=[m for m in ms if m.status in LISTED],
        passed=rate is not None and rate >= threshold,
    )


def empty_result() -> MutationOut:
    """No changed source lines: nothing to judge, so the gate does not pass (Req 24.23)."""
    return MutationOut(
        mutation_kill_rate=None, mutants_total=0, killed=0, surviving_mutants=[], passed=False
    )


def _posix(path: str) -> str:
    p = path.replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p
