"""Unit tests for the TypeScript Mutation_Gate runner (task 16.1; Req 24.5, 24.23). No real Stryker."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from capme_verification import pipeline
from capme_verification.harness import hashes
from capme_verification.harness.runner import CommandResult
from capme_verification.mutation import normalize, python_mutmut, ts_stryker
from capme_verification.schemas import MutationOut, ToolErrorOut

SRC = "src/desktop/src/lib/calc.ts"
SUITE_DIR = hashes.task_dirs("9.9")["typescript"]


def _mut(i: int, line: int, status: str, name: str = "ArithmeticOperator") -> dict[str, object]:
    return {
        "id": str(i), "mutatorName": name, "replacement": "a - b", "status": status,
        "location": {"start": {"line": line, "column": 1}, "end": {"line": line, "column": 9}},
    }


def _report(statuses: list[tuple[int, str]]) -> str:
    return json.dumps({
        "schemaVersion": "1",
        "files": {"src/lib/calc.ts": {
            "language": "typescript", "source": "",
            "mutants": [_mut(i, ln, st) for i, (ln, st) in enumerate(statuses)]}},
    })


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


def _repo(tmp_path: Path, with_suite: bool = True) -> tuple[Path, str, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "README").write_text("x")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    base = _git(repo, "rev-parse", "HEAD")
    (repo / SRC).parent.mkdir(parents=True)
    (repo / SRC).write_text("export const add = (a: number, b: number) => a + b;\nexport const x = 1;\n")
    (repo / "src/desktop/src/main.tsx").write_text("export {};\n")
    if with_suite:
        suite = repo / SUITE_DIR
        suite.mkdir(parents=True)
        (suite / "a.test.ts").write_text("// t\n")
    _git(repo, "add", "-Af")
    _git(repo, "commit", "-qm", "head")
    return repo, base, _git(repo, "rev-parse", "HEAD")


class FakeExec:
    def __init__(self, report: str | None, code: int = 0) -> None:
        self.report, self.code = report, code
        self.calls: list[tuple[list[str], Path, dict[str, str], int]] = []
        self.config_text = ""

    def __call__(self, cmd: list[str], cwd: Path, env: dict[str, str], timeout: int) -> CommandResult:
        self.calls.append((cmd, cwd, env, timeout))
        self.config_text = (cwd / ts_stryker.VITEST_CONFIG).read_text()
        self.stryker_cfg = json.loads((cwd / ts_stryker.STRYKER_CONFIG).read_text())
        if self.report is not None:
            out = cwd / ts_stryker.REPORT
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(self.report)
        return CommandResult(self.code, "", "stryker boom" if self.code else "")


def test_gate_lines_scope() -> None:
    lines = {
        SRC: {1},
        "src/desktop/src/main.tsx": {1},
        "src/desktop/src/a.d.ts": {1},
        "src/desktop/src/a.test.ts": {1},
        "src/desktop/vite.config.ts": {1},
        "src/capme/x.py": {1},
        "src/desktop/src/b.ts": set(),
    }
    assert set(ts_stryker.ts_gate_lines(lines)) == {SRC}


def test_parse_report_maps_statuses() -> None:
    raw = ts_stryker.parse_report(_report([(1, "Killed"), (1, "Survived"), (2, "CompileError")]))
    assert {r.file for r in raw} == {SRC}
    out = normalize.summarize(normalize.normalize(raw))
    assert (out.killed, out.mutants_total) == (1, 2)
    assert out.surviving_mutants[0].operator == "ArithmeticOperator"
    assert out.surviving_mutants[0].patch == "a - b"


@pytest.mark.parametrize("text", ["not json", "[]", '{"files": {"a": {"mutants": [{"status": "Killed"}]}}}'])
def test_parse_report_rejects_bad_input(text: str) -> None:
    with pytest.raises(python_mutmut.MutationToolError):
        ts_stryker.parse_report(text)


def test_run_filters_to_changed_lines_and_threshold(tmp_path: Path) -> None:
    repo, base, head = _repo(tmp_path)
    ex = FakeExec(_report([(1, "Killed")] * 17 + [(1, "Survived")] * 3 + [(99, "Survived")]))
    out = ts_stryker.run_typescript_mutation(repo, "9.9", base, head, executor=ex)
    assert (out.killed, out.mutants_total, out.passed) == (17, 20, True)
    assert out.mutation_kill_rate == 0.85
    cmd, cwd, _env, _t = ex.calls[0]
    assert cmd[:4] == ["npx", "--no-install", "stryker", "run"]
    assert ex.stryker_cfg["mutate"] == ["src/lib/calc.ts"]
    assert cwd.name == "desktop"
    assert f"{SUITE_DIR}/**/*.{{test,spec}}.{{ts,tsx}}" in ex.config_text
    assert not (repo / "src/desktop/reports").exists()


def test_below_threshold_fails(tmp_path: Path) -> None:
    repo, base, head = _repo(tmp_path)
    ex = FakeExec(_report([(1, "Killed"), (1, "Survived"), (2, "NoCoverage")]))
    out = ts_stryker.run_typescript_mutation(repo, "9.9", base, head, executor=ex)
    assert out.passed is False and len(out.surviving_mutants) == 2


def test_tool_failure_and_missing_report_raise(tmp_path: Path) -> None:
    repo, base, head = _repo(tmp_path)
    with pytest.raises(python_mutmut.MutationToolError, match="stryker boom"):
        ts_stryker.run_typescript_mutation(repo, "9.9", base, head, executor=FakeExec(None, 1))
    with pytest.raises(python_mutmut.MutationToolError, match="no report"):
        ts_stryker.run_typescript_mutation(repo, "9.9", base, head, executor=FakeExec(None))


def test_missing_suite_and_vanilla_raise(tmp_path: Path) -> None:
    repo, base, head = _repo(tmp_path, with_suite=False)
    with pytest.raises(python_mutmut.MutationToolError, match="does not exist"):
        ts_stryker.run_typescript_mutation(repo, "9.9", base, head, executor=FakeExec(None))
    with pytest.raises(python_mutmut.MutationToolError, match="hardened"):
        ts_stryker.run_typescript_mutation(repo, "9.9", base, head, "vanilla", executor=FakeExec(None))


def test_no_ts_changes_is_empty(tmp_path: Path) -> None:
    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "a.txt").write_text("1")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "a")
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "a.txt").write_text("2")
    _git(repo, "commit", "-qam", "b")
    out = ts_stryker.run_typescript_mutation(repo, "9.9", base, _git(repo, "rev-parse", "HEAD"))
    assert out.mutants_total == 0 and out.passed is False


def test_pipeline_routes_typescript(tmp_path: Path) -> None:
    repo, base, head = _repo(tmp_path)
    ex = FakeExec(_report([(1, "Killed")] * 9 + [(1, "Survived")]))
    out = pipeline.run_mutation_gate(repo, "9.9", base, head, executor=ex)
    assert isinstance(out, MutationOut)
    assert (out.killed, out.mutants_total, out.passed) == (9, 10, True)


def test_pipeline_source_without_a_tool_is_unsupported(tmp_path: Path) -> None:
    # Kotlin has a runner since task 25.1; Java sources still have none.
    repo, base, head = _repo(tmp_path)
    (repo / "src/android").mkdir(parents=True)
    (repo / "src/android/A.java").write_text("class A {}\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "java")
    out = pipeline.run_mutation_gate(repo, "9.9", base, _git(repo, "rev-parse", "HEAD"))
    assert isinstance(out, ToolErrorOut) and out.code == "MUTATION_TOOL_MISSING"


def test_pipeline_tool_error_is_reported(tmp_path: Path) -> None:
    repo, base, head = _repo(tmp_path)
    out = pipeline.run_mutation_gate(repo, "9.9", base, head, executor=FakeExec(None, 1))
    assert isinstance(out, ToolErrorOut) and out.code == "MUTATION_GATE"


def test_merge_combines_counts() -> None:
    a = MutationOut(mutation_kill_rate=1.0, mutants_total=1, killed=1, surviving_mutants=[], passed=True)
    b = MutationOut(mutation_kill_rate=0.0, mutants_total=1, killed=0, surviving_mutants=[], passed=False)
    m = pipeline._merge([a, b], 0.85)
    assert (m.killed, m.mutants_total, m.passed, m.mutation_kill_rate) == (1, 2, False, 0.5)


def test_command_has_no_dotted_cli_options_and_config_carries_them() -> None:
    """The real Stryker CLI rejects ``--vitest.configFile`` and ``--jsonReporter.fileName`` (found by a smoke run)."""
    cmd = ts_stryker.stryker_command()
    assert cmd == ["npx", "--no-install", "stryker", "run", ts_stryker.STRYKER_CONFIG]
    assert not any(part.startswith("--") for part in cmd if part != "--no-install")
    cfg = ts_stryker.stryker_config({"testRunner": "vitest"}, ["src/b.ts", "src/a.ts"])
    assert cfg["testRunner"] == "vitest"
    assert cfg["mutate"] == ["src/a.ts", "src/b.ts"]
    assert cfg["jsonReporter"] == {"fileName": ts_stryker.REPORT}
    assert cfg["vitest"] == {"configFile": ts_stryker.VITEST_CONFIG}
    assert cfg["incremental"] is False
    assert cfg["inPlace"] is True
