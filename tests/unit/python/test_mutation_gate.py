"""Unit tests for the Python Mutation_Gate and the shared normaliser (task 2.5; Req 24.5, 24.23)."""
from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

import pytest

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


def _repo(tmp_path: Path, source: str, test: str) -> tuple[Path, str, str]:
    repo = tmp_path / "repo"
    (repo / "src" / "pkg").mkdir(parents=True)
    _git(repo, "init", "-q")
    (repo / "README").write_text("x")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "src" / "pkg" / "__init__.py").write_text("")
    (repo / "src" / "pkg" / "calc.py").write_text(source)
    tdir = repo / "verification" / "vanilla" / "9.9" / "tests"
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
