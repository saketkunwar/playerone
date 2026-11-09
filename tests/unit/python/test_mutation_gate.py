"""Unit tests for the Python Mutation_Gate and the shared normaliser (task 2.5; Req 24.5, 24.23)."""
from __future__ import annotations

import importlib.util
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from capme_verification.harness import hashes
from capme_verification.harness.runner import CommandResult
from capme_verification.mutation import normalize, python_mutmut
from capme_verification.mutation.normalize import RawMutant
from capme_verification.schemas import Mutant

JUNIT = """<?xml version="1.0" ?>
<testsuites disabled="0" errors="1" failures="2" tests="5">
  <testsuite name="mutmut" tests="5">
    <testcase name="Mutant #1" file="src/a.py" line="3"><system-out>x</system-out></testcase>
    <testcase name="Mutant #2" file="src/a.py" line="4">
      <failure type="failure" message="bad_survived">--- src/a.py
+++ src/a.py
@@ -4 +4 @@
-    return a + b
+    return a - b</failure>
    </testcase>
    <testcase name="Mutant #3" file="src/a.py" line="9"><error type="timeout" message="bad_timeout">d</error></testcase>
    <testcase name="Mutant #4" file="src/a.py" line="4"><failure type="failure" message="ok_suspicious">d</failure></testcase>
    <testcase name="Mutant #5" file="src/a.py" line="5"><failure type="failure" message="untested">d</failure></testcase>
  </testsuite>
</testsuites>
"""


def test_status_mapping_and_exclusions() -> None:
    raw = [
        RawMutant("mutmut", "./src/a.py", 1, "o", "ok_killed"),
        RawMutant("mutmut", "src/a.py", 2, "o", "ok_suspicious"),
        RawMutant("mutmut", "src/a.py", 3, "o", "skipped"),
        RawMutant("mutmut", "src/a.py", 4, "o", "weird"),
        RawMutant("stryker", "src/a.py", 5, "o", "CompileError"),
        RawMutant("pit", "src/a.py", 6, "o", "MEMORY_ERROR"),
    ]
    ms = normalize.normalize(raw)
    assert [(m.file, m.status) for m in ms] == [
        ("src/a.py", "KILLED"),
        ("src/a.py", "SURVIVED"),
        ("src/a.py", "ERROR"),
        ("src/a.py", "KILLED"),
    ]


def _m(line: int, status: str) -> Mutant:
    return Mutant(file="src/a.py", line=line, operator="o", status=status, patch="")  # type: ignore[arg-type]


def test_filter_and_summarize_threshold() -> None:
    ms = [_m(1, "KILLED")] * 17 + [_m(2, "SURVIVED")] * 2 + [_m(3, "NO_COVERAGE"), _m(99, "SURVIVED")]
    kept = normalize.filter_to_lines(ms, {"src/a.py": {1, 2, 3}})
    assert len(kept) == 20
    out = normalize.summarize(kept)
    assert (out.mutants_total, out.killed, out.mutation_kill_rate, out.passed) == (20, 17, 0.85, True)
    assert len(out.surviving_mutants) == 3
    below = normalize.summarize(kept[1:])
    assert below.passed is False


def test_summarize_zero_counted_is_not_passed() -> None:
    out = normalize.summarize([_m(1, "ERROR")])
    assert out.mutation_kill_rate is None and out.mutants_total == 0 and out.passed is False
    assert normalize.empty_result().passed is False


def test_timeout_counts_as_killed() -> None:
    out = normalize.summarize([_m(1, "TIMEOUT"), _m(2, "SURVIVED")])
    assert (out.killed, out.mutants_total) == (1, 2)


def test_gate_lines_scope() -> None:
    lines = {
        "src/capme/x.py": {1},
        "src/capme/generated/y.py": {1},
        "src/capme/conftest.py": {1},
        "tests/unit/python/t.py": {1},
        "src/desktop/a.ts": {1},
        "src/capme/z.py": set(),
    }
    assert set(python_mutmut.python_gate_lines(lines)) == {"src/capme/x.py"}


def test_parse_junit() -> None:
    raw = python_mutmut.parse_junit("noise\n" + JUNIT)
    assert [r.status for r in raw] == [
        "ok_killed", "bad_survived", "bad_timeout", "ok_suspicious", "untested"]
    assert raw[1].operator == "+->-"
    assert raw[0].operator == "unknown"


def test_parse_junit_rejects_garbage() -> None:
    with pytest.raises(python_mutmut.MutationToolError):
        python_mutmut.parse_junit("nothing here")
    with pytest.raises(python_mutmut.MutationToolError):
        python_mutmut.parse_junit("<?xml version='1.0'?><testsuite><oops>")


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


def _repo(
    tmp_path: Path, source: str, test: str, tests_dir: str = "verification/vanilla/9.9/tests"
) -> tuple[Path, str, str]:
    repo = tmp_path / "repo"
    (repo / "src" / "pkg").mkdir(parents=True)
    _git(repo, "init", "-q")
    (repo / "README").write_text("x")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "src" / "pkg" / "__init__.py").write_text("")
    (repo / "src" / "pkg" / "calc.py").write_text(source)
    tdir = repo / tests_dir
    tdir.mkdir(parents=True)
    (tdir / "test_calc.py").write_text(test)
    _git(repo, "add", "-Af")
    _git(repo, "commit", "-qm", "head")
    return repo, base, _git(repo, "rev-parse", "HEAD")


def test_no_python_changes_is_not_passed(tmp_path: Path) -> None:
    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "a.txt").write_text("1")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "a")
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "a.txt").write_text("2")
    _git(repo, "commit", "-qam", "b")
    out = python_mutmut.run_python_mutation(repo, "9.9", base, _git(repo, "rev-parse", "HEAD"), "vanilla")
    assert out.mutants_total == 0 and out.passed is False and out.mutation_kill_rate is None


def test_tool_failure_raises(tmp_path: Path) -> None:
    repo, base, head = _repo(tmp_path, "def f():\n    return 1\n", "def test_f():\n    pass\n")

    def boom(cmd: list[str], cwd: Path, env: dict[str, str], timeout: int) -> CommandResult:
        return CommandResult(1, "", "baseline failed")

    with pytest.raises(python_mutmut.MutationToolError, match="baseline failed"):
        python_mutmut.run_python_mutation(repo, "9.9", base, head, "vanilla", executor=boom)


def test_missing_suite_raises(tmp_path: Path) -> None:
    repo, base, head = _repo(tmp_path, "def f():\n    return 1\n", "def test_f():\n    pass\n")
    with pytest.raises(python_mutmut.MutationToolError, match="does not exist"):
        python_mutmut.run_python_mutation(repo, "9.9", base, head, "hardened")


@pytest.mark.skipif(
    importlib.util.find_spec("mutmut") is None or importlib.util.find_spec("whatthepatch") is None,
    reason="mutmut and whatthepatch are not installed",
)
def test_end_to_end_with_real_mutmut(tmp_path: Path) -> None:
    source = "def add(a, b):\n    return a + b\n"
    test = (
        "from pkg.calc import add\n\n"
        "def test_add():\n    assert add(2, 3) == 5\n    assert add(-1, 1) == 0\n"
    )
    repo, base, head = _repo(tmp_path, source, test)
    out = python_mutmut.run_python_mutation(repo, "9.9", base, head, "vanilla")
    assert out.mutants_total >= 1
    assert out.killed == out.mutants_total
    assert out.passed is True
    assert not (repo / ".mutmut-cache").exists()


# ------------------------------------------------ exit codes seen by mutmut (runner wrapper)
_REAL_MUTMUT = pytest.mark.skipif(
    importlib.util.find_spec("mutmut") is None or importlib.util.find_spec("whatthepatch") is None,
    reason="mutmut and whatthepatch are not installed",
)
_SUITES = {
    "vanilla": "verification/vanilla/9.9/tests",
    "hardened": hashes.task_dirs("9.9")["python"],
}


def _pytest_exit(tmp_path: Path, test_source: str, *, wrapped: bool, extra: tuple[str, ...] = ()) -> int:
    (tmp_path / "test_x.py").write_text(test_source)
    head = [sys.executable, "-P", str(python_mutmut.PYTEST_EXIT1)] if wrapped else [sys.executable, "-m", "pytest"]
    cmd = [*head, "-q", "-p", "no:cacheprovider", "--rootdir", str(tmp_path), *extra, str(tmp_path / "test_x.py")]
    return subprocess.run(cmd, cwd=tmp_path, capture_output=True, check=False).returncode


def test_exit_code_mapping() -> None:
    from capme_verification.mutation import pytest_exit1

    codes = (0, 1, 2, 3, 4, 5, -9, -11, 139)
    assert [pytest_exit1.map_exit_code(c) for c in codes] == [0, 1, 1, 1, 1, 5, 1, 1, 1]


@pytest.mark.parametrize(
    ("source", "expected", "raw"),
    [
        ("def test_a():\n    pass\n", 0, 0),
        ("def test_a():\n    assert 0\n", 1, 1),
        ("import module_that_does_not_exist\n\ndef test_a():\n    pass\n", 1, 2),  # collection error
        ("x = 1\n", 5, 5),  # nothing collected is never reported as a failure
        ("import os, signal\n\ndef test_a():\n    os.kill(os.getpid(), signal.SIGSEGV)\n", 1, -11),
    ],
    ids=["pass", "fail", "import-error", "no-tests", "crash"],
)
def test_wrapper_exit_codes(tmp_path: Path, source: str, expected: int, raw: int) -> None:
    assert _pytest_exit(tmp_path, source, wrapped=False) == raw
    assert _pytest_exit(tmp_path, source, wrapped=True) == expected


def test_wrapper_usage_error_is_a_failure(tmp_path: Path) -> None:
    src = "def test_a():\n    pass\n"
    assert _pytest_exit(tmp_path, src, wrapped=False, extra=("--no-such-option",)) == 4
    assert _pytest_exit(tmp_path, src, wrapped=True, extra=("--no-such-option",)) == 1


@pytest.mark.parametrize("suite", ["hardened", "vanilla"])
def test_runner_command_goes_through_the_wrapper(tmp_path: Path, suite: str) -> None:
    cmd = shlex.split(python_mutmut.runner_command(tmp_path, "9.9", suite, 3))  # type: ignore[arg-type]
    assert cmd[:3] == [sys.executable, "-P", str(python_mutmut.PYTEST_EXIT1)]
    assert python_mutmut.PYTEST_EXIT1.is_file()


@_REAL_MUTMUT
@pytest.mark.parametrize("suite", ["hardened", "vanilla"])
def test_import_breaking_mutant_is_killed(tmp_path: Path, suite: str) -> None:
    """``int("5")`` -> ``int("XX5XX")`` raises while the module is imported (pytest exit 2).

    mutmut 2.5.1 alone would record that mutant as a survivor.
    """
    source = 'LIMIT = int("5")\n\n\ndef limit():\n    return LIMIT\n'
    test = "from pkg.calc import limit\n\ndef test_limit():\n    assert limit() == 5\n"
    repo, base, head = _repo(tmp_path, source, test, _SUITES[suite])
    out = python_mutmut.run_python_mutation(repo, "9.9", base, head, suite)  # type: ignore[arg-type]
    assert out.mutants_total >= 1
    assert out.surviving_mutants == []
    assert out.killed == out.mutants_total
    assert out.passed is True


@_REAL_MUTMUT
def test_surviving_mutant_is_still_survived(tmp_path: Path) -> None:
    source = "def add(a, b):\n    return a + b\n"
    weak = "from pkg.calc import add\n\ndef test_add():\n    assert add(0, 0) == 0\n"
    repo, base, head = _repo(tmp_path, source, weak)
    out = python_mutmut.run_python_mutation(repo, "9.9", base, head, "vanilla")
    assert out.mutants_total >= 1
    assert out.surviving_mutants
    assert {m.status for m in out.surviving_mutants} == {"SURVIVED"}
    assert out.killed < out.mutants_total
    assert out.passed is False


@_REAL_MUTMUT
def test_import_breaking_and_surviving_mutants_are_told_apart(tmp_path: Path) -> None:
    source = 'LIMIT = int("5")\n\n\ndef add(a, b):\n    return a + b\n'
    test = "from pkg.calc import add\n\ndef test_add():\n    assert add(0, 0) == 0\n"
    repo, base, head = _repo(tmp_path, source, test)
    out = python_mutmut.run_python_mutation(repo, "9.9", base, head, "vanilla")
    survivors = {m.line for m in out.surviving_mutants}
    assert 1 not in survivors  # the import-breaking mutant on line 1 is killed
    assert 5 in survivors  # a + b -> a - b survives the weak test
    assert out.killed >= 1


@_REAL_MUTMUT
def test_failing_baseline_raises_tool_error(tmp_path: Path) -> None:
    repo, base, head = _repo(
        tmp_path, "def f():\n    return 1\n",
        "from pkg.calc import f\n\ndef test_f():\n    assert f() == 2\n")
    with pytest.raises(python_mutmut.MutationToolError, match="mutmut run exited with code"):
        python_mutmut.run_python_mutation(repo, "9.9", base, head, "vanilla")


@_REAL_MUTMUT
def test_baseline_that_cannot_import_raises_tool_error(tmp_path: Path) -> None:
    repo, base, head = _repo(
        tmp_path, "def f():\n    return 1\n",
        "import module_that_does_not_exist\n\ndef test_f():\n    pass\n")
    with pytest.raises(python_mutmut.MutationToolError, match="mutmut run exited with code"):
        python_mutmut.run_python_mutation(repo, "9.9", base, head, "vanilla")


@_REAL_MUTMUT
def test_baseline_collecting_no_tests_raises_tool_error(tmp_path: Path) -> None:
    """Exit code 5 is passed through, so an empty suite is a tool error and never 'all killed'."""
    repo, base, head = _repo(tmp_path, "def f():\n    return 1\n", "VALUE = 1\n")
    with pytest.raises(python_mutmut.MutationToolError, match="mutmut run exited with code"):
        python_mutmut.run_python_mutation(repo, "9.9", base, head, "vanilla")
