"""Core tool functions shared by the MCP server and the hooks (design "Pipeline").

Each function returns its success model or ``ToolErrorOut`` and never raises for
expected failures, so a crash in one call never skips the next (Req 24.22).
No LLM calls (Req 24.34).
"""
from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any, Literal

from capme.security.redact import redact
from capme_verification import snapshots
from capme_verification.config import VerificationSettings
from capme_verification.harness import hashes
from capme_verification.harness.runner import Executor, default_executor
from capme_verification.harness.runner import run_locked_harness as _run_locked_harness
from capme_verification.log import writer
from capme_verification.mutation import kotlin_pit, normalize, python_mutmut, ts_stryker
from capme_verification.schemas import (
    LockHarnessOut,
    LogEventOut,
    MutationOut,
    RunHarnessOut,
    ToolErrorOut,
)

_UNSUPPORTED_SUFFIXES = (".java",)


def _err(code: str, exc: BaseException | str) -> ToolErrorOut:
    return ToolErrorOut(code=code, message=redact(str(exc)))


def lock_harness(repo: Path, task_id: str) -> LockHarnessOut | ToolErrorOut:
    """Req 24.3: hash the harness files written for ``task_id``."""
    try:
        return hashes.lock_harness(repo, task_id)
    except (hashes.HarnessLockError, OSError) as exc:
        return _err("LOCK_HARNESS", exc)


def run_locked_harness(
    repo: Path,
    task_id: str,
    commit: str | None = None,
    *,
    attempt: int | None = None,
    seed: int | None = None,
    secret_values: Iterable[str] = (),
    executor: Executor = default_executor,
) -> RunHarnessOut | ToolErrorOut:
    """Req 24.4."""
    try:
        return _run_locked_harness(
            repo, task_id, commit, attempt=attempt, seed=seed,
            secret_values=secret_values, executor=executor,
        )
    except (snapshots.GitError, OSError, ValueError) as exc:
        return _err("RUN_HARNESS", exc)


def _merge(results: list[MutationOut], threshold: float) -> MutationOut:
    killed = sum(r.killed for r in results)
    total = sum(r.mutants_total for r in results)
    rate = killed / total if total else None
    return MutationOut(
        mutation_kill_rate=rate,
        mutants_total=total,
        killed=killed,
        surviving_mutants=[m for r in results for m in r.surviving_mutants],
        passed=rate is not None and rate >= threshold,
    )


def run_mutation_gate(
    repo: Path,
    task_id: str,
    base: str,
    head: str,
    suite: Literal["hardened", "vanilla"] = "hardened",
    *,
    seed: int | None = None,
    executor: Executor = default_executor,
) -> MutationOut | ToolErrorOut:
    """Req 24.5, 24.23. Manual, serial mutation report; the post gate no longer runs it.

    Python (mutmut), TypeScript (Stryker) and Kotlin (PIT, CAPME sources under
    ``com/example/capme`` only) changes are supported; Java source changes return an error.
    A change in several languages runs each tool and merges the results.
    For a sharded run with a time budget use ``python -m capme_verification.mutation_report``."""
    try:
        lines = snapshots.changed_lines(repo, base, head)
        unsupported = sorted(
            p for p in lines if p.startswith("src/") and p.endswith(_UNSUPPORTED_SUFFIXES)
        )
        if unsupported:
            return _err(
                "MUTATION_TOOL_MISSING",
                "no mutation tool for: " + ", ".join(unsupported),
            )
        threshold = normalize.MUTATION_KILL_THRESHOLD
        has_ts = bool(ts_stryker.ts_gate_lines(lines))
        has_py = bool(python_mutmut.python_gate_lines(lines))
        has_kt = bool(kotlin_pit.kotlin_gate_lines(lines))
        results: list[MutationOut] = []
        if has_py or not (has_ts or has_kt):
            results.append(python_mutmut.run_python_mutation(
                repo, task_id, base, head, suite,
                threshold=threshold, seed=seed, executor=executor,
            ))
        if has_ts:
            results.append(ts_stryker.run_typescript_mutation(
                repo, task_id, base, head, suite,
                threshold=threshold, seed=seed, executor=executor,
            ))
        if has_kt:
            results.append(kotlin_pit.run_kotlin_mutation(
                repo, task_id, base, head, suite,
                threshold=threshold, seed=seed, executor=executor,
            ))
        return results[0] if len(results) == 1 else _merge(results, threshold)
    except (python_mutmut.MutationToolError, snapshots.GitError, OSError) as exc:
        return _err("MUTATION_GATE", exc)


def log_oracle_event(
    settings: VerificationSettings, event: dict[str, Any]
) -> LogEventOut | ToolErrorOut:
    """Req 24.7."""
    result = writer.VerificationLogWriter(settings).append(event)
    if isinstance(result, writer.ToolError):
        return ToolErrorOut(code=result.code, message=redact(result.message))
    return LogEventOut(event_id=str(result))
