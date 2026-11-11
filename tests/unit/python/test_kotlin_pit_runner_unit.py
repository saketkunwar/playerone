"""Unit tests for the Kotlin Mutation_Gate runner (task 25.1; Req 24.5, 24.23). No real Gradle or PIT."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from capme_verification import pipeline
from capme_verification.harness import hashes
from capme_verification.harness.runner import CommandResult
from capme_verification.mutation import kotlin_pit, python_mutmut
from capme_verification.schemas import MutationOut, ToolErrorOut

SRC = "src/android/app/src/main/kotlin/com/example/capme/calc/Calc.kt"
SUITE_DIR = hashes.task_dirs("9.9")["kotlin"]
CALC = "package com.example.capme.calc\n\nfun add(a: Int, b: Int): Int = a + b\nfun one(): Int = 1\n"


def _mutation(line: int, status: str, cls: str = "com.example.capme.calc.CalcKt",
              source: str = "Calc.kt") -> str:
    return (
        f"<mutation detected='{str(status == 'KILLED').lower()}' status='{status}' numberOfTestsRun='1'>"
        f"<sourceFile>{source}</sourceFile><mutatedClass>{cls}</mutatedClass>"
        "<mutatedMethod>add</mutatedMethod><methodDescription>(II)I</methodDescription>"
        f"<lineNumber>{line}</lineNumber>"
        "<mutator>org.pitest.mutationtest.engine.gregor.mutators.MathMutator</mutator>"
        "<description>Replaced integer addition with subtraction</description></mutation>"
    )


def _report(rows: list[tuple[int, str]]) -> str:
    body = "".join(_mutation(ln, st) for ln, st in rows)
    return f"<?xml version='1.0' encoding='UTF-8'?>\n<mutations partial='true'>{body}</mutations>"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


def _repo(tmp_path: Path, with_suite: bool = True, src: str = SRC, text: str = CALC) -> tuple[Path, str, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "README").write_text("x")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    base = _git(repo, "rev-parse", "HEAD")
    (repo / src).parent.mkdir(parents=True, exist_ok=True)
    (repo / src).write_text(text)
    if with_suite:
        suite = repo / SUITE_DIR
        suite.mkdir(parents=True)
        (suite / "CalcProp.kt").write_text("// t\n")
    _git(repo, "add", "-Af")
    _git(repo, "commit", "-qm", "head")
    return repo, base, _git(repo, "rev-parse", "HEAD")


class FakeExec:
    def __init__(self, report: str | None, code: int = 0) -> None:
        self.report, self.code = report, code
        self.calls: list[tuple[list[str], Path]] = []
        self.script = ""

    def __call__(self, cmd: list[str], cwd: Path, env: dict[str, str], timeout: int) -> CommandResult:
        self.calls.append((cmd, cwd))
        self.script = Path(cmd[2]).read_text()
        if self.report is not None:
            out = cwd / kotlin_pit.REPORT
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(self.report)
        return CommandResult(self.code, "", "gradle boom" if self.code else "")


def test_gate_lines_scope() -> None:
    lines = {
        SRC: {3},
        "src/android/app/src/main/kotlin/com/example/MainActivity.kt": {1},
        "src/android/app/src/androidTest/kotlin/com/example/capme/X.kt": {1},
        "src/android/app/build.gradle.kts": {1},
        "transport/audio/android/data/remote/VoiceBridgeWebSocket.kt": {1},
        "src/android/app/src/main/kotlin/com/example/capme/calc/Empty.kt": set(),
    }
    assert kotlin_pit.kotlin_gate_lines(lines) == {SRC: {3}}


def test_suite_filter_and_vanilla() -> None:
    assert kotlin_pit.suite_filter("24.4", "hardened") == "capme.properties.24_4.*"
    with pytest.raises(python_mutmut.MutationToolError, match="hardened"):
        kotlin_pit.suite_filter("24.4", "vanilla")


def test_package_of_strips_backticks() -> None:
    assert kotlin_pit.package_of("// c\npackage capme.properties.`25_4`\n") == "capme.properties.25_4"
    assert kotlin_pit.package_of("class A\n") is None


def test_init_script_overrides_targets_after_evaluation() -> None:
    text = kotlin_pit.init_script(kotlin_pit.target_classes({"b.y", "a.x"}), ["capme.properties.1_1.*"])
    assert "p.plugins.withId('pl.droidsonroids.pitest')" in text
    assert text.index("p.afterEvaluate") < text.index("p.pitest {")
    assert 'targetClasses = ["a.x.*", "b.y.*"]' in text
    assert 'targetTests = ["capme.properties.1_1.*"]' in text
    assert "threads = 1" in text and "failWhenNoMutations = false" in text
    assert kotlin_pit.pit_command(Path("/s/i.gradle")) == ["./gradlew", "-I", "/s/i.gradle", ":app:pitestDebug"]


def test_parse_report_maps_paths_and_inner_classes() -> None:
    odd = "src/android/app/src/main/kotlin/elsewhere/Calc.kt"
    text = (
        "<mutations>"
        + _mutation(3, "KILLED")
        + _mutation(4, "SURVIVED", cls="com.example.capme.calc.Box$Inner")
        + _mutation(9, "NO_COVERAGE", cls="com.example.capme.other.O", source="O.kt")
        + "</mutations>"
    )
    raw = kotlin_pit.parse_report(text, {("com.example.capme.calc", "Calc.kt"): odd})
    assert [(r.file, r.line, r.status, r.operator) for r in raw] == [
        (odd, 3, "KILLED", "MathMutator"),
        (odd, 4, "SURVIVED", "MathMutator"),
        ("src/android/app/src/main/kotlin/com/example/capme/other/O.kt", 9, "NO_COVERAGE", "MathMutator"),
    ]


@pytest.mark.parametrize("text", ["not xml", "<other/>", "<mutations><mutation status='KILLED'/></mutations>"])
def test_parse_report_rejects_bad_reports(text: str) -> None:
    with pytest.raises(python_mutmut.MutationToolError):
        kotlin_pit.parse_report(text, {})


def test_run_counts_only_changed_lines(tmp_path: Path) -> None:
    repo, base, head = _repo(tmp_path)
    # Line 99 is not a changed line: dropped. RUN_ERROR is excluded from counts.
    ex = FakeExec(_report([(3, "KILLED"), (3, "TIMED_OUT"), (4, "SURVIVED"), (99, "SURVIVED"), (3, "RUN_ERROR")]))
    out = kotlin_pit.run_kotlin_mutation(repo, "9.9", base, head, executor=ex)
    assert (out.killed, out.mutants_total, out.passed) == (2, 3, False)
    assert [(m.file, m.line) for m in out.surviving_mutants] == [(SRC, 4)]
    cmd, cwd = ex.calls[0]
    assert cwd.name == "android" and cwd.parent.name == "src"
    assert cmd[:2] == ["./gradlew", "-I"] and cmd[-1] == ":app:pitestDebug"
    assert 'targetClasses = ["com.example.capme.calc.*"]' in ex.script
    assert 'targetTests = ["capme.properties.9_9.*"]' in ex.script


def test_run_copies_local_properties(tmp_path: Path) -> None:
    repo, base, head = _repo(tmp_path)
    (repo / "src/android/local.properties").write_text("sdk.dir=/sdk\n")
    seen: list[str] = []

    def ex(cmd: list[str], cwd: Path, env: dict[str, str], timeout: int) -> CommandResult:
        seen.append((cwd / "local.properties").read_text())
        out = cwd / kotlin_pit.REPORT
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(_report([(3, "KILLED")]))
        return CommandResult(0, "", "")

    out = kotlin_pit.run_kotlin_mutation(repo, "9.9", base, head, executor=ex)
    assert seen == ["sdk.dir=/sdk\n"] and out.passed


def test_no_kotlin_change_is_empty_and_runs_nothing(tmp_path: Path) -> None:
    repo, base, head = _repo(tmp_path, src="src/android/app/build.gradle.kts", text="// x\n")
    ex = FakeExec(None)
    out = kotlin_pit.run_kotlin_mutation(repo, "9.9", base, head, executor=ex)
    assert (out.mutants_total, out.passed, ex.calls) == (0, False, [])


def test_missing_suite_dir_is_a_tool_error(tmp_path: Path) -> None:
    repo, base, head = _repo(tmp_path, with_suite=False)
    with pytest.raises(python_mutmut.MutationToolError, match="does not exist"):
        kotlin_pit.run_kotlin_mutation(repo, "9.9", base, head, executor=FakeExec(None))


def test_gradle_failure_and_missing_report_are_tool_errors(tmp_path: Path) -> None:
    repo, base, head = _repo(tmp_path)
    with pytest.raises(python_mutmut.MutationToolError, match="exited with code 1"):
        kotlin_pit.run_kotlin_mutation(repo, "9.9", base, head, executor=FakeExec(None, code=1))
    with pytest.raises(python_mutmut.MutationToolError, match="no report"):
        kotlin_pit.run_kotlin_mutation(repo, "9.9", base, head, executor=FakeExec(None))


def test_pipeline_dispatches_kotlin(tmp_path: Path) -> None:
    repo, base, head = _repo(tmp_path)
    ex = FakeExec(_report([(3, "KILLED")] * 9 + [(4, "SURVIVED")]))
    out = pipeline.run_mutation_gate(repo, "9.9", base, head, executor=ex)
    assert isinstance(out, MutationOut)
    assert (out.killed, out.mutants_total, out.passed) == (9, 10, True)
    assert ex.calls[0][0][-1] == ":app:pitestDebug"


def test_pipeline_reports_kotlin_tool_error(tmp_path: Path) -> None:
    repo, base, head = _repo(tmp_path)
    out = pipeline.run_mutation_gate(repo, "9.9", base, head, executor=FakeExec(None, code=1))
    assert isinstance(out, ToolErrorOut) and out.code == "MUTATION_GATE"
