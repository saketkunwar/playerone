"""Work_Diff: snapshot a Project_Root and diff it after an Agent_Turn."""

from __future__ import annotations

import difflib
import hashlib
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_FILE_LIMIT = 20_000
DEFAULT_BYTE_LIMIT = 512 * 1024 * 1024
MAX_DIFF_FILE_BYTES = 1024 * 1024

Identity = tuple[str, str]  # (kind, digest or link target)


@dataclass(frozen=True)
class Snapshot:
    root: str
    is_git: bool
    head: str | None = None
    status: str = ""
    files: dict[str, Identity] = field(default_factory=dict)
    sizes: dict[str, int] = field(default_factory=dict)
    mtimes: dict[str, float] = field(default_factory=dict)
    texts: dict[str, str] = field(default_factory=dict)
    deleted: frozenset[str] = frozenset()  # git mode: tracked paths missing from the work tree
    available: bool = True
    reason: str = ""


@dataclass(frozen=True)
class Change:
    path: str
    kind: str  # ADDED | MODIFIED | DELETED


@dataclass(frozen=True)
class WorkDiff:
    available: bool
    changes: tuple[Change, ...] = ()
    unified_diff: str = ""
    reason: str = ""

    @property
    def paths(self) -> set[str]:
        return {c.path for c in self.changes}


def workdiff_title(agent_session_id: str, turn_index: int) -> str:
    return f"workdiff/{agent_session_id}/{turn_index}"


def _git(root: Path, *args: str) -> str | None:
    try:
        out = subprocess.run(
            ["git", *args], cwd=root, capture_output=True, check=True, timeout=60
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.decode("utf-8", "surrogateescape")


def _git_bytes(root: Path, *args: str) -> bytes | None:
    try:
        out = subprocess.run(["git", *args], cwd=root, capture_output=True, check=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout


def _paths(listing: str | None) -> set[str]:
    return {p for p in (listing or "").split("\0") if p}


def _head_content(root: Path, head: str | None, rel: str) -> tuple[Identity | None, str | None]:
    """Identity and UTF-8 text (when small enough) of `rel` as committed in `head`."""
    if head is None:
        return None, None
    tree = _git_bytes(root, "ls-tree", "-z", head, "--", rel)
    if not tree:
        return None, None
    meta = tree.split(b"\0", 1)[0].split(b"\t", 1)[0].split()
    if len(meta) != 3 or meta[1] != b"blob":
        return None, None
    blob = _git_bytes(root, "cat-file", "blob", meta[2].decode())
    if blob is None:
        return None, None
    if meta[0] == b"120000":
        return ("link", blob.decode("utf-8", "surrogateescape")), None
    ident: Identity = ("file", hashlib.sha256(blob).hexdigest())
    if len(blob) > MAX_DIFF_FILE_BYTES:
        return ident, None
    try:
        return ident, blob.decode("utf-8")
    except UnicodeDecodeError:
        return ident, None


def _is_git_root(root: Path) -> bool:
    return _git(root, "rev-parse", "--is-inside-work-tree") is not None and (
        (_git(root, "rev-parse", "--is-inside-work-tree") or "").strip() == "true"
    )


def _identity(path: Path) -> Identity | None:
    try:
        if path.is_symlink():
            return ("link", os.readlink(path))
        if not path.is_file():
            return None
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
        return ("file", digest.hexdigest())
    except OSError:
        return None


def _text(path: Path) -> str | None:
    try:
        if path.is_symlink() or path.stat().st_size > MAX_DIFF_FILE_BYTES:
            return None
        return path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _record(snap_files: dict[str, Identity], texts: dict[str, str], root: Path, rel: str) -> int:
    path = root / rel
    ident = _identity(path)
    if ident is None:
        return 0
    snap_files[rel] = ident
    text = _text(path)
    if text is not None:
        texts[rel] = text
    try:
        return path.lstat().st_size
    except OSError:
        return 0


def snapshot(
    root: Path | str,
    *,
    file_limit: int = DEFAULT_FILE_LIMIT,
    byte_limit: int = DEFAULT_BYTE_LIMIT,
) -> Snapshot:
    root = Path(root)
    files: dict[str, Identity] = {}
    texts: dict[str, str] = {}
    if _is_git_root(root):
        head = (_git(root, "rev-parse", "HEAD") or "").strip() or None
        status = _git(root, "status", "--porcelain", "-z", "--untracked-files=all") or ""
        others = _paths(_git(root, "ls-files", "-z", "--others", "--exclude-standard"))
        if head is not None:
            # Tracked paths whose work-tree content differs from HEAD (staged or not).
            tracked = _paths(_git(root, "diff", "--relative", "--no-renames", "--name-only", "-z", head))
        else:
            tracked = _paths(_git(root, "ls-files", "-z", "--cached"))
        deleted: set[str] = set()
        for rel in sorted(tracked | others):
            _record(files, texts, root, rel)
            if rel in tracked and rel not in files:
                deleted.add(rel)
        return Snapshot(
            str(root), True, head, status, files=files, texts=texts, deleted=frozenset(deleted)
        )

    sizes: dict[str, int] = {}
    mtimes: dict[str, float] = {}
    total = 0
    count = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(filenames):
            path = Path(dirpath) / name
            rel = path.relative_to(root).as_posix()
            count += 1
            try:
                st = path.lstat()
            except OSError:
                continue
            total += st.st_size
            if count > file_limit or total > byte_limit:
                return Snapshot(
                    str(root), False, available=False,
                    reason=f"file limit exceeded ({file_limit} files / {byte_limit} bytes)",
                )
            _record(files, texts, root, rel)
            if rel in files:
                sizes[rel] = st.st_size
                mtimes[rel] = st.st_mtime
    return Snapshot(str(root), False, files=files, sizes=sizes, mtimes=mtimes, texts=texts)


def _unified(rel: str, old: str | None, new: str | None) -> str:
    return "".join(
        difflib.unified_diff(
            (old or "").splitlines(keepends=True),
            (new or "").splitlines(keepends=True),
            fromfile=f"a/{rel}" if old is not None else "/dev/null",
            tofile=f"b/{rel}" if new is not None else "/dev/null",
        )
    )


def compute_work_diff(
    before: Snapshot,
    root: Path | str | None = None,
    *,
    file_limit: int = DEFAULT_FILE_LIMIT,
    byte_limit: int = DEFAULT_BYTE_LIMIT,
) -> WorkDiff:
    if not before.available:
        return WorkDiff(False, reason=before.reason or "snapshot unavailable")
    root_path = Path(root if root is not None else before.root)
    after = snapshot(root_path, file_limit=file_limit, byte_limit=byte_limit)
    if not after.available:
        return WorkDiff(False, reason=after.reason)
    if before.is_git != after.is_git:
        return WorkDiff(False, reason="repository type changed during the turn")

    head_changed = before.is_git and before.head != after.head
    paths = set(before.files) | set(after.files)
    if before.is_git:
        paths |= before.deleted | after.deleted
        if head_changed and before.head is not None and after.head is not None:
            paths |= _paths(
                _git(root_path, "diff", "--relative", "--no-renames", "--name-only", "-z",
                     before.head, after.head)
            )

    def state(snap: Snapshot, rel: str) -> tuple[Identity | None, str | None]:
        if rel in snap.files:
            return snap.files[rel], snap.texts.get(rel)
        if not snap.is_git or rel in snap.deleted:
            return None, None
        # Git mode lists only paths that differ from HEAD, so any other path equals HEAD.
        return _head_content(root_path, snap.head, rel)

    changes: list[Change] = []
    parts: list[str] = []
    for rel in sorted(paths):
        (old, old_text), (new, new_text) = state(before, rel), state(after, rel)
        if old == new:
            continue
        kind = "ADDED" if old is None else "DELETED" if new is None else "MODIFIED"
        changes.append(Change(rel, kind))
        if (old is not None and old[0] != "file") or (new is not None and new[0] != "file"):
            continue
        if (old is not None and old_text is None) or (new is not None and new_text is None):
            continue  # binary or over 1 MiB: reported, no text diff
        parts.append(_unified(rel, old_text, new_text))
    reason = "HEAD changed during the turn" if head_changed else ""
    return WorkDiff(True, tuple(changes), "".join(parts), reason)


compute_diff = compute_work_diff
