"""TypeScript Mutation_Gate runner on Stryker (design V-3, V-4, "Mutation_Gate"; Req 24.5, 24.23).

Checks ``head`` out in a temporary worktree (never the user's tree), links the Desktop_Client
``node_modules`` into it, writes a small vitest config that narrows the test scope to the task's
harness directory (``vitest --dir`` does not work with this repo's repo-root test root, and
Stryker has no positional filter), runs ``npx --no-install stryker run`` from ``src/desktop``
on the changed files only, reads the Stryker JSON report and hands the mutants to the shared
normaliser, which keeps only changed lines. A tool crash raises ``MutationToolError``.
No LLM calls.
"""
from __future__ import annotations

import json
import tempfile
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from capme_verification import snapshots
from capme_verification.harness import hashes
from capme_verification.harness.runner import (
    CommandResult,
    Executor,
    clean_env,
    default_executor,
)
from capme_verification.mutation import normalize
from capme_verification.mutation.python_mutmut import MutationToolError
from capme_verification.schemas import MutationOut

DEFAULT_TIMEOUT_S = 1800
DESKTOP = "src/desktop"
VITEST_CONFIG = "vitest.capme-mut.config.ts"
REPORT = "reports/mutation/capme-mutation.json"
_TAIL = 2000
_TS_SUFFIXES = (".ts", ".tsx")


def ts_gate_lines(lines: Mapping[str, set[int]]) -> dict[str, set[int]]:
    """Changed lines of TypeScript sources under ``src/desktop/src``; tests, typings and the entry point excluded."""
    out: dict[str, set[int]] = {}
    for path, nums in lines.items():
        parts = PurePosixPath(path).parts
        if not path.endswith(_TS_SUFFIXES) or not nums or parts[:3] != ("src", "desktop", "src"):
            continue
        name = parts[-1]
        if (
            "node_modules" in parts
            or "tests" in parts
            or "__tests__" in parts
            or name.endswith(".d.ts")
            or ".test." in name
            or ".spec." in name
            or path == f"{DESKTOP}/src/main.tsx"
        ):
            continue
        out[path] = set(nums)
    return out


def suite_filter(task_id: str, suite: Literal["hardened", "vanilla"]) -> str:
    """Repo-relative glob (inside vitest's repo-root) of the task's TypeScript tests."""
    if suite != "hardened":
        raise MutationToolError(
            "the TypeScript Mutation_Gate supports only the hardened suite: the vitest include "
            "list does not cover verification/vanilla")
    d = hashes.task_dirs(task_id)["typescript"].rstrip("/")
    return f"{d}/**/*.{{test,spec}}.{{ts,tsx}}"


def vitest_config_text(include_glob: str) -> str:
    """Vitest config for the run: the repo's config with ``test.include`` replaced."""
    return (
        'import base from "./vite.config";\n'
        "export default {\n"
        "  ...base,\n"
        f"  test: {{ ...base.test, include: [{json.dumps(include_glob)}] }},\n"
        "};\n"
    )


STRYKER_CONFIG = "stryker.capme-mut.config.json"


def stryker_config(base: Mapping[str, Any], files: list[str], vitest_config: str = VITEST_CONFIG) -> dict[str, Any]:
    """Per-run Stryker config. The Stryker CLI rejects dotted plugin options such as ``--vitest.configFile``,
    so everything goes in a file derived from ``src/desktop/stryker.config.json``. ``files`` are relative to it."""
    cfg = dict(base)
    cfg.update({
        "mutate": sorted(files),
        "reporters": ["json"],
        "jsonReporter": {"fileName": REPORT},
        "vitest": {"configFile": vitest_config},
        "incremental": False,
        # The run happens in a throwaway worktree; the sandbox copy of src/desktop would not contain the
        # tests, which live two levels up (vite.config.ts test.root is the repo root).
        "inPlace": True,
    })
    return cfg


def stryker_command(config_file: str = STRYKER_CONFIG) -> list[str]:
    """Command run from ``src/desktop``."""
    return ["npx", "--no-install", "stryker", "run", config_file]


def parse_report(text: str, wt: Path | None = None) -> list[normalize.RawMutant]:
    """Read a Stryker mutation-testing-elements JSON report into raw mutants."""
    try:
        doc: Any = json.loads(text)
    except json.JSONDecodeError as err:
        raise MutationToolError(f"Stryker report is not valid JSON: {err}") from None
    files = doc.get("files") if isinstance(doc, dict) else None
    if not isinstance(files, dict):
        raise MutationToolError("Stryker report has no 'files' object")
    out: list[normalize.RawMutant] = []
    for name, entry in files.items():
        rel = _relative(str(name), wt)
        for m in entry.get("mutants", []) if isinstance(entry, dict) else []:
            try:
                line = int(m["location"]["start"]["line"])
                status = str(m["status"])
            except (KeyError, TypeError, ValueError):
                raise MutationToolError(f"malformed Stryker mutant in {name}: {m!r}") from None
            replacement = m.get("replacement")
            out.append(normalize.RawMutant(
                "stryker", rel, line, str(m.get("mutatorName", "unknown")), status,
                replacement if isinstance(replacement, str) else ""))
    return out


def _relative(file: str, wt: Path | None) -> str:
    p = Path(file)
    if p.is_absolute() and wt is not None:
        try:
            return p.resolve().relative_to(wt.resolve()).as_posix()
        except ValueError:
            return p.as_posix()
    if p.is_absolute():
        return p.as_posix()
    posix = p.as_posix()
    # Stryker keys are relative to its working directory, src/desktop.
    return posix if posix.startswith(f"{DESKTOP}/") else f"{DESKTOP}/{posix}"


def _tail(res: CommandResult) -> str:
    return (res.stderr or res.stdout)[-_TAIL:]


def run_typescript_mutation(
    repo: Path,
    task_id: str,
    base: str,
    head: str,
    suite: Literal["hardened", "vanilla"] = "hardened",
    *,
    threshold: float = normalize.MUTATION_KILL_THRESHOLD,
    seed: int | None = None,
    executor: Executor = default_executor,
    timeout: int = DEFAULT_TIMEOUT_S,
) -> MutationOut:
    """Mutation-test the TypeScript changes of ``base..head`` against the task's ``suite``.

    Returns an empty, not-passed result when no TypeScript source line changed. Raises
    ``MutationToolError`` when Stryker fails or the suite directory is absent in ``head``.
    """
    repo = Path(repo)
    lines = ts_gate_lines(snapshots.changed_lines(repo, base, head))
    if not lines:
        return normalize.empty_result()
    glob = suite_filter(task_id, suite)
    tests = hashes.task_dirs(task_id)["typescript"]
    with snapshots.temp_worktree(repo, head) as wt:
        if not (wt / tests).is_dir():
            raise MutationToolError(f"suite directory {tests} does not exist in {head[:12]}")
        files = [f for f in sorted(lines) if (wt / f).is_file()]
        if not files:
            return normalize.empty_result()
        desktop = wt / DESKTOP
        modules = repo / DESKTOP / "node_modules"
        if modules.is_dir() and not (desktop / "node_modules").exists():
            (desktop / "node_modules").symlink_to(modules, target_is_directory=True)
        (desktop / VITEST_CONFIG).write_text(vitest_config_text(glob), encoding="utf-8")
        with tempfile.TemporaryDirectory(prefix="capme-mut-ts-") as scratch:
            env = clean_env({
                "CAPME_SEED": str(seed if seed is not None else 0),
                "CAPME_TELEMETRY_PATH": str(Path(scratch) / "telemetry.jsonl"),
            })
            rel = [f[len(DESKTOP) + 1:] for f in files]
            base_file = desktop / "stryker.config.json"
            base_cfg = json.loads(base_file.read_text(encoding="utf-8")) if base_file.is_file() else {}
            (desktop / STRYKER_CONFIG).write_text(json.dumps(stryker_config(base_cfg, rel)), encoding="utf-8")
            run = executor(stryker_command(), desktop, env, timeout)
            if run.returncode != 0:
                raise MutationToolError(f"stryker exited with code {run.returncode}: {_tail(run)}")
            report = desktop / REPORT
            if not report.is_file():
                raise MutationToolError(f"stryker wrote no report at {REPORT}: {_tail(run)}")
            raw = parse_report(report.read_text(encoding="utf-8"), wt)
    mutants = normalize.filter_to_lines(normalize.normalize(raw), lines)
    return normalize.summarize(mutants, threshold)
