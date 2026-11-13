"""Core tool functions shared by the MCP server and the hooks (design "Pipeline").

Each function returns its success model or ``ToolErrorOut`` and never raises for
expected failures, so a crash in one call never skips the next (Req 24.22).
No LLM calls (Req 24.34).
"""
from __future__ import annotations

import json
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from capme.security.redact import redact
from capme_verification import snapshots, specs
from capme_verification.config import VerificationSettings
from capme_verification.gate_status import StateFileError, read_gate_status, status_of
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


GATE_STATUS_FILE = "verification/gate_status.json"


def _known_hfn(log_path: Path) -> set[tuple[str, str, str]]:
    """``(task_id, violated_criterion, finder_ref)`` of every HARDENED_FALSE_NEGATIVE in the log."""
    seen: set[tuple[str, str, str]] = set()
    if not log_path.exists():
        return seen
    with log_path.open("rb") as f:
        for raw in f:
            try:
                d = json.loads(raw)
            except ValueError:
                continue
            if isinstance(d, dict) and d.get("oracle_type") == "HARDENED_FALSE_NEGATIVE":
                seen.add((str(d.get("task_id")), str(d.get("violated_criterion")),
                          str(d.get("finder_ref"))))
    return seen


def record_hardened_false_negative(  # noqa: PLR0913
    settings: VerificationSettings,
    repo: Path,
    *,
    spec: str,
    task_id: str,
    task_title: str,
    violated_criterion: str,
    defect_summary: str,
    finder: Literal["vanilla", "live_test", "later_task"],
    finder_ref: str,
    fixing_task_id: str,
    ts_utc: str | None = None,
) -> LogEventOut | ToolErrorOut:
    """Req 24.7 (capme-agent-frontend): append a HARDENED_FALSE_NEGATIVE event.

    ``task_id`` is the bare id inside ``spec``. The event is refused unless the Gate_Status_File
    records that task as PASSED (the Tier 2 trigger), and a second event with the same task,
    criterion and finder reference is refused (the log is append-only, so a repeat must not add
    a line). The log line itself goes through ``log_oracle_event`` validation and the writer.
    """
    try:
        records = read_gate_status(repo / GATE_STATUS_FILE).get("tasks", {})
    except (StateFileError, OSError) as exc:
        return _err("STATE_FILE", exc)
    if status_of(records, specs.key(spec, task_id)) != "PASSED":
        return _err("GATE_NOT_PASSED", f"{specs.key(spec, task_id)} has no PASSED Tier 2 gate")
    ref = specs.ref(spec, task_id)
    log_path = settings.VERIFICATION_LOG_PATH
    if not log_path.is_absolute():
        log_path = repo / log_path
    if (ref, violated_criterion, finder_ref) in _known_hfn(log_path):
        return _err("DUPLICATE_DEFECT", f"{ref} {violated_criterion} {finder_ref}")
    now = ts_utc or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    event: dict[str, Any] = {
        "event_id": str(uuid.uuid4()), "ts_utc": now, "project_id": settings.VERIFICATION_PROJECT_ID,
        "task_id": ref, "task_title": task_title, "tier": 2, "stage": 6,
        "oracle_type": "HARDENED_FALSE_NEGATIVE", "mr_class": None,
        "requirement_ids": [violated_criterion], "oracle_name": f"hardened_false_negative:{finder}",
        "outcome": "HARDENED_FALSE_NEGATIVE", "counterexample": None,
        "hypothesis_examples_tried": None, "hypothesis_shrink_steps": None,
        "stage_wall_clock_ms": None, "mutation_kill_rate": None, "surviving_mutants": None,
        "vanilla_shadow_missed": None, "false_positive_reason": None, "arbiter_resolution": None,
        "token_cost_usd": None, "langfuse_trace_id": None, "notes": None,
        "spec": spec, "violated_criterion": violated_criterion, "defect_summary": defect_summary,
        "finder": finder, "finder_ref": finder_ref, "fixing_task_id": fixing_task_id,
    }
    result = writer.VerificationLogWriter(
        settings.model_copy(update={"VERIFICATION_LOG_PATH": log_path})
    ).append(event)
    if isinstance(result, writer.ToolError):
        return ToolErrorOut(code=result.code, message=redact(result.message))
    return LogEventOut(event_id=str(result))
