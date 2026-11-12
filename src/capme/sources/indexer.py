"""Incremental scan of Source_Folders into a SourceStore (Req 12.2 to 12.5, 12.7, 12.9).

Folders are only listed, stat-ed and read (``open(..., "rb")``); nothing in them is written,
moved or deleted. A file whose size and modification time match the last scan is not read again.
A changed file is extracted and hashed; if the hash differs the store gets a new snapshot and
the title moves to it (earlier snapshots stay).
"""

from __future__ import annotations

import asyncio
import fnmatch
import os
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from capme.hitl.scopes import CriticalScope
from capme.sources.extract import (
    DEFAULT_CODE_EXTENSIONS,
    PDF_EXTENSION,
    REASON_PROJECT_FULL,
    REASON_SYMLINK,
    REASON_TOO_LARGE,
    REASON_UNREADABLE,
    TEXT_EXTENSIONS,
    SkipFile,
    extract,
)
from capme.sources.store import (
    LocalFileSourceStore,
    ScanEntry,
    SkipRecord,
    source_id_of,
)

ALWAYS_SKIPPED_DIRS = frozenset({".git", "node_modules"})
DEFAULT_FILE_MAX = 20 * 1024**2
DEFAULT_PROJECT_MAX = 2 * 1024**3


@dataclass(frozen=True)
class SourceFolder:
    path: Path
    label: str = ""


@dataclass(frozen=True)
class ScanConfig:
    code_extensions: frozenset[str] = DEFAULT_CODE_EXTENSIONS
    ignore_patterns: tuple[str, ...] = ()
    critical_scopes: tuple[str, ...] = ()  # patterns relative to ``project_root``
    project_root: Path | None = None
    file_max: int = DEFAULT_FILE_MAX
    project_max: int = DEFAULT_PROJECT_MAX

    @property
    def extensions(self) -> frozenset[str]:
        return TEXT_EXTENSIONS | frozenset(e.lower() for e in self.code_extensions) | {PDF_EXTENSION}


@dataclass
class ScanReport:
    indexed: list[str] = field(default_factory=list)  # titles with a new snapshot
    unchanged: list[str] = field(default_factory=list)
    skipped: list[SkipRecord] = field(default_factory=list)


def title_for(folders: Sequence[SourceFolder], folder: SourceFolder, rel: str) -> str:
    """Path relative to the folder, prefixed by the folder label when there are several."""
    return f"{folder.label}/{rel}" if len(folders) > 1 else rel


def is_ignored(rel: str, patterns: Iterable[str]) -> bool:
    parts = rel.split("/")
    for raw in patterns:
        pat = raw.strip().rstrip("/")
        if not pat or pat.startswith("#"):
            continue
        pat = pat.lstrip("/")
        if fnmatch.fnmatchcase(rel, pat) or any(fnmatch.fnmatchcase(p, pat) for p in parts):
            return True
    return False


def _covers(pattern: tuple[str, ...], target: tuple[str, ...], i: int = 0, j: int = 0) -> bool:
    """True when ``pattern`` matches a leading part of ``target`` (the scope's subtree)."""
    if i == len(pattern):
        return True
    head = pattern[i]
    if head == "**":
        return _covers(pattern, target, i + 1, j) or (
            j < len(target) and _covers(pattern, target, i, j + 1)
        )
    if j == len(target):
        return False
    if head == "*" or head == target[j]:
        return _covers(pattern, target, i + 1, j + 1)
    return False


def _relative_to_root(path: Path, root: Path | None) -> tuple[str, ...] | None:
    if root is None:
        return None
    try:
        rel = path.resolve().relative_to(root.resolve())
    except ValueError:
        return None
    return tuple(rel.parts)


class _Walker:
    def __init__(self, folders: Sequence[SourceFolder], config: ScanConfig) -> None:
        self.folders = folders
        self.config = config
        self.scopes = [CriticalScope(p).pattern.split("/") for p in config.critical_scopes]

    def _scopes_for(self, folder: SourceFolder) -> list[tuple[str, ...]]:
        """Critical scopes that apply inside ``folder``: all except those that contain it."""
        base = _relative_to_root(folder.path, self.config.project_root)
        if base is None:
            return []
        return [tuple(s) for s in self.scopes if not _covers(tuple(s), base)]

    def files(self, folder: SourceFolder) -> list[tuple[str, Path]]:
        """(relative posix path, absolute path) for candidate files, sorted."""
        scopes = self._scopes_for(folder)
        base = _relative_to_root(folder.path, self.config.project_root) or ()
        out: list[tuple[str, Path]] = []
        for dirpath, dirnames, filenames in os.walk(folder.path):
            here = Path(dirpath)
            rel_dir = here.relative_to(folder.path).as_posix()
            rel_dir = "" if rel_dir == "." else rel_dir

            def blocked(name: str, rel_dir: str = rel_dir) -> bool:
                rel = f"{rel_dir}/{name}" if rel_dir else name
                if is_ignored(rel, self.config.ignore_patterns):
                    return True
                target = (*base, *PurePosixPath(rel).parts)
                return any(_covers(s, target) for s in scopes)

            dirnames[:] = sorted(
                d for d in dirnames if d not in ALWAYS_SKIPPED_DIRS and not blocked(d)
            )
            for name in sorted(filenames):
                if not blocked(name):
                    out.append((f"{rel_dir}/{name}" if rel_dir else name, here / name))
        return out


def _read_file(path: Path) -> bytes:
    with path.open("rb") as f:
        return f.read()


async def scan_folders(
    store: LocalFileSourceStore,
    folders: Sequence[SourceFolder],
    config: ScanConfig | None = None,
) -> ScanReport:
    """Index the folders into ``store``; record skips and scan state."""
    cfg = config or ScanConfig()
    labels = [f.label for f in folders]
    if len(folders) > 1 and (any(not lb for lb in labels) or len(set(labels)) != len(labels)):
        raise ValueError("with several Source_Folders every folder needs a distinct label")
    walker = _Walker(folders, cfg)
    previous = await store.scan_entries()
    report = ScanReport()
    entries: dict[str, ScanEntry] = {}
    total = 0
    extensions = cfg.extensions
    for folder in folders:
        candidates = await asyncio.to_thread(walker.files, folder)
        for rel, abs_path in candidates:
            ext = PurePosixPath(rel).suffix.lower()
            if ext not in extensions:
                continue
            title = title_for(folders, folder, rel)
            try:
                if abs_path.is_symlink():
                    report.skipped.append(SkipRecord(title, REASON_SYMLINK))
                    continue
                st = abs_path.stat()
            except OSError:
                report.skipped.append(SkipRecord(title, REASON_UNREADABLE))
                continue
            if st.st_size > cfg.file_max:
                report.skipped.append(SkipRecord(title, REASON_TOO_LARGE))
                continue
            if total + st.st_size > cfg.project_max:
                report.skipped.append(SkipRecord(title, REASON_PROJECT_FULL))
                continue
            prior = previous.get(title)
            if prior is not None and prior.size == st.st_size and prior.mtime_ns == st.st_mtime_ns:
                entries[title] = prior
                total += st.st_size
                report.unchanged.append(title)
                continue
            try:
                data = await asyncio.to_thread(_read_file, abs_path)
            except OSError:
                report.skipped.append(SkipRecord(title, REASON_UNREADABLE))
                continue
            try:
                extracted = await asyncio.to_thread(extract, data, ext)
            except SkipFile as skip:
                report.skipped.append(SkipRecord(title, skip.reason))
                continue
            sid = source_id_of(extracted.text.encode("utf-8"))
            entries[title] = ScanEntry(st.st_size, st.st_mtime_ns, sid)
            total += st.st_size
            if prior is not None and prior.source_id == sid:
                report.unchanged.append(title)
                continue
            await store.register(
                title, extracted.text, kind=extracted.kind, origin_path=str(abs_path)
            )
            report.indexed.append(title)
    await store.save_scan(entries, report.skipped)
    return report
