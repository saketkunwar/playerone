"""Task 7.2: symlink and unreadable skip reasons (Req 12.4)."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest

from capme.sources.extract import REASON_SYMLINK, REASON_UNREADABLE
from capme.sources.indexer import ScanConfig, SourceFolder, scan_folders
from capme.sources.store import LocalFileSourceStore

PID = "00000000-0000-4000-8000-0000000000bb"


def _scan(tmp: Path, root: Path) -> tuple[LocalFileSourceStore, dict[str, str]]:
    store = LocalFileSourceStore(PID, tmp / "data" / "sources", tmp / "l4.db")
    asyncio.run(scan_folders(store, [SourceFolder(root)], ScanConfig()))
    return store, {s.path: s.reason for s in asyncio.run(store.skips())}


def test_symlinked_file_is_skipped_with_symlink_reason(tmp_path: Path) -> None:
    root = tmp_path / "s"
    root.mkdir()
    (root / "real.txt").write_text("hello")
    outside = tmp_path / "outside.txt"
    outside.write_text("secret")
    (root / "link.txt").symlink_to(outside)
    store, skips = _scan(tmp_path, root)
    assert skips == {"link.txt": REASON_SYMLINK}
    assert list(asyncio.run(store.load_titles())) == ["real.txt"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file modes")
def test_unreadable_file_is_skipped_with_unreadable_reason(tmp_path: Path) -> None:
    root = tmp_path / "s"
    root.mkdir()
    (root / "ok.txt").write_text("fine")
    locked = root / "locked.txt"
    locked.write_text("nope")
    locked.chmod(0)
    try:
        store, skips = _scan(tmp_path, root)
    finally:
        locked.chmod(0o644)
    assert skips == {"locked.txt": REASON_UNREADABLE}
    assert list(asyncio.run(store.load_titles())) == ["ok.txt"]
