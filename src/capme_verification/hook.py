"""Task hook CLI: ``python -m capme_verification.hook pre|post|backfill`` (design "Hook files",
"PreTaskExec flow", "PostTaskExec flow"; Req 24.11 to 24.26, 24.34, 24.37, 24.39).

Exit codes: ``pre`` exits 2 to block (fail closed on any unexpected error); ``post`` always exits
0 and records PASSED or FAILED in the Gate_Status_File (V-5: FAILED is written before the gate
starts). Neither mode makes an LLM call.

``post`` returns within seconds: after taking the head snapshot and writing the pessimistic FAILED
("gate in progress") it starts a detached ``post-worker`` process that runs the gate and writes
the final status (Kiro kills a command hook after about 60 s). ``CAPME_POST_SYNC=1`` or a custom
``executor`` runs the gate in-process instead. The worker's marker is
``verification/task_state/<id>.worker.json``; its log is ``verification/runs/<id>/post_<n>.log``.

Dispatch (task 2.6): tasks without a decimal ID are not gated; ``vanilla-tests`` tasks leave the
gate status unchanged; ``locked-tests`` tasks run ``lock_harness`` for the task they write the
harness for (the next sibling, ``N.k`` -> ``N.k+1``).
The Tier 2 gate does not run mutation testing: PASSED means the locked harness passed, was not
tampered with, and touched no out-of-scope file. ``python -m capme_verification.mutation_report``
produces the mutation report on demand.
Stage 0, the red-state check and Langfuse/vanilla stages arrive in later tasks and are reported
as NOT YET RUN in the output.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from capme_verification import hook_payload, pipeline, scope, snapshots, specs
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
from capme_verification.pipeline_config import PipelineConfigError, load_pipeline_config
from capme_verification.schemas import RunHarnessOut, ToolErrorOut
from capme_verification.tiers import (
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
GATE_IN_PROGRESS = "gate in progress"
SYNC_ENV = "CAPME_POST_SYNC"


# ---------------------------------------------------------------- helpers
def _now() -> str:
    return datetime.now(UTC).isoformat()


def _numeric(task_id: str) -> tuple[int, ...]:
    return tuple(int(p) for p in specs.split_ref(task_id)[1].split("."))


def _is_gated_id(task_id: str) -> bool:
    return "." in specs.split_ref(task_id)[1]


def _spec_ref(payload: hook_payload.HookPayload) -> tuple[str, str | None]:
    """``(spec, ref)`` of the payload's task. ``ref`` is the bare id for the engine spec and
    ``<spec>/<id>`` otherwise (see ``capme_verification.specs``); None when no task is named."""
    spec = payload.spec or specs.ENGINE
    return spec, (None if payload.task_id is None else specs.ref(spec, payload.task_id))


def harness_target(task_id: str) -> str:
    """Task whose harness a ``locked-tests`` task writes: the next sibling (Notes in tasks.md)."""
    parts = task_id.split(".")
    parts[-1] = str(int(parts[-1]) + 1)
    return ".".join(parts)


def _tasks_md(repo: Path, payload: hook_payload.HookPayload) -> Path:
    p = Path(payload.tasks_file) if payload.tasks_file else specs.tasks_md_path(payload.spec or specs.ENGINE)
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


def _worker_path(repo: Path, task_id: str) -> Path:
    return repo / STATE_DIR / f"{task_id}.worker.json"


def log_path(task_id: str, attempt: int) -> str:
    """Repo-relative log of the background gate worker."""
    return f"verification/runs/{task_id}/post_{attempt}.log"


def _pid_alive(pid: int) -> bool:
    """True when ``pid`` is a live (non-zombie) ``post-worker`` process.

    On Linux ``/proc`` is read to ignore zombies and recycled pids; elsewhere ``kill(pid, 0)``.
    """
    if pid <= 0:
        return False
    proc = Path(f"/proc/{pid}")
    if proc.is_dir():
        try:
            stat = (proc / "stat").read_text()
            cmd = (proc / "cmdline").read_bytes()
        except OSError:
            return False
        return stat.rsplit(")", 1)[-1].split()[:1] != ["Z"] and b"post-worker" in cmd
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def live_worker(repo: Path, task_id: str) -> dict[str, Any] | None:
    """The worker marker of ``task_id`` when its process is alive; None when absent or stale."""
    try:
        data = read_json(_worker_path(repo, task_id))
    except (FileNotFoundError, StateFileError):
        return None
    pid = data.get("pid") if isinstance(data, dict) else None
    if isinstance(pid, int) and not isinstance(pid, bool) and _pid_alive(pid):
        return dict(data)
    return None


def _gate_records(path: Path) -> dict[str, dict[str, Any]]:
    """``{task_ref: record}`` from the Gate_Status_File; ``{}`` when absent.

    A v1 file is migrated to v2 first (Req 24.2). Engine tasks come back under their bare id,
    other specs under ``<spec>/<id>``. Raises ``StateFileError`` when the file exists but is not
    ``{"tasks": {key: object}}``.
    """
    try:
        specs.ensure_v2(path, "gate")
        data = read_json(path)
    except FileNotFoundError:
        return {}
    tasks = data.get("tasks") if isinstance(data, dict) else None
    if not isinstance(tasks, dict) or not all(isinstance(v, dict) for v in tasks.values()):
        raise StateFileError(f"{path} cannot be parsed: expected an object with a 'tasks' mapping")
    return {specs.key_to_ref(str(k)): v for k, v in tasks.items()}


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
    write_json_atomic(
        path, {"version": specs.STATE_VERSION, "tasks": {specs.ref_to_key(k): v for k, v in records.items()}})


# ---------------------------------------------------------------- pre
def _blockers(
    reg: TierRegistry, entry: TaskEntry | None, task_id: str, gs: dict[str, dict[str, Any]]
) -> list[tuple[str, str]]:
    """Earlier Tier 2 tasks of the same spec whose status blocks. ``task_id`` is the bare id;
    the result names blockers by ref."""
    if entry is not None:
        earlier = reg.tasks_before(task_id)
    else:
        key = tuple(int(p) for p in task_id.split("."))
        earlier = [t for t in reg.tasks if tuple(int(p) for p in t.task_id.split(".")) < key]
    out: list[tuple[str, str]] = []
    for t in earlier:
        r = specs.ref(reg.spec, t.task_id)
        s = status_of(gs, r)
        if t.tier == 2 and s in BLOCKING_STATES:
            out.append((r, str(s)))
    return out


def _migrate_state(repo: Path) -> None:
    """First-load migration of the hash file and the registry (Req 24.2). Errors surface later,
    where the file is read and named."""
    for name, kind in (("harness_hashes.json", "hashes"), ("tier_registry.json", "registry")):
        try:
            specs.ensure_v2(repo / "verification" / name, kind)
        except StateFileError:
            pass


def _blocker_message(repo: Path, tid: str, st: str, rec: Mapping[str, Any]) -> str:
    reason = rec.get("reason")
    if not (isinstance(reason, str) and reason.startswith(GATE_IN_PROGRESS)):
        return f"blocked by task {tid}: {st}"
    att = read_state(repo, tid).get("attempt")
    log = log_path(tid, att if isinstance(att, int) and not isinstance(att, bool) else 1)
    if live_worker(repo, tid) is not None:
        return f"blocked by task {tid}: gate still running, see {log}"
    return (f"blocked by task {tid}: {st} ({GATE_IN_PROGRESS}, but no gate worker is running; "
            f"it may have been killed, see {log})")


def run_pre(repo: Path, payload: hook_payload.HookPayload, env: Mapping[str, str]) -> int:
    try:
        load_settings(env)
    except SettingsError as err:
        print(str(err), file=sys.stderr)
        return 2
    spec, task_id = _spec_ref(payload)  # task_id is the ref from here on
    if task_id is None:
        print("cannot identify task", file=sys.stderr)
        return 2
    if not _is_gated_id(task_id):
        print(f"task {task_id} has no decimal ID; not gated")
        return 0
    _migrate_state(repo)
    try:
        reg = load_registry(repo / REGISTRY_PATH, spec)
        gs = _gate_records(repo / GATE_STATUS_PATH)
    except StateFileError as err:
        print(str(err), file=sys.stderr)
        return 2
    bare = specs.split_ref(task_id)[1]
    entry = reg.lookup(bare)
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
    blockers = _blockers(reg, entry, bare, gs)
    if blockers:
        for tid, st in blockers:
            print(_blocker_message(repo, tid, st, gs.get(tid, {})), file=sys.stderr)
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
    note = f" out_of_scope={oos}" if oos else ""
    if isinstance(h, RunHarnessOut) and h.harness_tampered:
        note += " harness_tampered"
    _log_all(settings, entry, task_id, attempt, seed, h, note)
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
    print(f"mutation testing is not part of the gate; run `python -m capme_verification.mutation_report "
          f"{task_id}` for a report (see verification/pipeline.toml)")
    ok = isinstance(h, RunHarnessOut) and h.passed and not h.harness_tampered
    return ok, failing, "; ".join(reasons) or None


# ---------------------------------------------------------------- post
@dataclass(frozen=True)
class PostJob:
    """What the gate needs after the head snapshot: fixed by the hook, so a worker can resume."""

    task_id: str
    attempt: int
    base: str | None
    head: str

    def dumps(self) -> str:
        return json.dumps({"task_id": self.task_id, "attempt": self.attempt,
                           "base": self.base, "head": self.head})

    @staticmethod
    def loads(text: str) -> PostJob:
        d = json.loads(text)
        base = d["base"]
        if not (isinstance(d["task_id"], str) and isinstance(d["attempt"], int)
                and (base is None or isinstance(base, str)) and isinstance(d["head"], str)):
            raise ValueError("bad post job")
        return PostJob(d["task_id"], d["attempt"], base, d["head"])


def _post_begin(
    repo: Path, payload: hook_payload.HookPayload, *, background: bool
) -> PostJob | int:
    """Everything before the gate: take head (V-2), write the pessimistic FAILED (V-5).

    Returns the exit code when there is nothing to gate, else the job.
    """
    spec, task_id = _spec_ref(payload)  # task_id is the ref from here on
    if task_id is None:
        print("cannot identify task; no Gate_Status_File entry written", file=sys.stderr)
        return 0
    if not _is_gated_id(task_id):
        print(f"task {task_id} has no decimal ID; not gated")
        return 0
    _migrate_state(repo)
    try:
        reg: TierRegistry | None = load_registry(repo / REGISTRY_PATH, spec)
    except StateFileError:
        reg = None
    entry = reg.lookup(specs.split_ref(task_id)[1]) if reg else None
    tags = entry.tags if entry else []
    if VANILLA in tags:
        print(f"task {task_id} is tagged {VANILLA}; gate status is left unchanged")
        return 0
    if background:
        worker = live_worker(repo, task_id)
        if worker is not None:
            print(f"task {task_id}: a gate worker is already running (pid {worker['pid']}); "
                  "status left as is")
            return 0
    state = read_state(repo, task_id)
    attempt = state.get("attempt")
    attempt = attempt if isinstance(attempt, int) and not isinstance(attempt, bool) else 1
    base = snapshots.resolve(repo, snapshots.snap_ref(task_id, attempt, "base"))
    # V-2: head is taken before any post-hook write, so those writes stay out of base..head.
    head = snapshots.take_and_record(repo, task_id, attempt, "head")
    reason = GATE_IN_PROGRESS
    if background:
        reason += f" (running in the background, log {log_path(task_id, attempt)})"
    try:
        _write_status(repo, task_id, "FAILED", reason=reason)  # V-5
    except StateFileError as err:
        print(str(err), file=sys.stderr)
        return 0
    return PostJob(task_id, attempt, base, head)


def _post_finish(
    repo: Path, env: Mapping[str, str], job: PostJob, executor: Executor
) -> int:
    """Run the gate for ``job`` and overwrite the pessimistic FAILED with the real status."""
    task_id, attempt = job.task_id, job.attempt
    spec, bare = specs.split_ref(task_id)
    try:
        reg: TierRegistry | None = load_registry(repo / REGISTRY_PATH, spec)
    except StateFileError:
        reg = None
    entry = reg.lookup(bare) if reg else None
    tier = entry.tier if entry else 2
    tags = entry.tags if entry else []
    state = read_state(repo, task_id)
    try:
        status, failing, reason = _post_gate(
            repo, env, entry, tier, tags, task_id, state, attempt, job.base, job.head, executor)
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


def run_post(
    repo: Path,
    payload: hook_payload.HookPayload,
    env: Mapping[str, str],
    executor: Executor = default_executor,
) -> int:
    """Synchronous post hook: the whole gate runs in this process."""
    job = _post_begin(repo, payload, background=False)
    if isinstance(job, int):
        return job
    return _post_finish(repo, env, job, executor)


WORKER_MODE = "post-worker"


def _spawn_worker(repo: Path, env: Mapping[str, str], job: PostJob) -> int | None:
    """Start the detached gate worker; its pid, or None when it could not be started."""
    log = repo / log_path(job.task_id, job.attempt)
    src_dir = str(Path(__file__).resolve().parents[1])
    child_env = dict(env)
    child_env["PYTHONPATH"] = os.pathsep.join(
        [src_dir, *([child_env["PYTHONPATH"]] if child_env.get("PYTHONPATH") else [])])
    cmd = [sys.executable, "-m", "capme_verification.hook", WORKER_MODE, "--job", job.dumps()]
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "ab") as out:
            proc = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
                cmd, cwd=repo.resolve(), env=child_env, stdin=subprocess.DEVNULL,
                stdout=out, stderr=subprocess.STDOUT, close_fds=True, start_new_session=True)
        write_json_atomic(_worker_path(repo, job.task_id),
                          {"pid": proc.pid, "started_utc": _now(), "attempt": job.attempt})
    except OSError as err:
        print(f"could not start the gate worker: {type(err).__name__}")
        return None
    return proc.pid


def run_post_detached(
    repo: Path, payload: hook_payload.HookPayload, env: Mapping[str, str]
) -> int:
    """Post hook that returns at once: the gate runs in a detached ``post-worker`` process.

    Kiro kills a command hook after about 60 s, far less than a Tier 2 gate. The pessimistic
    FAILED stays on disk until the worker overwrites it.
    """
    job = _post_begin(repo, payload, background=True)
    if isinstance(job, int):
        return job
    pid = _spawn_worker(repo, env, job)
    if pid is None:  # fall back to the old behaviour rather than leave no gate at all
        return _post_finish(repo, env, job, default_executor)
    print(f"task {job.task_id}: gate running in the background (pid {pid}); status stays FAILED "
          f"({GATE_IN_PROGRESS}) until it finishes; log {log_path(job.task_id, job.attempt)}")
    return 0


def run_post_worker(repo: Path, env: Mapping[str, str], job: PostJob) -> int:
    print(f"[{_now()}] gate worker start: task {job.task_id} attempt {job.attempt} pid {os.getpid()}",
          flush=True)
    try:
        return _post_finish(repo, env, job, default_executor)
    finally:
        try:
            data = read_json(_worker_path(repo, job.task_id))
            if isinstance(data, dict) and data.get("pid") == os.getpid():
                _worker_path(repo, job.task_id).unlink(missing_ok=True)
        except (FileNotFoundError, StateFileError):
            pass
        print(f"[{_now()}] gate worker end", flush=True)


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
        try:
            load_pipeline_config(repo)
        except PipelineConfigError as err:  # a broken config must not weaken the gate
            return "FAILED", [], str(err)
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
    parser = argparse.ArgumentParser(prog="capme_verification.hook")
    parser.add_argument("mode", choices=["pre", "post", "backfill", WORKER_MODE],
                        metavar="{pre,post,backfill}")
    parser.add_argument("--job", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    root = repo if repo is not None else Path.cwd()
    environment = os.environ if env is None else env
    if args.mode == WORKER_MODE:
        try:
            return run_post_worker(root, environment, PostJob.loads(args.job or ""))
        except Exception as exc:  # noqa: BLE001 - the pessimistic FAILED stays
            print(f"gate worker error: {type(exc).__name__}", file=sys.stderr)
            return 0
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
        # A custom executor cannot cross a process boundary, so it implies the synchronous path.
        if environment.get(SYNC_ENV) == "1" or executor is not default_executor:
            return run_post(root, payload, environment, executor)
        return run_post_detached(root, payload, environment)
    except Exception as exc:  # noqa: BLE001 - post never blocks
        print(f"post-task hook error: {type(exc).__name__}", file=sys.stderr)
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
