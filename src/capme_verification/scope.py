"""Builder path-scope check (design "Path-scope check", V-2, V-6; Req 4.10, 24.24, 24.40).

A path is out of scope when any of these holds:
  * it is under ``tests/properties/`` (always forbidden for the Builder);
  * it is not under ``src/`` or ``tests/unit/``, and not (under ``transport/``
    with the ``transport-layer`` tag);
  * it is under ``src/capme_verification/`` without the ``verification-layer`` tag.
"""
from __future__ import annotations

import posixpath
from collections.abc import Collection, Iterable
from pathlib import Path

from capme_verification import snapshots

TRANSPORT_TAG = "transport-layer"
VERIFICATION_TAG = "verification-layer"

_PROPERTIES = "tests/properties"
_ALLOWED = ("src", "tests/unit")
_TRANSPORT = "transport"
_VERIFICATION_PKG = "src/capme_verification"


def _norm(path: str) -> str:
    p = posixpath.normpath(path.replace("\\", "/"))
    while p.startswith("./"):
        p = p[2:]
    return p.lstrip("/") if p.startswith("/") else p


def _under(path: str, prefix: str) -> bool:
    return path.startswith(prefix + "/")


def is_out_of_scope(path: str, tags: Collection[str]) -> bool:
    p = _norm(path)
    if p == ".." or p.startswith("../") or p == ".":
        return True
    if _under(p, _PROPERTIES):
        return True
    if _under(p, _VERIFICATION_PKG):
        return VERIFICATION_TAG not in tags
    if any(_under(p, a) for a in _ALLOWED):
        return False
    if _under(p, _TRANSPORT) and TRANSPORT_TAG in tags:
        return False
    return True


def out_of_scope(paths: Iterable[str], tags: Collection[str]) -> list[str]:
    """Sorted, de-duplicated paths that the Builder may not touch for a task with ``tags``."""
    return sorted({p for p in paths if is_out_of_scope(p, tags)})


def check_range(repo: Path, base: str, head: str, tags: Collection[str]) -> list[str]:
    """Out-of-scope paths changed in ``base..head`` (old and new paths of renames, deletions)."""
    return out_of_scope(snapshots.changed_paths(repo, base, head), tags)


def reason(oos: Iterable[str]) -> str | None:
    """Gate_Status_File reason / log note for violations, or None when clean."""
    items = sorted(set(oos))
    return f"out_of_scope: {', '.join(items)}" if items else None
