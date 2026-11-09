"""Unit tests for snapshots.py and scope.py. All git work happens in temporary repos."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from capme_verification import scope, snapshots


def _run(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True
    ).stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "repo"
    r.mkdir()
    _run(r, "init", "-q")
    _run(r, "config", "user.email", "t@t")
    _run(r, "config", "user.name", "t")
    (r / ".gitignore").write_text("verification/\n")
    (r / "src").mkdir()
    (r / "src" / "a.py").write_text("one\ntwo\nthree\n")
    _run(r, "add", "-A")
    _run(r, "commit", "-qm", "init")
    return r


def test_take_does_not_depend_on_commit_signing(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``commit-tree`` signs only with ``-S``, so a global ``commit.gpgsign=true`` must not matter."""
    cfg = tmp_path / "signing.gitconfig"
    cfg.write_text("[commit]\n\tgpgsign = true\n[gpg]\n\tprogram = /bin/false\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    snap = snapshots.take(repo, "signed")
    assert "gpgsig" not in _run(repo, "cat-file", "commit", snap)


def test_take_does_not_touch_index_or_branch(repo: Path) -> None:
    (repo / "src" / "new.py").write_text("x\n")
    (repo / "verification").mkdir()
    (repo / "verification" / "gate.json").write_text("{}")
    head_before = _run(repo, "rev-parse", "HEAD")
    status_before = _run(repo, "status", "--porcelain")
    snap = snapshots.take(repo, "t")
    assert _run(repo, "rev-parse", "HEAD") == head_before
    assert _run(repo, "status", "--porcelain") == status_before
    files = _run(repo, "ls-tree", "-r", "--name-only", snap).split()
    assert "src/new.py" in files
    assert "verification/gate.json" in files  # ignored but pipeline-owned


def test_refs_record_and_set_once(repo: Path) -> None:
    base = snapshots.take_and_record(repo, "2.3", 1, "base")
    assert snapshots.resolve(repo, "refs/capme/snap/2.3/1/base") == base
    assert snapshots.set_ref_once(repo, snapshots.prefix_ref("2.3"), base)
    (repo / "src" / "b.py").write_text("b\n")
    other = snapshots.take(repo, "o")
    assert not snapshots.set_ref_once(repo, snapshots.prefix_ref("2.3"), other)
    assert snapshots.resolve(repo, snapshots.prefix_ref("2.3")) == base
    with pytest.raises(ValueError):
        snapshots.update_ref(repo, "refs/heads/main", base)


def test_changed_lines_and_paths(repo: Path) -> None:
    base = snapshots.take(repo, "base")
    (repo / "src" / "a.py").write_text("one\nTWO\nthree\nfour\n")
    (repo / "src" / "c.py").write_text("c1\nc2\n")
    head = snapshots.take(repo, "head")
    lines = snapshots.changed_lines(repo, base, head)
    assert lines == {"src/a.py": {2, 4}, "src/c.py": {1, 2}}
    assert snapshots.changed_paths(repo, base, head) == {"src/a.py", "src/c.py"}


def test_pure_deletion_has_no_lines_and_deleted_file_is_a_path(repo: Path) -> None:
    (repo / "src" / "d.py").write_text("d\n")
    _run(repo, "add", "-A")
    _run(repo, "commit", "-qm", "d")
    base = snapshots.take(repo, "base")
    (repo / "src" / "a.py").write_text("one\nthree\n")
    (repo / "src" / "d.py").unlink()
    head = snapshots.take(repo, "head")
    assert snapshots.changed_lines(repo, base, head) == {}
    assert snapshots.changed_paths(repo, base, head) == {"src/a.py", "src/d.py"}


def test_rename_reports_old_and_new(repo: Path) -> None:
    (repo / "transport").mkdir()
    (repo / "transport" / "t.py").write_text("line\n" * 20)
    _run(repo, "add", "-A")
    _run(repo, "commit", "-qm", "t")
    base = snapshots.take(repo, "base")
    (repo / "transport" / "t.py").rename(repo / "src" / "t.py")
    head = snapshots.take(repo, "head")
    paths = snapshots.changed_paths(repo, base, head)
    assert paths == {"transport/t.py", "src/t.py"}
    assert scope.check_range(repo, base, head, []) == ["transport/t.py"]
    assert scope.check_range(repo, base, head, ["transport-layer"]) == []


def test_temp_worktree_is_removed_and_isolated(repo: Path) -> None:
    snap = snapshots.take(repo, "s")
    with snapshots.temp_worktree(repo, snap) as wt:
        assert (wt / "src" / "a.py").exists()
        (wt / "src" / "a.py").write_text("mutant\n")
        kept = wt
    assert not kept.exists()
    assert (repo / "src" / "a.py").read_text() == "one\ntwo\nthree\n"
    assert len(_run(repo, "worktree", "list").strip().splitlines()) == 1


@pytest.mark.parametrize(
    ("path", "tags", "oos"),
    [
        ("src/capme/x.py", [], False),
        ("tests/unit/python/t.py", [], False),
        ("tests/properties/python/2.3/t.py", [], True),
        ("tests/properties/python/2.3/t.py", ["locked-tests"], True),
        ("verification/gate_status.json", [], True),
        (".kiro/hooks/x.json", [], True),
        ("transport/a.py", [], True),
        ("transport/a.py", ["transport-layer"], False),
        ("src/capme_verification/scope.py", [], True),
        ("src/capme_verification/scope.py", ["verification-layer"], False),
        ("src/capme_verification/scope.py", ["transport-layer"], True),
        ("src/capme_verification_x/a.py", [], False),
        ("tests/other/a.py", [], True),
        ("README.md", [], True),
        ("./src/../verification/x", [], True),
        ("src/../tests/properties/x.py", [], True),
        ("../outside", ["transport-layer"], True),
    ],
)
def test_is_out_of_scope(path: str, tags: list[str], oos: bool) -> None:
    assert scope.is_out_of_scope(path, tags) is oos


def test_out_of_scope_and_reason() -> None:
    bad = scope.out_of_scope(["src/a.py", "verification/x", ".kiro/y", "verification/x"], [])
    assert bad == [".kiro/y", "verification/x"]
    assert scope.reason(bad) == "out_of_scope: .kiro/y, verification/x"
    assert scope.reason([]) is None
