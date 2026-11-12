"""``run_locked_harness`` (design "Locked harness run and Hypothesis_Telemetry"; Req 24.4, 25.9).

Checks the commit out in a temporary worktree, re-checks the hash lock, runs the pytest,
vitest and Kotest harnesses with the recorded seed, and reads telemetry and JUnit into
``OracleResult``s. A tampered harness still runs, but ``passed`` is then false. No LLM calls.

Deviations from the design text, both forced by the tooling:
  * ``-p capme_verification.pytest_capme`` registers the Hypothesis profiles and writes telemetry.
    A locked ``conftest.py`` (shared helper), when present, takes over telemetry from it.
  * A task ID such as ``2.4`` becomes ``2_4`` in a Kotlin ``--tests`` filter, because a dot would
    be read as a package separator.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

from capme.security.redact import MARKER, SECRET_PATTERNS
from capme_verification import snapshots
from capme_verification.gate_status import StateFileError, read_json
from capme_verification.harness import hashes, telemetry
from capme_verification.schemas import Language, OracleResult, RunHarnessOut

STRIPPED_ENV_PREFIXES: tuple[str, ...] = ("LANGFUSE_", "VERIFICATION_")
STRIPPED_ENV_NAMES: frozenset[str] = frozenset({"ANTHROPIC_API_KEY"})
DEFAULT_TIMEOUT_S = 1800
_TAIL = 2000
# Registers the Hypothesis profiles before pytest parses --hypothesis-profile; writes telemetry.
PYTEST_PLUGIN = "capme_verification.pytest_capme"

TEMPLATES: dict[str, str] = {
    "tests/properties/python/conftest.py": "conftest.py.tmpl",
    "tests/properties/desktop/_telemetry.ts": "_telemetry.ts.tmpl",
    "tests/properties/android/CapmeProp.kt": "CapmeProp.kt.tmpl",
}


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: str
    stderr: str


Executor = Callable[[list[str], Path, dict[str, str], int], CommandResult]


def default_executor(cmd: list[str], cwd: Path, env: dict[str, str], timeout: int) -> CommandResult:
    try:
        proc = subprocess.run(
            cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout,
            encoding="utf-8", errors="replace",
        )
    except FileNotFoundError as err:
        return CommandResult(127, "", f"command not found: {err.filename}")
    except subprocess.TimeoutExpired:
        return CommandResult(124, "", f"timed out after {timeout}s")
    return CommandResult(proc.returncode, proc.stdout, proc.stderr)


# ---------------------------------------------------------------- shared helpers


def template_text(repo_path: str) -> str:
    """Text of the shared locked helper that belongs at ``repo_path``."""
    name = TEMPLATES[repo_path]
    return (resources.files("capme_verification.harness") / "templates" / name).read_text("utf-8")


def install_shared_helpers(root: Path) -> list[str]:
    """Write each shared helper that is absent under ``root``. Never overwrites. Returns paths written.

    Called by the pipeline (not by the Builder) when it writes a harness.
    """
    written: list[str] = []
    for rel in hashes.SHARED_FILES:
        target = Path(root) / rel
        if target.exists():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(template_text(rel), encoding="utf-8")
        written.append(rel)
    return written


# ---------------------------------------------------------------- state


def seed_for(task_id: str, attempt: int) -> int:
    digest = hashlib.sha256(f"{task_id}:{attempt}".encode()).digest()
    return int.from_bytes(digest[:4], "big") % (2**31)


def _task_state(root: Path, task_id: str) -> tuple[int, int | None]:
    try:
        data = read_json(root / "verification" / "task_state" / f"{task_id}.json")
    except (FileNotFoundError, StateFileError):
        return 1, None
    if not isinstance(data, dict):
        return 1, None
    attempt = data.get("attempt")
    seed = data.get("seed")
    a = attempt if isinstance(attempt, int) and not isinstance(attempt, bool) and attempt > 0 else 1
    s: int | None = None
    if isinstance(seed, int) and not isinstance(seed, bool):
        s = seed
    elif isinstance(seed, str) and seed.strip().isdigit():
        s = int(seed.strip())
    return a, s


def clean_env(extra: dict[str, str]) -> dict[str, str]:
    env = {
        k: v for k, v in os.environ.items()
        if k not in STRIPPED_ENV_NAMES and not k.startswith(STRIPPED_ENV_PREFIXES)
    }
    env["PYTHONDONTWRITEBYTECODE"] = "1"  # no __pycache__ in the harness or worktrees
    env.update(extra)
    return env


# ---------------------------------------------------------------- commands


def command_for(
    language: Language, wt: Path, task_id: str, seed: int, junit: Path
) -> tuple[list[str], Path]:
    """Command line and working directory for one language (design step 3)."""
    d = wt / hashes.task_dirs(task_id)[language]
    if language == "python":
        return ([
            sys.executable, "-m", "pytest", str(d), "-p", "no:cacheprovider",
            "-p", PYTEST_PLUGIN, "--rootdir", str(wt), f"--hypothesis-seed={seed}", "--hypothesis-profile=capme-gate",
            f"--junitxml={junit}", "-q",
        ], wt)
    if language == "typescript":
        # Positional filter relative to the root; the trailing "/" keeps 16.4 from matching 16.40.
        flt = hashes.task_dirs(task_id)[language].rstrip("/") + "/"
        return ([
            "npx", "--no-install", "vitest", "run", flt,
            "--reporter=junit", f"--outputFile={junit}",
        ], wt / "src" / "desktop")
    safe = task_id.rsplit("/", 1)[-1].replace(".", "_")
    return ([
        "./gradlew", ":app:testDebugUnitTest", "--tests", f"capme.properties.{safe}.*",
        f"-Pcapme.seed={seed}",
    ], wt / "src" / "android")


def _junit_cases(language: Language, wt: Path, junit: Path) -> list[telemetry.JunitCase]:
    if language != "kotlin":
        return telemetry.read_junit(junit)
    out: list[telemetry.JunitCase] = []
    results = wt / "src" / "android" / "app" / "build" / "test-results" / "testDebugUnitTest"
    for p in sorted(results.glob("*.xml")) if results.is_dir() else []:
        out.extend(telemetry.read_junit(p))
    return out


def write_redact_json(path: Path, secret_values: Iterable[str]) -> None:
    path.write_text(json.dumps({
        "marker": MARKER,
        "secret_values": sorted({v for v in secret_values if v}),
        "secret_patterns": [p.pattern for p in SECRET_PATTERNS],
    }), encoding="utf-8")


def _tail(text: str) -> str:
    return text[-_TAIL:]


# ---------------------------------------------------------------- main entry


def run_locked_harness(
    repo: Path,
    task_id: str,
    commit: str | None = None,
    *,
    attempt: int | None = None,
    seed: int | None = None,
    secret_values: Iterable[str] = (),
    executor: Executor = default_executor,
    timeout: int = DEFAULT_TIMEOUT_S,
) -> RunHarnessOut:
    """Run the locked harness for ``task_id`` at ``commit`` (default: a snapshot of the tree)."""
    repo = Path(repo)
    secrets = tuple(secret_values)
    state_attempt, state_seed = _task_state(repo, task_id)
    attempt = attempt if attempt is not None else state_attempt
    seed = seed if seed is not None else (
        state_seed if state_seed is not None else seed_for(task_id, attempt)
    )
    commit = commit or snapshots.take(repo, f"{task_id}/{attempt}/run")

    runs = repo / "verification" / "runs" / task_id / str(attempt)
    runs.mkdir(parents=True, exist_ok=True)
    telemetry_path = runs / "telemetry.jsonl"
    telemetry_path.unlink(missing_ok=True)
    redact_path = runs / "redact.json"
    ir = telemetry.read_ir(repo / hashes.ir_path_of(task_id))

    oracles: list[OracleResult] = []
    tampered = False
    try:
        recorded = hashes.read_hashes(repo)
    except StateFileError:
        recorded = {}
    write_redact_json(redact_path, secrets)
    try:
        with snapshots.temp_worktree(repo, commit) as wt:
            problems = hashes.verify_hashes(wt, task_id, recorded)
            tampered = bool(problems)
            languages: list[Language] = [
                lang for lang, rel in hashes.task_dirs(task_id).items() if (wt / rel).is_dir()
            ]
            if tampered:
                oracles.append(telemetry.error_result(
                    languages[0] if languages else "python", "harness_tampered",
                    "; ".join(problems), secrets))
            if not languages:
                oracles.append(telemetry.error_result(
                    "python", "no_harness", f"no harness directory for task {task_id}", secrets))
            _link_node_modules(repo, wt)
            for lang in languages:
                junit = runs / f"junit-{lang}.xml"
                junit.unlink(missing_ok=True)
                cmd, cwd = command_for(lang, wt, task_id, seed, junit)
                env = clean_env({
                    "CAPME_SEED": str(seed),
                    "CAPME_TELEMETRY_PATH": str(telemetry_path),
                    "CAPME_REDACT_JSON": str(redact_path),
                    "PYTHONPATH": os.pathsep.join(
                        p for p in (str(wt / "src"), os.environ.get("PYTHONPATH", "")) if p),
                })
                cwd.mkdir(parents=True, exist_ok=True)
                res = executor(cmd, cwd, env, timeout)
                found = telemetry.build_results(
                    lang, telemetry.read_telemetry(telemetry_path, lang),
                    _junit_cases(lang, wt, junit), ir, secrets)
                bad = any(r.outcome != "PASSED" for r in found)
                if res.returncode != 0 and not bad:
                    found.append(telemetry.error_result(
                        lang, f"{lang}.runner",
                        f"runner exited with code {res.returncode}: "
                        f"{_tail(res.stderr or res.stdout)}", secrets))
                elif res.returncode == 0 and not found:
                    found.append(telemetry.error_result(
                        lang, f"{lang}.runner", "the harness produced no oracle results", secrets))
                oracles.extend(found)
    finally:
        redact_path.unlink(missing_ok=True)
    passed = bool(oracles) and not tampered and all(o.outcome == "PASSED" for o in oracles)
    return RunHarnessOut(passed=passed, harness_tampered=tampered, oracles=oracles)


def _link_node_modules(repo: Path, wt: Path) -> None:
    """Make the repo's installed node_modules visible in the worktree (ignored by git)."""
    src = repo / "src" / "desktop" / "node_modules"
    dst = wt / "src" / "desktop" / "node_modules"
    if src.is_dir() and dst.parent.is_dir() and not dst.exists():
        try:
            dst.symlink_to(src, target_is_directory=True)
        except OSError:
            pass
