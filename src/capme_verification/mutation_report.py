"""On-demand sharded mutation report: ``python -m capme_verification.mutation_report <task_id>``.

Mutation testing is not part of the post gate. This command measures the changed lines of
``base..head`` against a suite and reports; it never decides PASSED or FAILED.

Method: count the mutants per changed line (mutmut with a ``true`` runner), balance the lines over
N shards (a line is never split), run every shard in its own copy of the head worktree
(mutmut mutates files in place), each under a hard wall-clock budget, and merge what finished.
Mutants a shard did not reach count as untested. Every child process group is killed when its
budget ends and on Ctrl-C or SIGTERM.

Kill-rate convention: ``killed`` = mutmut ``ok_killed`` + ``bad_timeout`` (a mutant that hangs the
suite). mutmut ``ok_suspicious`` is reported on its own, is NOT counted as killed, and needs a look.
The primary rate is killed / all mutants (untested count against it); the rate over tested mutants
is reported next to it.

Writes only ``verification/mutation_reports/<task_id>/<UTC timestamp>.json`` and one
Verification_Log event. No LLM calls.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from collections import defaultdict
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from capme_verification import snapshots, specs
from capme_verification.config import SettingsError, VerificationSettings, load_settings
from capme_verification.harness.runner import clean_env, seed_for
from capme_verification.log import writer
from capme_verification.mutation import normalize, python_mutmut, sharding
from capme_verification.mutation.group_runner import (
    Cancelled,
    GroupResult,
    Runner,
    cancel_on_signals,
    run_group,
)
from capme_verification.pipeline_config import PipelineConfigError, load_pipeline_config
from capme_verification.schemas import Mutant
from capme_verification.tiers import load_registry

REPORT_DIR = "verification/mutation_reports"
MAX_SHARDS = 7
PROFILES = ("capme-gate", "capme-mut")
COUNT_BUDGET_S = 300
JUNIT_BUDGET_S = 120
PLUGIN_DIR = Path(__file__).with_name("mutation") / "plugins"
CONVENTION = ("killed = ok_killed + bad_timeout; ok_suspicious is not counted as killed "
              "(it needs a look); primary rate = killed / all mutants, untested count against it")

Suite = Literal["hardened", "vanilla"]


class ReportError(Exception):
    """The report cannot be produced (bad refs, no Python changes, mutmut did not start)."""


@dataclass
class ShardOutcome:
    index: int
    lines: dict[str, set[int]]
    expected: int
    raw: list[normalize.RawMutant] = field(default_factory=list)
    wall_s: float = 0.0
    timed_out: bool = False
    returncode: int | None = None
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "shard": self.index, "files": sorted(self.lines),
            "lines": sum(len(v) for v in self.lines.values()), "mutants_expected": self.expected,
            "mutants_reported": len(self.raw), "wall_s": round(self.wall_s, 1),
            "budget_expired": self.timed_out, "returncode": self.returncode, "error": self.error,
        }


@dataclass
class Report:
    task_id: str
    suite: str
    profile: str
    base: str
    head: str
    budget_s: int
    shards: list[ShardOutcome]
    tally: sharding.Tally
    survivors: list[Mutant]
    by_file: dict[str, dict[str, int]]
    wall_s: float
    threshold: float
    generated_utc: str

    @property
    def partial(self) -> bool:
        return self.tally.untested > 0

    @property
    def rate(self) -> float | None:
        return self.tally.kill_rate_all

    def as_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id, "suite": self.suite, "profile": self.profile,
            "base": self.base, "head": self.head, "generated_utc": self.generated_utc,
            "shards_run": len(self.shards), "shard_budget_s": self.budget_s,
            "wall_s": round(self.wall_s, 1), "partial": self.partial,
            "threshold": self.threshold, "convention": CONVENTION,
            "meets_threshold": self.rate is not None and self.rate >= self.threshold,
            "totals": self.tally.as_dict(),
            "shards": [s.as_dict() for s in self.shards],
            "survivors_by_file": self.by_file,
            "survivors": [m.model_dump() for m in self.survivors],
        }


# ---------------------------------------------------------------- refs and config
def newest_snapshot(repo: Path, task_id: str) -> tuple[str, str]:
    """(base, head) commits of the newest attempt ``n`` that has both snapshot refs."""
    prefix = f"{snapshots.REF_ROOT}/snap/{task_id}/"
    out = snapshots._git(repo, "for-each-ref", "--format=%(refname)", prefix).stdout
    attempts: dict[int, set[str]] = defaultdict(set)
    for ref in out.split():
        n_text, _, label = ref.removeprefix(prefix).partition("/")
        if n_text.isdigit() and label in ("base", "head"):
            attempts[int(n_text)].add(label)
    for num in sorted(attempts, reverse=True):
        if attempts[num] == {"base", "head"}:
            base = snapshots.resolve(repo, snapshots.snap_ref(task_id, num, "base"))
            head = snapshots.resolve(repo, snapshots.snap_ref(task_id, num, "head"))
            if base and head:
                return base, head
    raise ReportError(f"no {prefix}<n>/base and head snapshot pair; pass --base and --head")


def default_shards() -> int:
    return max(1, min(MAX_SHARDS, (os.cpu_count() or 2) - 1))


# ---------------------------------------------------------------- running
def _xml_part(text: str) -> str:
    end = text.rfind("</testsuite")
    if end >= 0:
        close = text.find(">", end)
        if close >= 0:
            return text[: close + 1]
    return text


def _env(tree: Path, scratch: Path, seed: int, examples: int | None) -> dict[str, str]:
    base = clean_env({}).get("PYTHONPATH", "")
    extra = {
        "CAPME_SEED": str(seed),
        "CAPME_TELEMETRY_PATH": str(scratch / "telemetry.jsonl"),
        # tree/src first (the code under test), the plugin directory last (only fills gaps).
        "PYTHONPATH": ":".join(p for p in (str(tree / "src"), base, str(PLUGIN_DIR)) if p),
    }
    if examples is not None:
        extra["CAPME_MUT_EXAMPLES"] = str(examples)
    return clean_env(extra)


def _junit(runner: Runner, tree: Path, env: dict[str, str], log: Path) -> list[normalize.RawMutant]:
    res = runner(python_mutmut.mutmut_junit_command(), tree, env, JUNIT_BUDGET_S, log)
    if res.returncode != 0:
        raise ReportError(f"mutmut junitxml exited with code {res.returncode}: {res.output[-500:]}")
    try:
        return python_mutmut.parse_junit(_xml_part(res.output), tree)
    except python_mutmut.MutationToolError as err:
        raise ReportError(str(err)) from None


def _count(
    runner: Runner, pristine: Path, scratch: Path, files: list[str],
    lines: Mapping[str, set[int]], tests: str, env: dict[str, str],
) -> dict[tuple[str, int], int]:
    tree = scratch / "count"
    sharding.copy_tree(pristine, tree)
    patch = scratch / "count.patch"
    patch.write_text(sharding.synthetic_patch(lines, pristine), encoding="utf-8")
    cmd = python_mutmut.mutmut_run_command(files, patch, "true", tests)
    res = runner(cmd, tree, env, COUNT_BUDGET_S, scratch / "count.log")
    if res.returncode != 0 or res.timed_out:
        raise ReportError(f"counting mutants failed (exit {res.returncode}): {res.output[-500:]}")
    return sharding.count_by_line(_junit(runner, tree, env, scratch / "count_junit.log"), lines)


def _run_shard(
    runner: Runner, pristine: Path, scratch: Path, shard: ShardOutcome, tests: str,
    suite: Suite, profile: str, seed: int, examples: int | None, budget_s: int,
) -> None:
    i = shard.index
    tree = scratch / f"shard{i}"
    files = sorted(shard.lines)
    sharding.copy_tree(pristine, tree)
    patch = scratch / f"shard{i}.patch"
    patch.write_text(sharding.synthetic_patch(shard.lines, pristine), encoding="utf-8")
    env = _env(tree, scratch / f"shard{i}.env", seed, examples)
    (scratch / f"shard{i}.env").mkdir(exist_ok=True)
    runner_cmd = python_mutmut.runner_command(
        tree, tests, suite, seed, profile=profile,
        extra_plugins=("capme_mut_profile",) if profile == "capme-mut" else ())
    cmd = python_mutmut.mutmut_run_command(files, patch, runner_cmd, tests)
    res = runner(cmd, tree, env, budget_s, scratch / f"shard{i}.log")
    shard.wall_s, shard.timed_out, shard.returncode = res.wall_s, res.timed_out, res.returncode
    if res.returncode != 0 and not res.timed_out:
        shard.error = f"mutmut run exited with code {res.returncode}: {res.output[-300:]}"
    sharding.restore_sources(pristine, tree, files)  # a killed run can leave a mutated file
    try:
        shard.raw = sharding.on_changed_lines(
            _junit(runner, tree, env, scratch / f"shard{i}_junit.log"), shard.lines)
    except ReportError as err:
        shard.error = shard.error or str(err)


def run_report(
    repo: Path, task_id: str, base: str, head: str, suite: Suite = "hardened", *,
    shards: int, budget_s: int, profile: str = "capme-gate", examples: int | None = None,
    threshold: float = normalize.MUTATION_KILL_THRESHOLD, runner: Runner = run_group,
) -> Report:
    started = datetime.now(UTC)
    lines = python_mutmut.python_gate_lines(snapshots.changed_lines(repo, base, head))
    if not lines:
        raise ReportError("no changed Python source lines under src/ in base..head")
    tests = python_mutmut.suite_dir(task_id, suite)
    seed = seed_for(task_id, 1)
    t0 = datetime.now(UTC)
    with tempfile.TemporaryDirectory(prefix="capme-mutrep-") as scratch_s, \
            snapshots.temp_worktree(repo, head) as pristine:
        scratch = Path(scratch_s)
        if not (pristine / tests).is_dir():
            raise ReportError(f"suite directory {tests} does not exist in {head[:12]}")
        lines = {f: n for f, n in lines.items() if (pristine / f).is_file()}
        if not lines:
            raise ReportError("changed Python files do not exist in head")
        files = sorted(lines)
        weights = _count(runner, pristine, scratch, files, lines, tests,
                         _env(pristine, scratch, seed, examples))
        total = sum(weights.values())
        if total == 0:
            raise ReportError("mutmut found no mutants on the changed lines")
        outcomes = [
            ShardOutcome(i, ls, sum(weights[(f, n)] for f, ns in ls.items() for n in ns))
            for i, ls in enumerate(sharding.split_lines(weights, shards))
        ]
        with ThreadPoolExecutor(max_workers=len(outcomes)) as ex:
            futures = [
                ex.submit(_run_shard, runner, pristine, scratch, o, tests, suite, profile, seed,
                          examples, budget_s)
                for o in outcomes
            ]
            try:
                for f in futures:
                    f.result()
            except BaseException:
                ex.shutdown(wait=True, cancel_futures=True)
                raise
    raw = [r for o in outcomes for r in o.raw]
    mutants = normalize.filter_to_lines(normalize.normalize(raw), lines)
    survivors = [m for m in normalize.summarize(mutants, threshold).surviving_mutants
                 if m.status == "SURVIVED"]
    by_file: dict[str, dict[str, int]] = {}
    for r in raw:
        if r.status in (sharding.SURVIVED, sharding.SUSPICIOUS):
            slot = by_file.setdefault(r.file, {"survived": 0, "suspicious": 0})
            slot["survived" if r.status == sharding.SURVIVED else "suspicious"] += 1
    return Report(
        task_id=task_id, suite=suite, profile=profile, base=base, head=head, budget_s=budget_s,
        shards=outcomes, tally=sharding.tally(raw, total), survivors=survivors, by_file=by_file,
        wall_s=(datetime.now(UTC) - t0).total_seconds(), threshold=threshold,
        generated_utc=started.strftime("%Y-%m-%dT%H:%M:%SZ"),
    )


# ---------------------------------------------------------------- output
def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{x:.3f}"


def render(rep: Report) -> str:
    t = rep.tally
    out = [
        f"Mutation REPORT (not a gate): task {rep.task_id}, suite {rep.suite}, profile {rep.profile}",
        f"base {rep.base[:12]}  head {rep.head[:12]}  shards {len(rep.shards)}  "
        f"budget {rep.budget_s}s per shard  wall {rep.wall_s:.0f}s",
        "",
        f"mutants total      {t.total}",
        f"  tested           {t.tested}",
        f"  killed           {t.killed}  (ok_killed {t.killed - t.timeouts} + timeouts {t.timeouts})",
        f"  timeouts         {t.timeouts}  (bad_timeout, counted as killed)",
        f"  survived         {t.survived}",
        f"  suspicious       {t.suspicious}  (ok_suspicious, NOT counted as killed; needs a look)",
        f"  untested         {t.untested}" + ("  (PARTIAL result)" if rep.partial else ""),
        f"kill rate, all mutants     {_pct(t.kill_rate_all)}   (primary; threshold {rep.threshold})",
        f"kill rate, tested only     {_pct(t.kill_rate_tested)}",
        f"  with timeouts not killed: all {_pct(t.kill_rate_all_timeouts_not_killed)}, "
        f"tested {_pct(t.kill_rate_tested_timeouts_not_killed)}",
        f"convention: {CONVENTION}",
        "",
        "shard  wall_s  expected  reported  budget  exit  notes",
    ]
    for s in rep.shards:
        note = (s.error or "")[:80].replace("\n", " ")
        out.append(f"{s.index:>5}  {s.wall_s:>6.1f}  {s.expected:>8}  {len(s.raw):>8}  "
                   f"{'EXPIRED' if s.timed_out else 'ok':>7}  {s.returncode!s:>4}  {note}".rstrip())
    out += ["", "survivors by file (survived / suspicious):"]
    out += [f"  {f}: {c['survived']} / {c['suspicious']}" for f, c in sorted(rep.by_file.items())]
    if not rep.by_file:
        out.append("  none")
    return "\n".join(out)


def write_json(repo: Path, rep: Report) -> Path:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = repo / REPORT_DIR / rep.task_id / f"{stamp}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rep.as_dict(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def log_event(repo: Path, settings: VerificationSettings, rep: Report) -> str | None:
    """Append one MUTATION_GATE event. Returns an error text, or None on success."""
    from capme_verification import hook  # late: hook imports a lot

    try:
        spec, bare = specs.split_ref(rep.task_id)
        entry = load_registry(repo / hook.REGISTRY_PATH, spec).lookup(bare)
    except Exception:  # noqa: BLE001 - a missing registry only costs the title
        entry = None
    t = rep.tally
    notes = (f"mutation=REPORT_ONLY partial={str(rep.partial).lower()} tested={t.tested}/{t.total} "
             f"shards={len(rep.shards)} budget_s={rep.budget_s} suite={rep.suite} "
             f"profile={rep.profile} timeouts={t.timeouts} suspicious={t.suspicious} "
             f"untested={t.untested} kill_rate_tested={_pct(t.kill_rate_tested)} "
             f"base={rep.base[:12]} head={rep.head[:12]}")
    ev = hook._event(
        settings, entry, rep.task_id, 4, oracle_type="MUTATION_GATE", oracle_name="mutation_gate",
        outcome="PASSED" if rep.rate is not None and rep.rate >= rep.threshold else "CAUGHT_BUG",
        mutation_kill_rate=rep.rate, surviving_mutants=[m.model_dump() for m in rep.survivors],
        stage_wall_clock_ms=int(rep.wall_s * 1000), notes=notes)
    res = writer.VerificationLogWriter(settings).append(ev)
    return f"{res.code}: {res.message}" if isinstance(res, writer.ToolError) else None


# ---------------------------------------------------------------- CLI
def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m capme_verification.mutation_report",
        description="Sharded mutation report for one task. Not a gate.")
    p.add_argument("task_id")
    p.add_argument("--suite", choices=["hardened", "vanilla"], default="hardened")
    p.add_argument("--base", help="base commit (default: newest refs/capme/snap/<task>/<n>/base)")
    p.add_argument("--head", help="head commit (default: newest refs/capme/snap/<task>/<n>/head)")
    p.add_argument("--shards", type=int, help="parallel shards (default: pipeline.toml "
                   "mutation_shards, else min(7, cpus-1))")
    p.add_argument("--budget-s", type=int, help="wall-clock budget per shard (default: pipeline.toml "
                   "mutation_shard_budget_s, else 480)")
    p.add_argument("--profile", choices=PROFILES, default="capme-gate",
                   help="Hypothesis profile of the hardened suite; capme-mut caps examples per test")
    p.add_argument("--examples", type=int, help="max examples per test for --profile capme-mut")
    p.add_argument("--no-log", action="store_true", help="do not append a Verification_Log event")
    return p


def main(
    argv: Sequence[str] | None = None, *, repo: Path | None = None,
    env: Mapping[str, str] | None = None, runner: Runner = run_group,
) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if (args.shards is not None and args.shards < 1) or (args.budget_s is not None and args.budget_s < 1):
        parser.error("--shards and --budget-s must be at least 1")
    root = (repo if repo is not None else Path.cwd()).resolve()
    environment = os.environ if env is None else env
    try:
        cfg = load_pipeline_config(root)
        settings: VerificationSettings | None = None
        if not args.no_log:
            settings = load_settings(environment)
            settings.VERIFICATION_LOG_PATH = root / settings.VERIFICATION_LOG_PATH
        base, head = args.base, args.head
        if base is None or head is None:
            snap_base, snap_head = newest_snapshot(root, args.task_id)
            base, head = base or snap_base, head or snap_head
        if base.startswith("-") or head.startswith("-"):
            raise ReportError("--base and --head must be commit names, not options")
        full_base, full_head = snapshots.resolve(root, base), snapshots.resolve(root, head)
        if full_base is None or full_head is None:
            raise ReportError(f"cannot resolve {base if full_base is None else head} to a commit")
        base, head = full_base, full_head
        shards = args.shards or cfg.mutation_shards or default_shards()
        budget = args.budget_s or cfg.mutation_shard_budget_s
        with cancel_on_signals():
            rep = run_report(
                root, args.task_id, base, head, args.suite, shards=shards, budget_s=budget,
                profile=args.profile, examples=args.examples, threshold=cfg.mutation_threshold,
                runner=runner)
    except Cancelled:
        print("cancelled; all mutation processes were stopped", file=sys.stderr)
        return 130
    except (ReportError, PipelineConfigError, SettingsError, snapshots.GitError, OSError) as err:
        print(f"mutation_report: {err}", file=sys.stderr)
        return 2
    print(render(rep))
    print(f"report: {write_json(root, rep).relative_to(root)}")
    if rep.tally.tested == 0:
        print("nothing was tested; no Verification_Log event written", file=sys.stderr)
        return 1
    if settings is not None:
        err_text = log_event(root, settings, rep)
        print(f"log_oracle_event failed: {err_text}" if err_text else "logged one MUTATION_GATE event")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
