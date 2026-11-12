"""Harness hash lock (design "Information barrier", mechanism (b); Req 24.3).

``lock_harness`` records the SHA-256 of every file the Verifier_Compiler wrote for a
task, plus the shared helpers, in ``verification/harness_hashes.json`` (v2):
``{"<spec>/<task_id>": [{path, sha256}], "_shared": [{path, sha256}]}``. Code passes tasks as
refs (``capme_verification.specs``): the bare id for the engine spec, ``<spec>/<id>`` otherwise,
so the harness directory of a non-engine task gets the added ``<spec>`` segment (Req 24.5). It never writes a
harness file itself and makes no LLM calls.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from capme_verification.gate_status import StateFileError, read_json, write_json_atomic
from capme_verification.schemas import HarnessFile, Language, LockHarnessOut
from capme_verification.specs import SHARED_KEY, ensure_v2, key_to_ref, migrate_hashes_doc, ref_to_key

HASHES_PATH = "verification/harness_hashes.json"

LANGUAGE_DIRS: dict[Language, str] = {
    "python": "tests/properties/python",
    "typescript": "tests/properties/desktop",
    "kotlin": "tests/properties/android",
}
SHARED_FILES: tuple[str, ...] = (
    "tests/properties/python/conftest.py",
    "tests/properties/desktop/_telemetry.ts",
    "tests/properties/android/CapmeProp.kt",
)
_IGNORED_PARTS = frozenset(
    {"__pycache__", ".pytest_cache", ".hypothesis", "node_modules", ".gradle", "build"}
)
_IGNORED_SUFFIXES = (".pyc", ".pyo")


class HarnessLockError(RuntimeError):
    """No harness file exists for the task, or the hash file is unusable."""


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def task_dirs(task_id: str) -> dict[Language, str]:
    return {lang: f"{base}/{task_id}" for lang, base in LANGUAGE_DIRS.items()}


def language_of(path: str) -> Language | None:
    for lang, base in LANGUAGE_DIRS.items():
        if path.startswith(base + "/"):
            return lang
    return None


def list_task_files(root: Path, task_id: str) -> list[str]:
    """Sorted repo-relative POSIX paths of every file under the task's harness directories."""
    found: list[str] = []
    for rel_dir in task_dirs(task_id).values():
        base = root / rel_dir
        if not base.is_dir():
            continue
        for p in base.rglob("*"):
            if not p.is_file():
                continue
            rel_parts = p.relative_to(root).parts
            if _IGNORED_PARTS.intersection(rel_parts) or p.name.endswith(_IGNORED_SUFFIXES):
                continue
            found.append("/".join(rel_parts))
    return sorted(found)


def _entries(root: Path, paths: list[str]) -> list[dict[str, str]]:
    return [{"path": p, "sha256": sha256_file(root / p)} for p in paths]


def read_hashes(root: Path) -> dict[str, list[dict[str, str]]]:
    """Hash file content keyed by task ref (engine tasks by bare id); ``{}`` when absent.

    A v1 file is read as the engine spec without being rewritten. Raises ``StateFileError`` if
    malformed."""
    path = root / HASHES_PATH
    try:
        data: Any = read_json(path)
    except FileNotFoundError:
        return {}
    ok = isinstance(data, dict) and all(
        isinstance(v, list)
        and all(isinstance(e, dict) and isinstance(e.get("path"), str)
                and isinstance(e.get("sha256"), str) for e in v)
        for v in data.values()
    )
    if not ok:
        raise StateFileError(f"{path} cannot be parsed: expected {{task_id: [{{path, sha256}}]}}")
    return {(k if k == SHARED_KEY else key_to_ref(str(k))):
            [{"path": e["path"], "sha256": e["sha256"]} for e in v]
            for k, v in migrate_hashes_doc(data).items()}


def ir_path_of(task_id: str) -> str:
    return f"verification/ir/{task_id}.json"


def lock_harness(root: Path, task_id: str) -> LockHarnessOut:
    """Hash the task's harness files and the shared helpers and store them.

    Raises ``HarnessLockError`` when the task has no harness file (Req 24.3).
    """
    root = Path(root)
    files = list_task_files(root, task_id)
    if not files:
        raise HarnessLockError(f"no harness file exists for task {task_id}")
    shared = [p for p in SHARED_FILES if (root / p).is_file()]
    try:
        ensure_v2(root / HASHES_PATH, "hashes")
        data = read_hashes(root)
    except StateFileError as err:
        raise HarnessLockError(str(err)) from None
    data[task_id] = _entries(root, files)
    data[SHARED_KEY] = _entries(root, shared)
    write_json_atomic(
        root / HASHES_PATH, {(k if k == SHARED_KEY else ref_to_key(k)): v for k, v in data.items()})
    out: list[HarnessFile] = []
    for e in data[task_id]:
        lang = language_of(e["path"])
        assert lang is not None  # files come from the language directories
        out.append(HarnessFile(path=e["path"], sha256=e["sha256"], language=lang))
    return LockHarnessOut(ir_path=ir_path_of(task_id), harness_files=out)


def verify_hashes(
    harness_root: Path, task_id: str, recorded: dict[str, list[dict[str, str]]]
) -> list[str]:
    """Problems found under ``harness_root`` against ``recorded``; empty when intact.

    Reports ``missing``, ``modified`` for task and shared files, and ``extra`` for files
    in the task's harness directories that were never recorded. A task with no recorded
    entry is a problem.
    """
    problems: list[str] = []
    task_entries = recorded.get(task_id)
    if task_entries is None:
        return [f"no recorded hashes for task {task_id}"]
    for e in task_entries + recorded.get(SHARED_KEY, []):
        p = harness_root / e["path"]
        if not p.is_file():
            problems.append(f"missing: {e['path']}")
        elif sha256_file(p) != e["sha256"]:
            problems.append(f"modified: {e['path']}")
    known = {e["path"] for e in task_entries}
    problems.extend(f"extra: {p}" for p in list_task_files(harness_root, task_id)
                    if p not in known)
    return sorted(set(problems))
