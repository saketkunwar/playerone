"""Task hook CLI: ``python -m capme_verification.hook pre|post|backfill`` (design "Hook files",
"PreTaskExec flow", "PostTaskExec flow"; Req 24.11 to 24.26, 24.34, 24.37, 24.39).

Exit codes: ``pre`` exits 2 to block (fail closed on any unexpected error); ``post`` always exits
0 and records PASSED or FAILED in the Gate_Status_File (V-5: FAILED is written before the gate
starts). Neither mode makes an LLM call.

Dispatch (task 2.6): tasks without a decimal ID are not gated; ``vanilla-tests`` tasks leave the
gate status unchanged; ``locked-tests`` tasks run ``lock_harness`` for the task they write the
harness for (the next sibling, ``N.k`` -> ``N.k+1``).
Stage 0, the red-state check and Langfuse/vanilla stages arrive in later tasks and are reported
as NOT YET RUN in the output.
"""
from __future__ import annotations

import argparse
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from capme_verification import hook_payload, pipeline, scope, snapshots
from capme_verification.config import SettingsError, VerificationSettings, load_settings
from capme_verification.gate_status import (
    BLOCKING_STATES,
    StateFileError,
    read_json,
    status_of,
    write_json_atomic,
)
from capme_verification.harness import hashes
from capme_verification.harness.runner import (
    Executor,
    clean_env,
    default_executor,
    seed_for,
)
from capme_verification.harness.runner import _link_node_modules as link_node_modules
from capme_verification.schemas import MutationOut, RunHarnessOut, ToolErrorOut
from capme_verification.tiers import (
    DEFAULT_TASKS_MD,
    TaskEntry,
    TierRegistry,
    is_stale,
    load_registry,
)

GATE_STATUS_PATH = "verification/gate_status.json"
REGISTRY_PATH = "verification/tier_registry.json"
STATE_DIR = "verification/task_state"
CHECK_TIMEOUT_S = 1700
LOCKED = "locked-tests"
VANILLA = "vanilla-tests"
ARBITRATION_THRESHOLD = 3


# ---------------------------------------------------------------- helpers
def _now() -> str:
    return datetime.now(UTC).isoformat()


def _numeric(task_id: str) -> tuple[int, ...]:
    return tuple(int(p) for p in task_id.split("."))


def _is_gated_id(task_id: str) -> bool:
    return "." in task_id


def harness_target(task_id: str) -> str:
    """Task whose harness a ``locked-tests`` task writes: the next sibling (Notes in tasks.md)."""
    parts = task_id.split(".")
    parts[-1] = str(int(parts[-1]) + 1)
    return ".".join(parts)


def _tasks_md(repo: Path, payload: hook_payload.HookPayload) -> Path:
    p = Path(payload.tasks_file) if payload.tasks_file else DEFAULT_TASKS_MD
    p = p if p.is_absolute() else repo / p
    return p / "tasks.md" if p.is_dir() else p


def _state_path(repo: Path, task_id: str) -> Path:
    return repo / STATE_DIR / f"{task_id}.json"


def read_state(repo: Path, task_id: str) -> dict[str, Any]:
    try:
        data = read_json(_state_path(repo, task_id))
    except (FileNotFoundError, StateFileError):
        return {}
    return data if isinstance(data, dict) else {}


def write_state(repo: Path, task_id: str, state: Mapping[str, Any]) -> None:
    write_json_atomic(_state_path(repo, task_id), dict(state))


def _gate_records(path: Path) -> dict[str, dict[str, Any]]:
    """``{task_id: record}`` from the Gate_Status_File; ``{}`` when absent.

    Reads the file itself, so it does not depend on the shape that
    ``gate_status.read_gate_status`` returns. Raises ``StateFileError`` when the file
    exists but is not ``{"tasks": {id: object}}``.
    """
    try:
        data = read_json(path)
    except FileNotFoundError:
        return {}
    tasks = data.get("tasks") if isinstance(data, dict) else None
    if not isinstance(tasks, dict) or not all(isinstance(v, dict) for v in tasks.values()):
        raise StateFileError(f"{path} cannot be parsed: expected an object with a 'tasks' mapping")
    return {str(k): v for k, v in tasks.items()}


def _write_status(
    repo: Path,
    task_id: str,
    status: str,
    *,
    failing: Sequence[str] = (),
    reason: str | None = None,
    consecutive: int | None = None,
) -> None:
    """Replace one task record, keeping the other records (Req 24.15)."""
    path = repo / GATE_STATUS_PATH
    records = _gate_records(path)
    old = records.get(task_id, {})
    cons = old.get("consecutive_failures", 0) if consecutive is None else consecutive
    records[task_id] = {
        "status": status,
        "ts_utc": _now(),
        "failing_oracles": list(failing),
        "consecutive_failures": cons if isinstance(cons, int) else 0,
        "reason": reason,
    }
    write_json_atomic(path, {"version": 1, "tasks": records})


# ---------------------------------------------------------------- pre
def _blockers(
    reg: TierRegistry, entry: TaskEntry | None, task_id: str, gs: dict[str, dict[str, Any]]
) -> list[tuple[str, str]]:
    if entry is not None:
        earlier = reg.tasks_before(task_id)
    else:
        key = _numeric(task_id)
        earlier = [t for t in reg.tasks if _numeric(t.task_id) < key]
    out: list[tuple[str, str]] = []
    for t in earlier:
        s = status_of(gs, t.task_id)
        if t.tier == 2 and s in BLOCKING_STATES:
            out.append((t.task_id, str(s)))
    return out


def run_pre(repo: Path, payload: hook_payload.HookPayload, env: Mapping[str, str]) -> int:
    try:
        load_settings(env)
    except SettingsError as err:
        print(str(err), file=sys.stderr)
        return 2
    task_id = payload.task_id
    if task_id is None:
        print("cannot identify task", file=sys.stderr)
        return 2
    if not _is_gated_id(task_id):
        print(f"task {task_id} has no decimal ID; not gated")
        return 0
    try:
        reg = load_registry(repo / REGISTRY_PATH)
        gs = _gate_records(repo / GATE_STATUS_PATH)
    except StateFileError as err:
        print(str(err), file=sys.stderr)
        return 2
    entry = reg.lookup(task_id)
    tier = entry.tier if entry else 2
    tags = entry.tags if entry else []
    if entry is None:
        print(f"warning: task {task_id} not in Tier_Registry; treating as Tier 2")
    tasks_md = _tasks_md(repo, payload)
    if tasks_md.is_file() and is_stale(reg, tasks_md):
        print("warning: Tier_Registry is stale; run `python -m capme_verification.tiers sync`")
    if VANILLA in tags:
        print(f"task {task_id} is tagged {VANILLA}; gate status is left unchanged")
        return 0
    blockers = _blockers(reg, entry, task_id, gs)
    if blockers:
        for tid, st in blockers:
            print(f"blocked by task {tid}: {st}", file=sys.stderr)
        return 2
    state = read_state(repo, task_id)
    prev = state.get("attempt")
    attempt = (prev if isinstance(prev, int) and not isinstance(prev, bool) else 0) + 1
    if tier == 2 and LOCKED not in tags:
        snapshots.set_ref_once(repo, snapshots.stubs_ref(task_id), snapshots.take(repo, "stubs"))
        try:
            recorded = hashes.read_hashes(repo)
        except StateFileError as err:
            print(str(err), file=sys.stderr)
            return 2
        if task_id not in recorded:
            print(f"no locked harness is recorded for task {task_id}", file=sys.stderr)
            return 2
        print("NOT YET RUN: Stage 0 consistency and red-state stub check (task 33.1)")
    # V-2: the state file is written first and the base snapshot is the last step, so the
    # pipeline's own state never appears in base..head.
    state.update(attempt=attempt, seed=seed_for(task_id, attempt))
    write_state(repo, task_id, state)
    base = snapshots.take_and_record(repo, task_id, attempt, "base")
    print(f"task {task_id}: tier {tier}, attempt {attempt}, base {base[:12]}")
    return 0


# ---------------------------------------------------------------- post checks
Check = tuple[str, bool, str]


def _langs(paths: Sequence[str]) -> set[str]:
    out: set[str] = set()
    for p in paths:
        if p.endswith(".py") or p.startswith("tests/unit/python/"):
            out.add("python")
        elif p.startswith(("src/desktop/", "tests/unit/desktop/")):
            out.add("desktop")
        elif p.startswith(("src/android/", "tests/unit/android/")):
            out.add("android")
    return out


def _run(
    name: str, cmd: list[str], cwd: Path, env: dict[str, str], executor: Executor
) -> Check:
    res = executor(cmd, cwd, env, CHECK_TIMEOUT_S)
    tail = (res.stderr or res.stdout)[-400:].strip()
    return name, res.returncode == 0, "" if res.returncode == 0 else f"exit {res.returncode}: {tail}"


def typecheck(wt: Path, langs: set[str], executor: Executor) -> list[Check]:
    env = clean_env({"PYTHONPATH": str(wt / "src")})
    checks: list[Check] = []
    if "python" in langs:
        checks.append(_run(
            "mypy --strict",
            [sys.executable, "-m", "mypy", "--strict", "src/capme", "src/capme_verification"],
            wt, env, executor))
    if "desktop" in langs:
        checks.append(_run(
            "tsc --noEmit", ["npx", "tsc", "--noEmit", "-p", "src/desktop"], wt, env, executor))
    if "android" in langs:
        checks.append(_run(
            "gradle compileDebugKotlin", ["./gradlew", ":app:compileDebugKotlin"],
            wt / "src" / "android", env, executor))
    return checks


def lint(wt: Path, langs: set[str], executor: Executor) -> list[Check]:
    """Only desktop has a configured linter; other languages report no check."""
    cfgs = ("eslint.config.js", "eslint.config.mjs", ".eslintrc.json", ".eslintrc.cjs")
    if "desktop" in langs and any((wt / "src" / "desktop" / c).is_file() for c in cfgs):
        return [_run("eslint", ["npx", "eslint", "src/desktop"], wt, clean_env({}), executor)]
    return []


def unit_tests(wt: Path, langs: set[str], executor: Executor) -> list[Check]:
    env = clean_env({"PYTHONPATH": str(wt / "src")})
    checks: list[Check] = []
    if "python" in langs:
        checks.append(_run(
            "pytest tests/unit/python",
            [sys.executable, "-m", "pytest", "tests/unit/python", "-q", "-p", "no:cacheprovider"],
            wt, env, executor))
    if "desktop" in langs:
        checks.append(_run(
            "vitest tests/unit/desktop",
            ["npx", "vitest", "run", "--dir", "tests/unit/desktop"], wt, env, executor))
    if "android" in langs:
        checks.append(_run(
            "gradle testDebugUnitTest", ["./gradlew", ":app:testDebugUnitTest"],
            wt / "src" / "android", env, executor))
    return checks


def viewport_properties(wt: Path, executor: Executor) -> list[Check]:
    """Rectangle Algebra viewport property tests for ``ui-layout`` tasks (Req 24.25)."""
    if not (wt / "tests" / "properties" / "desktop").is_dir():
        return [("viewport properties", False, "tests/properties/desktop is absent")]
    return [_run(
        "viewport properties",
        ["npx", "vitest", "run", "--dir", "tests/properties/desktop"],
        wt, clean_env({}), executor)]


def _fmt(checks: Sequence[Check]) -> tuple[bool, list[str]]:
    for name, ok, detail in checks:
        print(f"{'PASS' if ok else 'FAIL'} {name}{': ' + detail if detail else ''}")
    return all(ok for _, ok, _ in checks), [n for n, ok, _ in checks if not ok]


# ---------------------------------------------------------------- post: Tier 2 logging
def _event(
    settings: VerificationSettings,
    entry: TaskEntry | None,
    task_id: str,
    stage: int,
    **fields: Any,
) -> dict[str, Any]:
    import uuid

    base: dict[str, Any] = {
        "event_id": str(uuid.uuid4()), "ts_utc": _now(), "project_id": settings.VERIFICATION_PROJECT_ID,
        "task_id": task_id, "task_title": entry.title if entry else task_id,
        "tier": entry.tier if entry else 2, "stage": stage, "mr_class": None,
        "requirement_ids": entry.requirement_ids if entry else [],
        "counterexample": None, "hypothesis_examples_tried": None,
        "hypothesis_shrink_steps": None, "stage_wall_clock_ms": None,
        "mutation_kill_rate": None, "surviving_mutants": None, "vanilla_shadow_missed": None,
        "false_positive_reason": None, "arbiter_resolution": None, "token_cost_usd": None,
        "langfuse_trace_id": None, "notes": None,
    }
    base.update(fields)
    return base


def _log_all(
    settings: VerificationSettings,
    entry: TaskEntry | None,
    task_id: str,
    attempt: int,
    seed: int,
    h: RunHarnessOut | ToolErrorOut,
    m: MutationOut | ToolErrorOut,
    notes_extra: str,
) -> None:
    notes = (f"model_role=BUILDER model={settings.model_for_role('BUILDER')} "
             f"attempt={attempt} seed={seed}{notes_extra}")
    events: list[dict[str, Any]] = []
    if isinstance(h, RunHarnessOut):
        for o in h.oracles:
            if o.outcome == "ERROR":
                print(f"oracle {o.oracle_name}: ERROR (not loggable: no matching outcome)")
                continue
            events.append(_event(
                settings, entry, task_id, 3, oracle_type=o.oracle_type, mr_class=o.mr_class,
                requirement_ids=o.requirement_ids, oracle_name=o.oracle_name,
                outcome="PASSED" if o.outcome == "PASSED" else "CAUGHT_BUG",
                counterexample=o.counterexample,
                hypothesis_examples_tried=o.hypothesis_examples_tried,
                hypothesis_shrink_steps=o.hypothesis_shrink_steps,
                stage_wall_clock_ms=o.wall_clock_ms, notes=notes))
    if isinstance(m, MutationOut):
        events.append(_event(
            settings, entry, task_id, 4, oracle_type="MUTATION_GATE", oracle_name="mutation_gate",
            outcome="PASSED" if m.passed else "CAUGHT_BUG", mutation_kill_rate=m.mutation_kill_rate,
            surviving_mutants=[s.model_dump() for s in m.surviving_mutants], notes=notes))
    for ev in events:
        r = pipeline.log_oracle_event(settings, ev)
        if isinstance(r, ToolErrorOut):
            print(f"log_oracle_event {ev['oracle_name']}: {r.code}: {r.message}")


def _tier2_gate(
    repo: Path, settings: VerificationSettings, entry: TaskEntry | None, task_id: str,
    attempt: int, state: dict[str, Any], base: str, head: str, oos: list[str],
    executor: Executor,
) -> tuple[bool, list[str], str | None]:
    seed = int(state.get("seed", seed_for(task_id, attempt)))
    if not snapshots.ref_exists(repo, snapshots.prefix_ref(task_id)):
        changed = sorted(snapshots.changed_paths(repo, base, head))
        with snapshots.temp_worktree(repo, head) as wt:
            link_node_modules(repo, wt)
            tc = typecheck(wt, _langs(changed), executor)
        if all(ok for _, ok, _ in tc):
            snapshots.set_ref_once(repo, snapshots.prefix_ref(task_id), head)
    secrets = [v.get_secret_value() for v in
               (settings.LANGFUSE_PUBLIC_KEY, settings.LANGFUSE_SECRET_KEY) if v is not None]
    h = pipeline.run_locked_harness(
        repo, task_id, head, attempt=attempt, seed=seed, secret_values=secrets, executor=executor)
    m = pipeline.run_mutation_gate(repo, task_id, base, head, "hardened", seed=seed,
                                   executor=executor)
    note = f" out_of_scope={oos}" if oos else ""
    if isinstance(h, RunHarnessOut) and h.harness_tampered:
        note += " harness_tampered"
    _log_all(settings, entry, task_id, attempt, seed, h, m, note)
    print("NOT YET RUN: Langfuse traces and the vanilla baseline (later tasks)")
    failing: list[str] = []
    reasons: list[str] = []
    if isinstance(h, ToolErrorOut):
        failing.append("run_locked_harness")
        reasons.append(f"run_locked_harness error: {h.message}")
    else:
        failing += [o.oracle_name for o in h.oracles if o.outcome != "PASSED"]
        if h.harness_tampered:
            reasons.append("harness tampered")
        elif not h.passed:
            reasons.append("locked harness failed")
    if isinstance(m, ToolErrorOut):
        failing.append("run_mutation_gate")
        reasons.append(f"run_mutation_gate error: {m.message}")
    elif m.mutants_total == 0:
        failing.append("run_mutation_gate")
        reasons.append("mutation gate generated zero mutants")
    elif not m.passed:
        failing.append("run_mutation_gate")
        reasons.append(f"mutation kill rate {m.mutation_kill_rate} below threshold")
    ok = (isinstance(h, RunHarnessOut) and h.passed and not h.harness_tampered
          and isinstance(m, MutationOut) and m.passed and m.mutants_total > 0)
    return ok, failing, "; ".join(reasons) or None


# ---------------------------------------------------------------- post
def run_post(
    repo: Path,
    payload: hook_payload.HookPayload,
    env: Mapping[str, str],
    executor: Executor = default_executor,
) -> int:
    task_id = payload.task_id
    if task_id is None:
        print("cannot identify task; no Gate_Status_File entry written", file=sys.stderr)
        return 0
    if not _is_gated_id(task_id):
        print(f"task {task_id} has no decimal ID; not gated")
        return 0
    try:
        reg: TierRegistry | None = load_registry(repo / REGISTRY_PATH)
    except StateFileError:
        reg = None
    entry = reg.lookup(task_id) if reg else None
    tier = entry.tier if entry else 2
    tags = entry.tags if entry else []
    if VANILLA in tags:
        print(f"task {task_id} is tagged {VANILLA}; gate status is left unchanged")
        return 0
    state = read_state(repo, task_id)
    attempt = state.get("attempt")
    attempt = attempt if isinstance(attempt, int) and not isinstance(attempt, bool) else 1
    base = snapshots.resolve(repo, snapshots.snap_ref(task_id, attempt, "base"))
    # V-2: head is taken before any post-hook write, so those writes stay out of base..head.
    head = snapshots.take_and_record(repo, task_id, attempt, "head")
    try:
        _write_status(repo, task_id, "FAILED", reason="gate in progress")  # V-5
    except StateFileError as err:
        print(str(err), file=sys.stderr)
        return 0
    try:
        status, failing, reason = _post_gate(
            repo, env, entry, tier, tags, task_id, state, attempt, base, head, executor)
    except Exception as exc:  # noqa: BLE001 - the hook must always record a status
        status, failing, reason = "FAILED", [], f"unexpected {type(exc).__name__}"
        print(f"gate error: {type(exc).__name__}")
    prev = _gate_records(repo / GATE_STATUS_PATH).get(task_id, {})
    pc = prev.get("consecutive_failures", 0)
    cons = (pc if isinstance(pc, int) else 0) + 1 if status == "FAILED" else 0
    final = status
    if status == "FAILED" and tier == 2 and LOCKED not in tags and cons >= ARBITRATION_THRESHOLD:
        final = "ARBITRATING"
        print("third consecutive FAILED: status ARBITRATING; run the Arbiter_Agent step next")
    _write_status(repo, task_id, final, failing=failing, reason=reason, consecutive=cons)
    print(f"task {task_id}: {final}" + (f" ({reason})" if reason else ""))
    return 0


def _post_gate(
    repo: Path, env: Mapping[str, str], entry: TaskEntry | None, tier: int,
    tags: list[str], task_id: str, state: dict[str, Any], attempt: int, base: str | None,
    head: str, executor: Executor,
) -> tuple[str, list[str], str | None]:
    if base is None:
        return "FAILED", [], "no pre-task snapshot (base)"
    paths = sorted(snapshots.changed_paths(repo, base, head))
    locked = LOCKED in tags
    oos = ([p for p in paths if not scope.is_exempt(p) and not p.startswith("tests/properties/")] if locked
           else scope.out_of_scope(paths, tags))
    if oos:
        print("out-of-scope files:")
        for p in oos:
            print(f"  {p}")
    reasons: list[str] = [scope.reason(oos) or ""] if oos else []
    failing: list[str] = []
    if locked:
        target = harness_target(task_id)
        r = pipeline.lock_harness(repo, target)
        if isinstance(r, ToolErrorOut):
            failing.append("lock_harness")
            reasons.append(f"lock_harness({target}): {r.message}")
        else:
            print(f"locked {len(r.harness_files)} harness files for task {target}")
        ok = not failing
    elif tier == 2:
        try:
            settings = load_settings(env)
        except SettingsError as err:
            return "FAILED", [], f"settings: {err}"
        settings.VERIFICATION_LOG_PATH = repo / settings.VERIFICATION_LOG_PATH  # relative to the repo, not cwd
        ok, failing, why = _tier2_gate(
            repo, settings, entry, task_id, attempt, state, base, head, oos, executor)
        if why:
            reasons.append(why)
    else:
        langs = _langs(paths)
        with snapshots.temp_worktree(repo, head) as wt:
            link_node_modules(repo, wt)
            checks = typecheck(wt, langs, executor)
            if tier == 0:
                checks += lint(wt, langs, executor)
                if "ui-layout" in tags:
                    checks += viewport_properties(wt, executor)
            else:
                checks += unit_tests(wt, langs, executor)
        ok, failing = _fmt(checks)
        if not ok:
            reasons.append("checks failed: " + ", ".join(failing))
    passed = ok and not oos
    return ("PASSED" if passed else "FAILED"), failing, "; ".join(r for r in reasons if r) or None


# ---------------------------------------------------------------- CLI
def main(
    argv: Sequence[str] | None = None,
    *,
    stdin_text: str | None = None,
    repo: Path | None = None,
    env: Mapping[str, str] | None = None,
    executor: Executor = default_executor,
) -> int:
    import os

    parser = argparse.ArgumentParser(prog="capme_verification.hook")
    parser.add_argument("mode", choices=["pre", "post", "backfill"])
    args = parser.parse_args(argv)
    root = repo if repo is not None else Path.cwd()
    environment = os.environ if env is None else env
    text = stdin_text if stdin_text is not None else (
        "" if sys.stdin is None or sys.stdin.isatty() else sys.stdin.read())
    payload = hook_payload.parse(text)
    if args.mode == "backfill":
        print("backfill arrives with task 32.2", file=sys.stderr)
        return 2
    if args.mode == "pre":
        try:
            return run_pre(root, payload, environment)
        except Exception as exc:  # noqa: BLE001 - fail closed
            print(f"pre-task hook error: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 2
    try:
        return run_post(root, payload, environment, executor)
    except Exception as exc:  # noqa: BLE001 - post never blocks
        print(f"post-task hook error: {type(exc).__name__}", file=sys.stderr)
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
