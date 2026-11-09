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
from capme_verification.mutation import normalize, python_mutmut
from capme_verification.schemas import (
    LockHarnessOut,
    LogEventOut,
    MutationOut,
    RunHarnessOut,
    ToolErrorOut,
)

_NON_PYTHON_SUFFIXES = (".ts", ".tsx", ".kt", ".kts")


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

    Only the Python tool exists so far; TypeScript or Kotlin source changes return an error.
    For a sharded run with a time budget use ``python -m capme_verification.mutation_report``."""
    try:
        lines = snapshots.changed_lines(repo, base, head)
        unsupported = sorted(
            p for p in lines if p.startswith("src/") and p.endswith(_NON_PYTHON_SUFFIXES)
        )
        if unsupported:
            return _err(
                "MUTATION_TOOL_MISSING",
                "no mutation tool for: " + ", ".join(unsupported),
            )
        return python_mutmut.run_python_mutation(
            repo, task_id, base, head, suite,
            threshold=normalize.MUTATION_KILL_THRESHOLD, seed=seed, executor=executor,
        )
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
