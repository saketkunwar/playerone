"""Working-tree snapshots, ``refs/capme/*``, temporary worktrees and diff maps.

Design "Snapshots and refs (V-2)". Snapshots are commits built from a private
index file, so the user's index, branch and files are never touched. No LLM calls.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

REF_ROOT = "refs/capme"
PIPELINE_OWNED_PATHS: tuple[str, ...] = ("verification/", "tests/properties/", ".kiro/")

# Tool-generated cache artifacts: never part of a snapshot or of a changed-path list.
ARTIFACT_DIRS: tuple[str, ...] = ("__pycache__", ".pytest_cache", ".hypothesis")
ARTIFACT_SUFFIXES: tuple[str, ...] = (".pyc", ".pyo")
_ARTIFACT_EXCLUDES: tuple[str, ...] = (
    *(f":(exclude,glob)**/{d}/**" for d in ARTIFACT_DIRS),
    *(f":(exclude,glob)**/*{x}" for x in ARTIFACT_SUFFIXES),
)
_IDENTITY = {
    "GIT_AUTHOR_NAME": "capme",
    "GIT_AUTHOR_EMAIL": "capme@localhost",
    "GIT_COMMITTER_NAME": "capme",
    "GIT_COMMITTER_EMAIL": "capme@localhost",
}
_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def is_artifact(path: str) -> bool:
    """True for bytecode and test-tool cache files (``__pycache__/``, ``*.pyc``, ``.pytest_cache/``,
    ``.hypothesis/``), at any depth."""
    parts = path.replace("\\", "/").split("/")
    return bool(set(parts[:-1]) & set(ARTIFACT_DIRS)) or parts[-1].endswith(ARTIFACT_SUFFIXES)


class GitError(RuntimeError):
    """A git command failed. The message carries the command and its stderr."""


def _git(
    repo: Path,
    *args: str,
    env: dict[str, str] | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    full_env = {**os.environ, **_IDENTITY, **(env or {})}
    proc = subprocess.run(
        ["git", "-c", "core.quotepath=off", *args],
        cwd=repo,
        env=full_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if check and proc.returncode != 0:
        raise GitError(f"git {' '.join(args)} failed ({proc.returncode}): {proc.stderr.strip()}")
    return proc


# ---------------------------------------------------------------- ref names


def snap_ref(task_id: str, attempt: int, label: Literal["base", "head"]) -> str:
    return f"{REF_ROOT}/snap/{task_id}/{attempt}/{label}"


def stubs_ref(task_id: str) -> str:
    return f"{REF_ROOT}/stubs/{task_id}"


def prefix_ref(task_id: str) -> str:
    return f"{REF_ROOT}/prefix/{task_id}"


# ---------------------------------------------------------------- refs


def resolve(repo: Path, rev: str) -> str | None:
    """Full commit id for ``rev``, or None when it does not resolve."""
    proc = _git(repo, "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}", check=False)
    out = proc.stdout.strip()
    return out if proc.returncode == 0 and out else None


def ref_exists(repo: Path, ref: str) -> bool:
    return resolve(repo, ref) is not None


def update_ref(repo: Path, ref: str, commit: str) -> None:
    if not ref.startswith(f"{REF_ROOT}/"):
        raise ValueError(f"refuse to write outside {REF_ROOT}/: {ref}")
    _git(repo, "update-ref", ref, commit)


def set_ref_once(repo: Path, ref: str, commit: str) -> bool:
    """Set ``ref`` only when absent (stubs and prefix refs never move). True if set."""
    if ref_exists(repo, ref):
        return False
    update_ref(repo, ref, commit)
    return True


def delete_ref(repo: Path, ref: str) -> None:
    if not ref.startswith(f"{REF_ROOT}/"):
        raise ValueError(f"refuse to delete outside {REF_ROOT}/: {ref}")
    _git(repo, "update-ref", "-d", ref)


# ---------------------------------------------------------------- snapshots


def take(repo: Path, label: str) -> str:
    """Record the whole working tree as a commit and return its id.

    Uses a private index; the user's index, branch and files are unchanged.
    Tracked and untracked files are included (honouring .gitignore), and the
    pipeline-owned paths are added even if ignored. Bytecode and test-tool caches
    (``is_artifact``) are never added.
    """
    repo = Path(repo)
    head = resolve(repo, "HEAD")
    fd, idx = tempfile.mkstemp(prefix="capme-index-")
    os.close(fd)
    os.unlink(idx)  # git must create the index itself
    env = {"GIT_INDEX_FILE": idx}
    try:
        if head is not None:
            _git(repo, "read-tree", head, env=env)
        _git(repo, "add", "-A", "--", ".", *_ARTIFACT_EXCLUDES, env=env)
        owned = [p for p in PIPELINE_OWNED_PATHS if (repo / p).exists()]
        if owned:
            _git(repo, "add", "-f", "--", *owned, *_ARTIFACT_EXCLUDES, env=env)
        tree = _git(repo, "write-tree", env=env).stdout.strip()
        parents = ["-p", head] if head is not None else []
        return _git(
            repo, "commit-tree", tree, *parents, "-m", f"capme snapshot {label}", env=env
        ).stdout.strip()
    finally:
        for p in (idx, idx + ".lock"):
            try:
                os.unlink(p)
            except FileNotFoundError:
                pass


def take_and_record(repo: Path, task_id: str, attempt: int, label: Literal["base", "head"]) -> str:
    """Snapshot the tree and store it at ``refs/capme/snap/<task>/<n>/<label>``."""
    commit = take(repo, f"{task_id}/{attempt}/{label}")
    update_ref(repo, snap_ref(task_id, attempt, label), commit)
    return commit


# ---------------------------------------------------------------- worktrees


@contextmanager
def temp_worktree(repo: Path, rev: str) -> Iterator[Path]:
    """Check out ``rev`` (detached) in a temporary worktree and remove it on exit."""
    repo = Path(repo)
    parent = Path(tempfile.mkdtemp(prefix="capme-wt-"))
    path = parent / "wt"
    try:
        _git(repo, "worktree", "add", "--detach", str(path), rev)
        try:
            yield path
        finally:
            _git(repo, "worktree", "remove", "--force", str(path), check=False)
            _git(repo, "worktree", "prune", check=False)
    finally:
        shutil.rmtree(parent, ignore_errors=True)


# ---------------------------------------------------------------- diffs


def changed_lines(repo: Path, base: str, head: str) -> dict[str, set[int]]:
    """Added or modified line numbers in ``head``, per path.

    Parses hunk headers of ``git diff -U0 --no-renames base head``. Pure
    deletions contribute no lines; files deleted in ``head`` are omitted.
    """
    out = _git(Path(repo), "diff", "-U0", "--no-renames", "--no-color", base, head).stdout
    result: dict[str, set[int]] = {}
    current: str | None = None
    for line in out.splitlines():
        if line.startswith("+++ "):
            target = line[4:].split("\t")[0]
            if target == "/dev/null":
                current = None
            else:
                current = target[2:] if target.startswith("b/") else target
                if len(current) >= 2 and current[0] == '"' and current[-1] == '"':
                    current = current[1:-1]
        elif line.startswith("@@") and current is not None:
            m = _HUNK.match(line)
            if m is None:
                continue
            start = int(m.group(1))
            count = 1 if m.group(2) is None else int(m.group(2))
            if count > 0:
                result.setdefault(current, set()).update(range(start, start + count))
    return result


def changed_paths(repo: Path, base: str, head: str) -> set[str]:
    """Every path touched by ``base..head``: old and new path of renames, and deletions.
    Cache artifacts (``is_artifact``) are left out."""
    out = _git(
        Path(repo), "diff", "--name-status", "-M", "-z", "--no-color", base, head
    ).stdout
    fields = out.split("\0")
    paths: set[str] = set()
    i = 0
    while i < len(fields) and fields[i]:
        status = fields[i][0]
        if status in ("R", "C"):
            paths.update(f for f in fields[i + 1 : i + 3] if f)
            i += 3
        else:
            if fields[i + 1]:
                paths.add(fields[i + 1])
            i += 2
    return {p for p in paths if not is_artifact(p)}
