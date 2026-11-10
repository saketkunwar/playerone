"""The vitest command uses a positional, task-unique filter; zero found tests fail loudly."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from capme_verification.harness import hashes, runner
from capme_verification.harness.runner import CommandResult


def test_vitest_command_uses_positional_filter(tmp_path: Path) -> None:
    junit = tmp_path / "j.xml"
    cmd, cwd = runner.command_for("typescript", tmp_path, "16.4", 7, junit)
    assert cwd == tmp_path / "src" / "desktop"
    assert cmd == [
        "npx", "--no-install", "vitest", "run", "tests/properties/desktop/16.4/",
        "--reporter=junit", f"--outputFile={junit}",
    ]
    assert "--dir" not in cmd and "--root" not in cmd


@pytest.mark.parametrize(("task", "other"), [("16.4", "16.40"), ("1.2", "11.2")])
def test_vitest_filter_cannot_match_other_task(tmp_path: Path, task: str, other: str) -> None:
    cmd, _ = runner.command_for("typescript", tmp_path, task, 1, tmp_path / "j.xml")
    flt = cmd[cmd.index("run") + 1]
    assert flt.endswith("/")
    assert flt in f"{hashes.task_dirs(task)['typescript']}/x.test.ts"
    assert flt not in f"{hashes.task_dirs(other)['typescript']}/x.test.ts"


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def test_zero_tests_with_exit_zero_is_an_error(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    (repo / ".gitignore").write_text("verification/\n")
    d = repo / "tests" / "properties" / "desktop" / "16.4"
    d.mkdir(parents=True)
    (d / "a.test.ts").write_text("// empty\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "init")
    runner.install_shared_helpers(repo)
    hashes.lock_harness(repo, "16.4")

    def fake(cmd: list[str], cwd: Path, env: dict[str, str], timeout: int) -> CommandResult:
        out = next(a for a in cmd if a.startswith("--outputFile=")).split("=", 1)[1]
        Path(out).write_text('<?xml version="1.0"?><testsuites tests="0"></testsuites>')
        return CommandResult(0, "No test files found", "")

    res = runner.run_locked_harness(repo, "16.4", seed=1, executor=fake)
    assert not res.passed
    assert any(
        o.oracle_name == "typescript.runner" and o.outcome != "PASSED" for o in res.oracles)
