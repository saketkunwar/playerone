"""Vanilla tests for the Work_Verifier (task 19.2, Req 11.1 to 11.8).

Covers src/capme/agent/work/diff.py and src/capme/agent/work/checks.py.
Git is isolated from the user's global config (no gpg signing, no tty).
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from capme.agent.work import checks, diff
from capme.agent.work.checks import (
    CheckError,
    check_title,
    is_check_stale,
    run_check,
    validate_cwd,
    validate_timeout,
)
from capme.agent.work.diff import (
    compute_work_diff,
    snapshot,
    workdiff_title,
)

# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def isolated_git(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")


def git(root: Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    out = subprocess.run(
        [
            "git",
            "-c", "user.name=Test",
            "-c", "user.email=test@example.com",
            "-c", "commit.gpgsign=false",
            *args,
        ],
        cwd=root, env=env, capture_output=True, text=True, check=True,
    )
    return out.stdout


def make_repo(root: Path, files: dict[str, str] | None = None) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-q")
    for rel, content in (files or {"seed.txt": "seed\n"}).items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "initial")
    return root


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def by_path(wd: diff.WorkDiff) -> dict[str, str]:
    return {c.path: c.kind for c in wd.changes}


# --------------------------------------------------------------------------
# titles
# --------------------------------------------------------------------------


def test_workdiff_title_format() -> None:
    assert workdiff_title("sess-1", 3) == "workdiff/sess-1/3"


def test_check_title_format() -> None:
    assert check_title("sess-1", "run-9") == "check/sess-1/run-9"


# --------------------------------------------------------------------------
# Req 11.1: git snapshot
# --------------------------------------------------------------------------


def test_git_snapshot_records_head_and_status(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "r")
    (repo / "new.txt").write_text("hi\n")
    snap = snapshot(repo)
    assert snap.is_git is True
    assert snap.available is True
    assert snap.head == git(repo, "rev-parse", "HEAD").strip()
    assert "new.txt" in snap.status


def test_git_snapshot_hashes_untracked_file(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "r")
    (repo / "new.txt").write_text("hello\n")
    snap = snapshot(repo)
    assert "new.txt" in snap.files
    assert snap.files["new.txt"][1] == sha256(repo / "new.txt")


def test_git_snapshot_hashes_modified_tracked_file(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "r", {"a.txt": "one\n"})
    (repo / "a.txt").write_text("two\n")
    snap = snapshot(repo)
    assert snap.files["a.txt"][1] == sha256(repo / "a.txt")


def test_git_snapshot_skips_ignored_files(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "r", {".gitignore": "*.log\n", "a.txt": "x\n"})
    (repo / "debug.log").write_text("noise\n")
    (repo / "keep.txt").write_text("kept\n")
    snap = snapshot(repo)
    assert "debug.log" not in snap.files
    assert "keep.txt" in snap.files


def test_git_snapshot_clean_repo_has_no_dirty_files(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "r")
    assert snapshot(repo).files == {}


def test_git_snapshot_untracked_files_in_subdirectories(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "r")
    (repo / "deep" / "er").mkdir(parents=True)
    (repo / "deep" / "er" / "f.txt").write_text("x\n")
    assert "deep/er/f.txt" in snapshot(repo).files


def test_git_diff_added_untracked_file(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "r")
    before = snapshot(repo)
    (repo / "added.txt").write_text("line1\nline2\n")
    wd = compute_work_diff(before)
    assert wd.available is True
    assert by_path(wd) == {"added.txt": "ADDED"}
    assert "+++ b/added.txt" in wd.unified_diff
    assert "+line1" in wd.unified_diff


def test_git_diff_modified_untracked_file(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "r")
    (repo / "u.txt").write_text("a\n")
    before = snapshot(repo)
    (repo / "u.txt").write_text("b\n")
    wd = compute_work_diff(before)
    assert by_path(wd) == {"u.txt": "MODIFIED"}
    assert "-a" in wd.unified_diff and "+b" in wd.unified_diff


def test_git_diff_modified_dirty_tracked_file(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "r", {"t.txt": "orig\n"})
    (repo / "t.txt").write_text("dirty1\n")
    before = snapshot(repo)
    (repo / "t.txt").write_text("dirty2\n")
    wd = compute_work_diff(before)
    assert by_path(wd) == {"t.txt": "MODIFIED"}


def test_git_diff_modifying_clean_tracked_file_is_modified(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "r", {"t.txt": "orig\n"})
    before = snapshot(repo)
    (repo / "t.txt").write_text("changed\n")
    wd = compute_work_diff(before)
    assert by_path(wd) == {"t.txt": "MODIFIED"}
    assert "-orig" in wd.unified_diff
    assert "+changed" in wd.unified_diff


def test_git_diff_deleting_clean_tracked_file_is_reported(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "r", {"t.txt": "orig\n", "keep.txt": "k\n"})
    before = snapshot(repo)
    (repo / "t.txt").unlink()
    wd = compute_work_diff(before)
    assert by_path(wd) == {"t.txt": "DELETED"}


def test_git_diff_deleting_untracked_file(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "r")
    (repo / "tmp.txt").write_text("x\n")
    before = snapshot(repo)
    (repo / "tmp.txt").unlink()
    wd = compute_work_diff(before)
    assert by_path(wd) == {"tmp.txt": "DELETED"}
    assert "+++ /dev/null" in wd.unified_diff


def test_git_diff_no_changes_is_empty(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "r")
    (repo / "u.txt").write_text("x\n")
    before = snapshot(repo)
    wd = compute_work_diff(before)
    assert wd.available is True
    assert wd.changes == ()
    assert wd.unified_diff == ""


def test_git_diff_ignored_file_changes_are_not_reported(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "r", {".gitignore": "*.log\n"})
    before = snapshot(repo)
    (repo / "x.log").write_text("noise\n")
    assert compute_work_diff(before).changes == ()


def test_git_diff_reverted_file_is_not_reported_as_deleted_while_present(
    tmp_path: Path,
) -> None:
    repo = make_repo(tmp_path / "r", {"t.txt": "orig\n"})
    (repo / "t.txt").write_text("dirty\n")
    before = snapshot(repo)
    (repo / "t.txt").write_text("orig\n")
    wd = compute_work_diff(before)
    assert by_path(wd) == {"t.txt": "MODIFIED"}


def test_git_diff_after_commit_still_reports_new_file(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "r")
    before = snapshot(repo)
    (repo / "new.txt").write_text("n\n")
    git(repo, "add", "new.txt")
    git(repo, "commit", "-q", "-m", "add new")
    wd = compute_work_diff(before)
    assert "new.txt" in wd.paths
    assert wd.reason  # HEAD change is noted


def test_git_diff_head_change_noted_in_reason(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "r")
    before = snapshot(repo)
    git(repo, "commit", "-q", "--allow-empty", "-m", "empty")
    wd = compute_work_diff(before)
    assert "HEAD" in wd.reason


def test_git_diff_binary_file_reported_without_text_diff(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "r")
    before = snapshot(repo)
    (repo / "blob.bin").write_bytes(b"\xff\xfe\x00\x01\x80")
    wd = compute_work_diff(before)
    assert by_path(wd) == {"blob.bin": "ADDED"}
    assert "\ufffd" not in wd.unified_diff
    assert "\xff" not in wd.unified_diff


def test_git_diff_symlink_is_tracked_by_target(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "r")
    (repo / "link").symlink_to("seed.txt")
    before = snapshot(repo)
    (repo / "link").unlink()
    (repo / "link").symlink_to("other.txt")
    wd = compute_work_diff(before)
    assert by_path(wd) == {"link": "MODIFIED"}


# --------------------------------------------------------------------------
# Req 11.2: non-git snapshot and limits
# --------------------------------------------------------------------------


def make_tree(root: Path, files: dict[str, str]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
    return root


def test_nongit_snapshot_records_path_size_mtime_sha(tmp_path: Path) -> None:
    root = make_tree(tmp_path / "p", {"a.txt": "hello\n", "sub/b.txt": "world!\n"})
    snap = snapshot(root)
    assert snap.is_git is False
    assert snap.available is True
    assert set(snap.files) == {"a.txt", "sub/b.txt"}
    assert snap.files["a.txt"][1] == sha256(root / "a.txt")
    assert snap.sizes["a.txt"] == 6
    assert snap.sizes["sub/b.txt"] == 7
    assert snap.mtimes["a.txt"] == pytest.approx((root / "a.txt").stat().st_mtime)


def test_nongit_snapshot_empty_directory(tmp_path: Path) -> None:
    root = tmp_path / "empty"
    root.mkdir()
    snap = snapshot(root)
    assert snap.available is True
    assert snap.files == {}


def test_nongit_file_limit_exactly_at_limit_is_available(tmp_path: Path) -> None:
    root = make_tree(tmp_path / "p", {f"f{i}.txt": "x" for i in range(3)})
    assert snapshot(root, file_limit=3).available is True


def test_nongit_file_limit_exceeded_marks_unavailable(tmp_path: Path) -> None:
    root = make_tree(tmp_path / "p", {f"f{i}.txt": "x" for i in range(4)})
    snap = snapshot(root, file_limit=3)
    assert snap.available is False
    assert snap.reason  # stated for the Turn_Facts


def test_nongit_byte_limit_exactly_at_limit_is_available(tmp_path: Path) -> None:
    root = make_tree(tmp_path / "p", {"a.txt": "x" * 10, "b.txt": "y" * 10})
    assert snapshot(root, byte_limit=20).available is True


def test_nongit_byte_limit_exceeded_marks_unavailable(tmp_path: Path) -> None:
    root = make_tree(tmp_path / "p", {"a.txt": "x" * 10, "b.txt": "y" * 11})
    snap = snapshot(root, byte_limit=20)
    assert snap.available is False
    assert "limit" in snap.reason


def test_default_limits_match_requirement() -> None:
    assert diff.DEFAULT_FILE_LIMIT == 20_000
    assert diff.DEFAULT_BYTE_LIMIT == 512 * 1024 * 1024
    assert diff.MAX_DIFF_FILE_BYTES == 1024 * 1024


def test_compute_diff_with_unavailable_snapshot(tmp_path: Path) -> None:
    root = make_tree(tmp_path / "p", {f"f{i}.txt": "x" for i in range(4)})
    before = snapshot(root, file_limit=3)
    wd = compute_work_diff(before)
    assert wd.available is False
    assert wd.reason
    assert wd.changes == ()


def test_compute_diff_unavailable_when_after_exceeds_limit(tmp_path: Path) -> None:
    root = make_tree(tmp_path / "p", {"a.txt": "x", "b.txt": "y"})
    before = snapshot(root, file_limit=2)
    (root / "c.txt").write_text("z")
    wd = compute_work_diff(before, file_limit=2)
    assert wd.available is False
    assert wd.reason


def test_nongit_diff_added_modified_deleted(tmp_path: Path) -> None:
    root = make_tree(tmp_path / "p", {"mod.txt": "old\n", "del.txt": "bye\n", "same.txt": "s\n"})
    before = snapshot(root)
    (root / "mod.txt").write_text("new\n")
    (root / "del.txt").unlink()
    (root / "add.txt").write_text("fresh\n")
    wd = compute_work_diff(before)
    assert wd.available is True
    assert by_path(wd) == {"mod.txt": "MODIFIED", "del.txt": "DELETED", "add.txt": "ADDED"}
    assert "-old" in wd.unified_diff and "+new" in wd.unified_diff
    assert "-bye" in wd.unified_diff
    assert "+fresh" in wd.unified_diff


def test_nongit_diff_no_changes(tmp_path: Path) -> None:
    root = make_tree(tmp_path / "p", {"a.txt": "x\n"})
    wd = compute_work_diff(snapshot(root))
    assert wd.available is True
    assert wd.changes == ()
    assert wd.unified_diff == ""


def test_nongit_diff_detects_same_size_content_change(tmp_path: Path) -> None:
    root = make_tree(tmp_path / "p", {"a.txt": "aaaa\n"})
    before = snapshot(root)
    (root / "a.txt").write_text("bbbb\n")
    assert by_path(compute_work_diff(before)) == {"a.txt": "MODIFIED"}


def test_nongit_diff_nested_new_file(tmp_path: Path) -> None:
    root = make_tree(tmp_path / "p", {"a.txt": "x\n"})
    before = snapshot(root)
    (root / "x" / "y").mkdir(parents=True)
    (root / "x" / "y" / "z.txt").write_text("n\n")
    assert by_path(compute_work_diff(before)) == {"x/y/z.txt": "ADDED"}


def test_diff_uses_explicit_root_argument(tmp_path: Path) -> None:
    root = make_tree(tmp_path / "p", {"a.txt": "x\n"})
    before = snapshot(root)
    (root / "b.txt").write_text("y\n")
    wd = compute_work_diff(before, root)
    assert by_path(wd) == {"b.txt": "ADDED"}


def test_diff_changes_are_sorted_by_path(tmp_path: Path) -> None:
    root = make_tree(tmp_path / "p", {"seed.txt": "s\n"})
    before = snapshot(root)
    for name in ("z.txt", "a.txt", "m.txt"):
        (root / name).write_text("x\n")
    assert [c.path for c in compute_work_diff(before).changes] == ["a.txt", "m.txt", "z.txt"]


def test_diff_paths_property(tmp_path: Path) -> None:
    root = make_tree(tmp_path / "p", {"seed.txt": "s\n"})
    before = snapshot(root)
    (root / "a.txt").write_text("x\n")
    assert compute_work_diff(before).paths == {"a.txt"}


# --------------------------------------------------------------------------
# Req 11.3: per-file diff limit and UTF-8 only
# --------------------------------------------------------------------------


def test_diff_text_file_up_to_one_mib_is_diffed(tmp_path: Path) -> None:
    root = make_tree(tmp_path / "p", {"seed.txt": "s\n"})
    before = snapshot(root)
    (root / "big.txt").write_text("x" * (1024 * 1024 - 1) + "\n")  # exactly 1 MiB
    wd = compute_work_diff(before)
    assert by_path(wd) == {"big.txt": "ADDED"}
    assert "+++ b/big.txt" in wd.unified_diff


def test_diff_file_over_one_mib_reported_without_unified_diff(tmp_path: Path) -> None:
    root = make_tree(tmp_path / "p", {"seed.txt": "s\n"})
    before = snapshot(root)
    (root / "huge.txt").write_text("x" * (1024 * 1024 + 10))
    wd = compute_work_diff(before)
    assert by_path(wd) == {"huge.txt": "ADDED"}
    assert "x" * 100 not in wd.unified_diff


def test_diff_non_utf8_file_reported_without_content(tmp_path: Path) -> None:
    root = make_tree(tmp_path / "p", {"seed.txt": "s\n"})
    before = snapshot(root)
    (root / "latin.txt").write_bytes("caf\xe9\n".encode("latin-1"))
    wd = compute_work_diff(before)
    assert by_path(wd) == {"latin.txt": "ADDED"}
    assert "caf" not in wd.unified_diff


def test_diff_utf8_multibyte_content_is_preserved(tmp_path: Path) -> None:
    root = make_tree(tmp_path / "p", {"seed.txt": "s\n"})
    before = snapshot(root)
    (root / "u.txt").write_text("héllo wörld ✓\n", encoding="utf-8")
    assert "héllo wörld ✓" in compute_work_diff(before).unified_diff


def test_diff_multiple_files_concatenated(tmp_path: Path) -> None:
    root = make_tree(tmp_path / "p", {"seed.txt": "s\n"})
    before = snapshot(root)
    (root / "a.txt").write_text("A\n")
    (root / "b.txt").write_text("B\n")
    text = compute_work_diff(before).unified_diff
    assert "+++ b/a.txt" in text and "+++ b/b.txt" in text


def test_nongit_symlink_target_change_is_modified(tmp_path: Path) -> None:
    root = make_tree(tmp_path / "p", {"t1.txt": "1\n", "t2.txt": "2\n"})
    (root / "ln").symlink_to("t1.txt")
    before = snapshot(root)
    (root / "ln").unlink()
    (root / "ln").symlink_to("t2.txt")
    assert by_path(compute_work_diff(before)) == {"ln": "MODIFIED"}


# --------------------------------------------------------------------------
# Req 11.6: STALE rule
# --------------------------------------------------------------------------

SESSION = "sess-A"


def ev(kind: str, at: float, decision: str | None = "APPROVED", session: str = SESSION) -> dict:
    return {"kind": kind, "at": at, "decision": decision, "session_id": session}


@pytest.mark.parametrize("kind", ["FILE_WRITE", "FILE_DELETE", "FILE_MOVE", "COMMAND_EXEC"])
def test_stale_after_approved_mutating_action(kind: str) -> None:
    assert is_check_stale(100.0, SESSION, [ev(kind, 101.0)]) is True


@pytest.mark.parametrize("kind", ["FILE_WRITE", "FILE_DELETE", "FILE_MOVE", "COMMAND_EXEC"])
def test_not_stale_when_mutating_action_not_approved(kind: str) -> None:
    assert is_check_stale(100.0, SESSION, [ev(kind, 101.0, decision="DENIED")]) is False


def test_not_stale_when_mutating_action_has_no_decision() -> None:
    assert is_check_stale(100.0, SESSION, [ev("FILE_WRITE", 101.0, decision=None)]) is False


def test_stale_after_ungated_action() -> None:
    assert is_check_stale(100.0, SESSION, [ev("UNGATED_ACTION", 150.0, decision=None)]) is True


def test_not_stale_when_action_happened_before_start() -> None:
    assert is_check_stale(100.0, SESSION, [ev("FILE_WRITE", 99.0)]) is False


def test_not_stale_when_action_at_exact_start_time() -> None:
    assert is_check_stale(100.0, SESSION, [ev("FILE_WRITE", 100.0)]) is False


def test_not_stale_for_other_session() -> None:
    assert is_check_stale(100.0, SESSION, [ev("FILE_WRITE", 200.0, session="sess-B")]) is False


def test_not_stale_for_read_only_action_kinds() -> None:
    events = [ev("FILE_READ", 200.0), ev("NETWORK_REQUEST", 201.0)]
    assert is_check_stale(100.0, SESSION, events) is False


def test_not_stale_with_no_events() -> None:
    assert is_check_stale(100.0, SESSION, []) is False


def test_stale_found_among_many_events() -> None:
    events = [
        ev("FILE_READ", 101.0),
        ev("FILE_WRITE", 102.0, session="other"),
        ev("FILE_WRITE", 103.0, decision="DENIED"),
        ev("FILE_MOVE", 104.0),
    ]
    assert is_check_stale(100.0, SESSION, events) is True


def test_stale_accepts_generator_events() -> None:
    assert is_check_stale(100.0, SESSION, (e for e in [ev("FILE_DELETE", 101.0)])) is True


def test_stale_accepts_attribute_style_events() -> None:
    class E:
        kind = "FILE_WRITE"
        at = 101.0
        decision = "APPROVED"
        session_id = SESSION

    assert is_check_stale(100.0, SESSION, [E()]) is True


# --------------------------------------------------------------------------
# Req 11.5: validation of timeout and cwd
# --------------------------------------------------------------------------


def test_timeout_defaults() -> None:
    assert checks.DEFAULT_TIMEOUT_S == 600
    assert checks.MIN_TIMEOUT_S == 1
    assert checks.MAX_TIMEOUT_S == 7200
    assert checks.DEFAULT_MEMORY_BYTES == 4 * 1024**3
    assert checks.TAIL_BYTES == 1024 * 1024


@pytest.mark.parametrize("value", [1, 600, 7200])
def test_timeout_in_range_accepted(value: int) -> None:
    assert validate_timeout(value) == value


@pytest.mark.parametrize("value", [0, -1, 7201, 100000])
def test_timeout_out_of_range_rejected(value: int) -> None:
    with pytest.raises(CheckError):
        validate_timeout(value)


def test_cwd_inside_root_accepted(tmp_path: Path) -> None:
    (tmp_path / "sub").mkdir()
    assert validate_cwd(tmp_path, tmp_path / "sub") == (tmp_path / "sub").resolve()


def test_cwd_equal_to_root_accepted(tmp_path: Path) -> None:
    assert validate_cwd(tmp_path, tmp_path) == tmp_path.resolve()


def test_cwd_outside_root_rejected(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    (tmp_path / "other").mkdir()
    with pytest.raises(CheckError):
        validate_cwd(root, tmp_path / "other")


def test_cwd_dotdot_escape_rejected(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    with pytest.raises(CheckError):
        validate_cwd(root, root / ".." )


def test_cwd_sibling_with_common_prefix_rejected(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    (tmp_path / "proj-evil").mkdir()
    with pytest.raises(CheckError):
        validate_cwd(root, tmp_path / "proj-evil")


def test_cwd_symlink_escape_rejected(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / "link").symlink_to(outside)
    with pytest.raises(CheckError):
        validate_cwd(root, root / "link")


# --------------------------------------------------------------------------
# run_check (uncapped path, deterministic): Req 11.4, 11.5, 11.7, 11.8
# --------------------------------------------------------------------------


@pytest.fixture
def uncapped(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pretend no systemd scope is available so tests do not depend on systemd."""

    async def no_scope() -> bool:
        return False

    monkeypatch.setattr(checks, "can_create_scope", no_scope)


@pytest.fixture(autouse=True)
def fresh_lock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(checks, "_run_lock", asyncio.Lock())


@pytest.mark.asyncio
async def test_run_check_passed(tmp_path: Path, uncapped: None) -> None:
    res = await run_check(["true"], root=tmp_path, allow_uncapped=True)
    assert res.status == "PASSED"
    assert res.exit_code == 0
    assert res.duration_s >= 0
    assert res.started_at > 0


@pytest.mark.asyncio
async def test_run_check_failed_exit_code(tmp_path: Path, uncapped: None) -> None:
    res = await run_check(
        [sys.executable, "-c", "import sys; sys.exit(3)"], root=tmp_path, allow_uncapped=True
    )
    assert res.status == "FAILED"
    assert res.exit_code == 3


@pytest.mark.asyncio
async def test_run_check_captures_stdout_and_stderr(tmp_path: Path, uncapped: None) -> None:
    res = await run_check(
        [sys.executable, "-c", "import sys; print('out'); print('err', file=sys.stderr)"],
        root=tmp_path, allow_uncapped=True,
    )
    assert res.stdout == b"out\n"
    assert res.stderr == b"err\n"


@pytest.mark.asyncio
async def test_run_check_keeps_only_last_mib_of_output(tmp_path: Path, uncapped: None) -> None:
    code = (
        "import sys;"
        "sys.stdout.write('A'*(2*1024*1024) + 'END');"
        "sys.stderr.write('B'*(2*1024*1024) + 'FIN')"
    )
    res = await run_check([sys.executable, "-c", code], root=tmp_path, allow_uncapped=True)
    assert len(res.stdout) == 1024 * 1024
    assert res.stdout.endswith(b"END")
    assert len(res.stderr) == 1024 * 1024
    assert res.stderr.endswith(b"FIN")


@pytest.mark.asyncio
async def test_run_check_small_output_not_truncated(tmp_path: Path, uncapped: None) -> None:
    res = await run_check(
        [sys.executable, "-c", "print('x'*1000)"], root=tmp_path, allow_uncapped=True
    )
    assert len(res.stdout) == 1001


@pytest.mark.asyncio
async def test_run_check_does_not_use_a_shell(tmp_path: Path, uncapped: None) -> None:
    marker = tmp_path / "injected"
    res = await run_check(
        ["echo", f"hi; touch {marker}", "$HOME", "*"], root=tmp_path, allow_uncapped=True
    )
    assert res.status == "PASSED"
    assert not marker.exists()
    assert b"$HOME" in res.stdout
    assert b"*" in res.stdout


@pytest.mark.asyncio
async def test_run_check_default_cwd_is_root(tmp_path: Path, uncapped: None) -> None:
    res = await run_check(["pwd"], root=tmp_path, allow_uncapped=True)
    assert res.stdout.decode().strip() == str(tmp_path.resolve())


@pytest.mark.asyncio
async def test_run_check_uses_given_cwd_inside_root(tmp_path: Path, uncapped: None) -> None:
    sub = tmp_path / "pkg"
    sub.mkdir()
    res = await run_check(["pwd"], root=tmp_path, cwd=sub, allow_uncapped=True)
    assert res.stdout.decode().strip() == str(sub.resolve())


@pytest.mark.asyncio
async def test_run_check_rejects_cwd_outside_root(tmp_path: Path, uncapped: None) -> None:
    root = tmp_path / "root"
    root.mkdir()
    with pytest.raises(CheckError):
        await run_check(["true"], root=root, cwd=tmp_path, allow_uncapped=True)


@pytest.mark.asyncio
async def test_run_check_rejects_empty_argv(tmp_path: Path, uncapped: None) -> None:
    with pytest.raises(CheckError):
        await run_check([], root=tmp_path, allow_uncapped=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("timeout", [0, 7201])
async def test_run_check_rejects_invalid_timeout(
    tmp_path: Path, uncapped: None, timeout: int
) -> None:
    with pytest.raises(CheckError):
        await run_check(["true"], root=tmp_path, timeout_s=timeout, allow_uncapped=True)


@pytest.mark.asyncio
async def test_run_check_invalid_timeout_does_not_run_command(
    tmp_path: Path, uncapped: None
) -> None:
    marker = tmp_path / "ran"
    with pytest.raises(CheckError):
        await run_check(["touch", str(marker)], root=tmp_path, timeout_s=0, allow_uncapped=True)
    assert not marker.exists()


@pytest.mark.asyncio
async def test_run_check_missing_executable_raises(tmp_path: Path, uncapped: None) -> None:
    with pytest.raises(OSError):
        await run_check(["definitely-not-a-real-binary-xyz"], root=tmp_path, allow_uncapped=True)


# --- CHECK_UNCAPPED (Req 11.7) ---


@pytest.mark.asyncio
async def test_refuses_without_scope_and_reports_check_uncapped(
    tmp_path: Path, uncapped: None
) -> None:
    marker = tmp_path / "ran"
    res = await run_check(["touch", str(marker)], root=tmp_path)
    assert res.status == "REFUSED"
    assert res.code == "CHECK_UNCAPPED"
    assert res.exit_code is None
    assert not marker.exists()


@pytest.mark.asyncio
async def test_allow_uncapped_runs_without_scope(tmp_path: Path, uncapped: None) -> None:
    marker = tmp_path / "ran"
    res = await run_check(["touch", str(marker)], root=tmp_path, allow_uncapped=True)
    assert res.status == "PASSED"
    assert res.code is None
    assert marker.exists()


@pytest.mark.asyncio
async def test_can_create_scope_false_when_systemd_run_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(checks.shutil, "which", lambda _name: None)
    assert await checks.can_create_scope() is False


# --- timeout (Req 11.8) ---


@pytest.mark.asyncio
async def test_timeout_status_and_duration(tmp_path: Path, uncapped: None) -> None:
    t0 = time.monotonic()
    res = await run_check(["sleep", "30"], root=tmp_path, timeout_s=1, allow_uncapped=True)
    assert res.status == "TIMEOUT"
    assert res.exit_code is None
    assert 0.9 <= res.duration_s < 10
    assert time.monotonic() - t0 < 10


@pytest.mark.asyncio
async def test_timeout_keeps_output_produced_before_kill(tmp_path: Path, uncapped: None) -> None:
    code = "import sys,time; print('started', flush=True); time.sleep(30)"
    res = await run_check([sys.executable, "-c", code], root=tmp_path, timeout_s=1, allow_uncapped=True)
    assert res.status == "TIMEOUT"
    assert b"started" in res.stdout


@pytest.mark.asyncio
async def test_timeout_kills_whole_process_group(tmp_path: Path, uncapped: None) -> None:
    pidfile = tmp_path / "child.pid"
    script = f"sleep 60 & echo $! > {pidfile}; wait"
    res = await run_check(["sh", "-c", script], root=tmp_path, timeout_s=1, allow_uncapped=True)
    assert res.status == "TIMEOUT"
    child = int(pidfile.read_text().strip())
    for _ in range(50):
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            break
        # a zombie child still answers kill(0); check its state
        try:
            state = Path(f"/proc/{child}/stat").read_text().rsplit(")", 1)[1].split()[0]
        except OSError:
            break
        if state == "Z":
            break
        await asyncio.sleep(0.1)
    else:
        os.kill(child, 9)
        pytest.fail("child process survived the timeout")


@pytest.mark.asyncio
async def test_run_within_timeout_is_not_timeout(tmp_path: Path, uncapped: None) -> None:
    res = await run_check(["sleep", "0.2"], root=tmp_path, timeout_s=5, allow_uncapped=True)
    assert res.status == "PASSED"


@pytest.mark.asyncio
async def test_lingering_background_children_are_killed_after_normal_exit(
    tmp_path: Path, uncapped: None
) -> None:
    pidfile = tmp_path / "bg.pid"
    script = f"sleep 60 >/dev/null 2>&1 </dev/null & echo $! > {pidfile}"
    res = await run_check(["sh", "-c", script], root=tmp_path, allow_uncapped=True)
    assert res.status == "PASSED"
    child = int(pidfile.read_text().strip())
    for _ in range(50):
        try:
            state = Path(f"/proc/{child}/stat").read_text().rsplit(")", 1)[1].split()[0]
        except OSError:
            break
        if state == "Z":
            break
        await asyncio.sleep(0.1)
    else:
        os.kill(child, 9)
        pytest.fail("background child survived the check run")


# --- global lock (Req 11.5: one Check_Run at a time) ---


@pytest.mark.asyncio
async def test_check_runs_are_serialised_across_projects(
    tmp_path: Path, uncapped: None
) -> None:
    log = tmp_path / "log.txt"
    code = (
        "import sys,time;"
        "n=sys.argv[1];"
        f"open({str(log)!r},'a').write('start '+n+'\\n');"
        "time.sleep(0.4);"
        f"open({str(log)!r},'a').write('end '+n+'\\n')"
    )
    proj_a = tmp_path / "a"
    proj_b = tmp_path / "b"
    proj_a.mkdir()
    proj_b.mkdir()
    await asyncio.gather(
        run_check([sys.executable, "-c", code, "A"], root=proj_a, allow_uncapped=True),
        run_check([sys.executable, "-c", code, "B"], root=proj_b, allow_uncapped=True),
    )
    lines = log.read_text().split("\n")[:-1]
    assert len(lines) == 4
    # no interleaving: each start is immediately followed by its own end
    assert lines[0].startswith("start") and lines[1] == lines[0].replace("start", "end")
    assert lines[2].startswith("start") and lines[3] == lines[2].replace("start", "end")


@pytest.mark.asyncio
async def test_lock_released_after_failure(tmp_path: Path, uncapped: None) -> None:
    first = await run_check(["false"], root=tmp_path, allow_uncapped=True)
    second = await run_check(["true"], root=tmp_path, allow_uncapped=True)
    assert first.status == "FAILED"
    assert second.status == "PASSED"


@pytest.mark.asyncio
async def test_lock_released_after_timeout(tmp_path: Path, uncapped: None) -> None:
    first = await run_check(["sleep", "30"], root=tmp_path, timeout_s=1, allow_uncapped=True)
    second = await asyncio.wait_for(
        run_check(["true"], root=tmp_path, allow_uncapped=True), 10
    )
    assert first.status == "TIMEOUT"
    assert second.status == "PASSED"


@pytest.mark.asyncio
async def test_refused_run_does_not_hold_the_lock(tmp_path: Path, uncapped: None) -> None:
    refused = await run_check(["true"], root=tmp_path)
    ok = await asyncio.wait_for(
        run_check(["true"], root=tmp_path, allow_uncapped=True), 10
    )
    assert refused.status == "REFUSED"
    assert ok.status == "PASSED"


# --------------------------------------------------------------------------
# run_check with a real systemd user scope (Req 11.5, 11.8)
# --------------------------------------------------------------------------


@pytest.fixture
def real_scope() -> None:
    if shutil.which("systemd-run") is None:
        pytest.skip("systemd-run not installed")
    probe = subprocess.run(
        ["systemd-run", "--user", "--scope", "-q", "true"], capture_output=True
    )
    if probe.returncode != 0:
        pytest.skip("cannot create a systemd user scope here")


@pytest.mark.asyncio
async def test_can_create_scope_true_with_systemd(real_scope: None) -> None:
    assert await checks.can_create_scope() is True


@pytest.mark.asyncio
async def test_capped_run_passes_and_captures_output(tmp_path: Path, real_scope: None) -> None:
    res = await run_check(
        [sys.executable, "-c", "print('capped ok')"], root=tmp_path, timeout_s=60
    )
    assert res.status == "PASSED"
    assert res.exit_code == 0
    assert b"capped ok" in res.stdout


@pytest.mark.asyncio
async def test_capped_run_failed_exit_code(tmp_path: Path, real_scope: None) -> None:
    res = await run_check(
        [sys.executable, "-c", "import sys; sys.exit(5)"], root=tmp_path, timeout_s=60
    )
    assert res.status == "FAILED"
    assert res.exit_code == 5


@pytest.mark.asyncio
async def test_capped_run_applies_memory_limit(tmp_path: Path, real_scope: None) -> None:
    script = (
        "cg=$(cut -d: -f3 /proc/self/cgroup); cat /sys/fs/cgroup$cg/memory.max"
    )
    limit = 512 * 1024 * 1024
    res = await run_check(
        ["sh", "-c", script], root=tmp_path, timeout_s=60, memory_bytes=limit
    )
    if res.status != "PASSED":
        pytest.skip("cgroup memory.max not readable here")
    assert res.stdout.decode().strip() == str(limit)


@pytest.mark.asyncio
async def test_capped_run_over_memory_is_out_of_memory(tmp_path: Path, real_scope: None) -> None:
    hog = "b = bytearray(400*1024*1024)\nfor i in range(0, len(b), 4096): b[i] = 1"
    res = await run_check(
        [sys.executable, "-c", hog],
        root=tmp_path, timeout_s=60, memory_bytes=64 * 1024 * 1024,
    )
    assert res.status == "OUT_OF_MEMORY"


@pytest.mark.asyncio
async def test_capped_run_timeout(tmp_path: Path, real_scope: None) -> None:
    res = await run_check(["sleep", "30"], root=tmp_path, timeout_s=2)
    assert res.status == "TIMEOUT"
    assert res.exit_code is None
