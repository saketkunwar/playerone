"""Regression tests for Work_Verifier defects found by the vanilla baseline (task 19.4, Req 11)."""

from __future__ import annotations

import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from capme.agent.work import checks
from capme.agent.work.checks import run_check
from capme.agent.work.diff import compute_work_diff, snapshot


@pytest.fixture(autouse=True)
def isolated_git(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")


def git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=T", "-c", "user.email=t@example.com",
         "-c", "commit.gpgsign=false", *args],
        cwd=root, capture_output=True, check=True,
    )


def repo_with(root: Path, files: dict[str, str]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-q")
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "init")
    return root


def kinds(root: Path, before: object) -> dict[str, str]:
    wd = compute_work_diff(before, root)  # type: ignore[arg-type]
    assert wd.available
    return {c.path: c.kind for c in wd.changes}


# --- Req 11.1: the Work_Diff covers clean tracked files too ---


def test_modifying_clean_tracked_file_is_modified_with_head_diff(tmp_path: Path) -> None:
    repo = repo_with(tmp_path / "r", {"t.txt": "orig\n"})
    before = snapshot(repo)
    (repo / "t.txt").write_text("changed\n")
    wd = compute_work_diff(before, repo)
    assert {c.path: c.kind for c in wd.changes} == {"t.txt": "MODIFIED"}
    assert "--- a/t.txt" in wd.unified_diff and "-orig" in wd.unified_diff
    assert "+changed" in wd.unified_diff
    assert "/dev/null" not in wd.unified_diff


def test_deleting_clean_tracked_file_is_deleted(tmp_path: Path) -> None:
    repo = repo_with(tmp_path / "r", {"t.txt": "orig\n", "k.txt": "k\n"})
    before = snapshot(repo)
    (repo / "t.txt").unlink()
    wd = compute_work_diff(before, repo)
    assert {c.path: c.kind for c in wd.changes} == {"t.txt": "DELETED"}
    assert "-orig" in wd.unified_diff and "+++ /dev/null" in wd.unified_diff


def test_staged_deletion_is_reported(tmp_path: Path) -> None:
    repo = repo_with(tmp_path / "r", {"t.txt": "orig\n"})
    before = snapshot(repo)
    git(repo, "rm", "-q", "t.txt")
    assert kinds(repo, before) == {"t.txt": "DELETED"}


def test_file_deleted_before_the_turn_is_not_reported_again(tmp_path: Path) -> None:
    repo = repo_with(tmp_path / "r", {"t.txt": "orig\n"})
    (repo / "t.txt").unlink()
    before = snapshot(repo)
    assert "t.txt" in before.deleted
    assert kinds(repo, before) == {}


def test_staged_new_file_unchanged_during_turn_is_not_reported(tmp_path: Path) -> None:
    repo = repo_with(tmp_path / "r", {"seed.txt": "s\n"})
    (repo / "staged.txt").write_text("x\n")
    git(repo, "add", "staged.txt")
    before = snapshot(repo)
    assert kinds(repo, before) == {}


def test_clean_file_modified_and_committed_in_turn(tmp_path: Path) -> None:
    repo = repo_with(tmp_path / "r", {"t.txt": "orig\n"})
    before = snapshot(repo)
    (repo / "t.txt").write_text("changed\n")
    git(repo, "commit", "-q", "-am", "edit")
    wd = compute_work_diff(before, repo)
    assert {c.path: c.kind for c in wd.changes} == {"t.txt": "MODIFIED"}
    assert "-orig" in wd.unified_diff and "+changed" in wd.unified_diff


def test_new_file_committed_during_turn_is_added(tmp_path: Path) -> None:
    repo = repo_with(tmp_path / "r", {"seed.txt": "s\n"})
    before = snapshot(repo)
    (repo / "new.txt").write_text("n\n")
    git(repo, "add", "new.txt")
    git(repo, "commit", "-q", "-m", "add")
    wd = compute_work_diff(before, repo)
    assert {c.path: c.kind for c in wd.changes} == {"new.txt": "ADDED"}
    assert "+n" in wd.unified_diff
    assert "HEAD" in wd.reason


def test_untracked_file_committed_unchanged_is_not_a_change(tmp_path: Path) -> None:
    repo = repo_with(tmp_path / "r", {"seed.txt": "s\n"})
    (repo / "u.txt").write_text("u\n")
    before = snapshot(repo)
    git(repo, "add", "u.txt")
    git(repo, "commit", "-q", "-m", "commit u")
    assert kinds(repo, before) == {}


def test_tracked_file_deleted_and_committed_in_turn(tmp_path: Path) -> None:
    repo = repo_with(tmp_path / "r", {"t.txt": "orig\n", "k.txt": "k\n"})
    before = snapshot(repo)
    git(repo, "rm", "-q", "t.txt")
    git(repo, "commit", "-q", "-m", "rm")
    assert kinds(repo, before) == {"t.txt": "DELETED"}


def test_project_root_below_the_git_toplevel_uses_root_relative_paths(tmp_path: Path) -> None:
    top = repo_with(tmp_path / "top", {"sub/t.txt": "orig\n", "outside.txt": "o\n"})
    root = top / "sub"
    before = snapshot(root)
    (root / "t.txt").write_text("changed\n")
    (top / "outside.txt").write_text("changed\n")
    assert kinds(root, before) == {"t.txt": "MODIFIED"}


def test_binary_clean_file_modified_is_reported_without_text_diff(tmp_path: Path) -> None:
    repo = repo_with(tmp_path / "r", {"seed.txt": "s\n"})
    (repo / "b.bin").write_bytes(b"\xff\x00\x01")
    git(repo, "add", "b.bin")
    git(repo, "commit", "-q", "-m", "bin")
    before = snapshot(repo)
    (repo / "b.bin").write_bytes(b"\xfe\x00\x02")
    wd = compute_work_diff(before, repo)
    assert {c.path: c.kind for c in wd.changes} == {"b.bin": "MODIFIED"}
    assert wd.unified_diff == ""


# --- Req 11.5, 11.8: output before a TIMEOUT kill is kept ---


@pytest.fixture
def uncapped(monkeypatch: pytest.MonkeyPatch) -> None:
    async def no_scope() -> bool:
        return False

    monkeypatch.setattr(checks, "can_create_scope", no_scope)


@pytest.mark.asyncio
async def test_timeout_keeps_stdout_and_stderr_written_before_kill(
    tmp_path: Path, uncapped: None
) -> None:
    code = (
        "import sys,time; print('out-before', flush=True); "
        "print('err-before', file=sys.stderr, flush=True); time.sleep(30)"
    )
    res = await run_check(
        [sys.executable, "-c", code], root=tmp_path, timeout_s=1, allow_uncapped=True
    )
    assert res.status == "TIMEOUT"
    assert res.exit_code is None
    assert b"out-before" in res.stdout
    assert b"err-before" in res.stderr


@pytest.mark.asyncio
async def test_output_tail_is_capped_at_one_mib(tmp_path: Path, uncapped: None) -> None:
    code = "import sys; sys.stdout.write('a' * (3 * 1024 * 1024) + 'END')"
    res = await run_check([sys.executable, "-c", code], root=tmp_path, allow_uncapped=True)
    assert res.status == "PASSED"
    assert len(res.stdout) == checks.TAIL_BYTES
    assert res.stdout.endswith(b"END")


# --- Req 11.8: a memory-cap kill is OUT_OF_MEMORY, only under the cap ---


@pytest.fixture
def fake_scope(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A stand-in `systemd-run` that execs the command, so asyncio sees the command's own status."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    script = bindir / "systemd-run"
    script.write_text(
        "#!/bin/sh\n"
        "while [ $# -gt 0 ]; do\n"
        "  case \"$1\" in\n"
        "    --user|--scope|-q) shift;;\n"
        "    -p) shift 2;;\n"
        "    *) break;;\n"
        "  esac\n"
        "done\n"
        "exec \"$@\"\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")


@pytest.mark.asyncio
async def test_sigkill_under_the_cap_is_out_of_memory(tmp_path: Path, fake_scope: None) -> None:
    res = await run_check(["sh", "-c", "kill -9 $$"], root=tmp_path, timeout_s=30)
    assert res.exit_code == -9
    assert res.status == "OUT_OF_MEMORY"


@pytest.mark.asyncio
async def test_shell_reported_137_under_the_cap_is_out_of_memory(
    tmp_path: Path, fake_scope: None
) -> None:
    res = await run_check(["sh", "-c", "exit 137"], root=tmp_path, timeout_s=30)
    assert res.status == "OUT_OF_MEMORY"


@pytest.mark.asyncio
async def test_sigkill_without_the_cap_is_failed_not_out_of_memory(
    tmp_path: Path, uncapped: None
) -> None:
    res = await run_check(
        ["sh", "-c", "kill -9 $$"], root=tmp_path, timeout_s=30, allow_uncapped=True
    )
    assert res.exit_code == -9
    assert res.status == "FAILED"


@pytest.mark.asyncio
async def test_ordinary_failure_under_the_cap_stays_failed(tmp_path: Path, fake_scope: None) -> None:
    res = await run_check(["sh", "-c", "exit 5"], root=tmp_path, timeout_s=30)
    assert (res.status, res.exit_code) == ("FAILED", 5)
