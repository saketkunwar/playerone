"""Python Mutation_Gate runner on mutmut 2.5.x (design V-3, V-4, "Mutation_Gate"; Req 24.5, 24.23).

Checks ``head`` out in a temporary worktree (never the user's tree), runs
``mutmut run --use-patch-file <base..head patch> --paths-to-mutate <changed files>`` against the
task's suite, reads ``mutmut junitxml``, and hands the mutants to the shared normaliser, which
keeps only changed lines. A tool crash raises ``MutationToolError`` (the gate is then FAILED).
No LLM calls.
"""
from __future__ import annotations

import difflib
import re
import shlex
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import Literal

from capme_verification import snapshots
from capme_verification.harness import hashes
from capme_verification.harness.runner import (
    PYTEST_PLUGIN,
    CommandResult,
    Executor,
    clean_env,
    default_executor,
    seed_for,
)
from capme_verification.mutation import normalize
from capme_verification.schemas import MutationOut

DEFAULT_TIMEOUT_S = 1800
_TAIL = 2000
_TOKEN = re.compile(r"\w+|[^\w\s]+")


class MutationToolError(RuntimeError):
    """mutmut crashed, timed out, or produced an unreadable report."""


def python_gate_lines(lines: Mapping[str, set[int]]) -> dict[str, set[int]]:
    """Changed lines of Python sources under ``src/``; tests, generated files and conftest excluded."""
    out: dict[str, set[int]] = {}
    for path, nums in lines.items():
        parts = PurePosixPath(path).parts
        if not path.endswith(".py") or not nums or parts[0] != "src":
            continue
        name = parts[-1]
        if (
            "tests" in parts
            or "__pycache__" in parts
            or "generated" in parts
            or name == "conftest.py"
            or name.endswith("_pb2.py")
        ):
            continue
        out[path] = set(nums)
    return out


def suite_dir(task_id: str, suite: Literal["hardened", "vanilla"]) -> str:
    if suite == "hardened":
        return hashes.task_dirs(task_id)["python"]
    return f"verification/vanilla/{task_id}/tests"


PYTEST_EXIT1 = Path(__file__).with_name("pytest_exit1.py")


def runner_command(
    wt: Path, tests: str, suite: Literal["hardened", "vanilla"], seed: int,
    *, profile: str = "capme-gate", extra_plugins: tuple[str, ...] = (),
) -> str:
    """mutmut ``--runner`` string, for both suites.

    pytest runs through ``pytest_exit1.py`` because mutmut 2.5.1 counts any exit code other than
    1 as "tests passed": without it a mutant that breaks an import (pytest exit 2 at collection)
    would be recorded as a survivor. ``-P`` keeps the wrapper's directory off ``sys.path``.
    """
    args = [
        sys.executable, "-P", str(PYTEST_EXIT1),
        "-x", "-q", "-p", "no:cacheprovider", "--rootdir", str(wt),
    ]
    if suite == "hardened":
        args += ["-p", PYTEST_PLUGIN]
        for plugin in extra_plugins:
            args += ["-p", plugin]
        args += [f"--hypothesis-seed={seed}", f"--hypothesis-profile={profile}"]
    args.append(tests)
    return " ".join(shlex.quote(a) for a in args)


def mutmut_run_command(files: list[str], patch: Path, runner: str, tests: str) -> list[str]:
    return [
        sys.executable, "-m", "mutmut", "run", "--CI", "--no-progress",
        "--use-patch-file", str(patch),
        "--paths-to-mutate", ",".join(sorted(files)),
        "--runner", runner,
        "--tests-dir", tests,
    ]


def mutmut_junit_command() -> list[str]:
    return [
        sys.executable, "-m", "mutmut", "junitxml",
        "--suspicious-policy", "failure", "--untested-policy", "failure",
    ]


def operator_from_patch(patch: str) -> str:
    """Short ``old->new`` description of the first token that a mutation diff changes."""
    old = new = None
    for line in patch.splitlines():
        if line.startswith("---") or line.startswith("+++"):
            continue
        if line.startswith("-") and old is None:
            old = line[1:]
        elif line.startswith("+") and new is None:
            new = line[1:]
    if old is None or new is None:
        return "unknown"
    a, b = _TOKEN.findall(old), _TOKEN.findall(new)
    sm = difflib.SequenceMatcher(a=a, b=b, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag != "equal":
            return f"{' '.join(a[i1:i2]) or '∅'}->{' '.join(b[j1:j2]) or '∅'}"[:80]
    return "unknown"


def parse_junit(xml_text: str, wt: Path | None = None) -> list[normalize.RawMutant]:
    """Read ``mutmut junitxml`` output into raw mutants.

    A test case without a child element is a killed mutant. Failures carry the survived or
    suspicious status in ``message``, errors carry ``bad_timeout``, and a skipped child is
    excluded by the normaliser.
    """
    start = xml_text.find("<?xml")
    if start < 0:
        start = xml_text.find("<testsuite")
    if start < 0:
        raise MutationToolError(f"mutmut junitxml produced no XML: {xml_text[-_TAIL:]!r}")
    try:
        root = ET.fromstring(xml_text[start:])
    except ET.ParseError as err:
        raise MutationToolError(f"mutmut junitxml output is not valid XML: {err}") from None
    out: list[normalize.RawMutant] = []
    for case in root.iter("testcase"):
        file = _relative(case.get("file", ""), wt)
        try:
            line = int(case.get("line", ""))
        except ValueError:
            raise MutationToolError(f"mutmut test case without a line number: {case.attrib}") from None
        child = next((c for c in case if c.tag in ("failure", "error", "skipped")), None)
        if child is None:
            status, patch = "ok_killed", ""
        else:
            status = child.get("message") or ("skipped" if child.tag == "skipped" else "bad_survived")
            patch = (child.text or "").strip("\n")
        out.append(normalize.RawMutant("mutmut", file, line, operator_from_patch(patch), status, patch))
    return out


def _relative(file: str, wt: Path | None) -> str:
    if wt is not None and file:
        try:
            return Path(file).resolve().relative_to(wt.resolve()).as_posix()
        except ValueError:
            pass
    return Path(file).as_posix() if file else file


def _tail(res: CommandResult) -> str:
    return (res.stderr or res.stdout)[-_TAIL:]


def run_python_mutation(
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
    """Mutation-test the Python changes of ``base..head`` against the task's ``suite``.

    Returns an empty, not-passed result when no Python source line changed. Raises
    ``MutationToolError`` when mutmut fails or the suite directory is absent in ``head``.
    """
    repo = Path(repo)
    lines = python_gate_lines(snapshots.changed_lines(repo, base, head))
    if not lines:
        return normalize.empty_result()
    tests = suite_dir(task_id, suite)
    patch_text = snapshots._git(
        repo, "diff", "-U0", "--no-renames", "--no-color", base, head, "--", *sorted(lines)
    ).stdout
    with tempfile.TemporaryDirectory(prefix="capme-mut-") as scratch, \
            snapshots.temp_worktree(repo, head) as wt:
        if not (wt / tests).is_dir():
            raise MutationToolError(f"suite directory {tests} does not exist in {head[:12]}")
        files = [f for f in sorted(lines) if (wt / f).is_file()]
        if not files:
            return normalize.empty_result()
        patch = Path(scratch) / "base_head.patch"
        patch.write_text(patch_text, encoding="utf-8")
        the_seed = seed_for(task_id, 1) if seed is None else seed
        env = clean_env({
            "CAPME_SEED": str(the_seed),
            "CAPME_TELEMETRY_PATH": str(Path(scratch) / "telemetry.jsonl"),
            "PYTHONPATH": ":".join(
                p for p in (str(wt / "src"), clean_env({}).get("PYTHONPATH", "")) if p),
        })
        runner = runner_command(wt, tests, suite, the_seed)
        run = executor(mutmut_run_command(files, patch, runner, tests), wt, env, timeout)
        if run.returncode != 0:
            raise MutationToolError(f"mutmut run exited with code {run.returncode}: {_tail(run)}")
        report = executor(mutmut_junit_command(), wt, env, timeout)
        if report.returncode != 0:
            raise MutationToolError(
                f"mutmut junitxml exited with code {report.returncode}: {_tail(report)}")
        raw = parse_junit(report.stdout, wt)
    mutants = normalize.filter_to_lines(normalize.normalize(raw), lines)
    return normalize.summarize(mutants, threshold)
