"""Gate_Status_File and shared atomic JSON state I/O (design "State files"; Req 24.14, 24.15).

All JSON state files are written by ``write_json_atomic``: take ``flock(LOCK_EX)``
on ``<path>.lock``, write ``<path>.tmp``, ``fsync``, ``os.replace``. Readers take
``LOCK_SH`` on the same lock file.
"""
from __future__ import annotations

import fcntl
import json
import os
from pathlib import Path
from typing import Any, Literal

GateState = Literal["PASSED", "FAILED", "ARBITRATING", "RERUN", "WAIVED"]
BLOCKING_STATES: frozenset[str] = frozenset({"FAILED", "ARBITRATING", "RERUN"})

GATE_STATUS_VERSION = 1


class StateFileError(ValueError):
    """A state file exists but cannot be parsed. The message names the file."""


def _lock_path(path: Path) -> Path:
    return path.with_name(path.name + ".lock")


def write_json_atomic(path: str | os.PathLike[str], obj: Any) -> None:
    """Atomically replace ``path`` with the JSON encoding of ``obj``."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    with open(_lock_path(target), "a+b") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(obj, f, indent=2, sort_keys=False, ensure_ascii=False)
                f.write("\n")
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, target)
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def read_json(path: str | os.PathLike[str]) -> Any:
    """Read JSON under a shared lock.

    Raises ``FileNotFoundError`` if absent and ``StateFileError`` (naming the file)
    if the content is not valid JSON.
    """
    target = Path(path)
    if not target.exists():
        raise FileNotFoundError(str(target))
    lock_file = _lock_path(target)
    try:
        lock = open(lock_file, "a+b")
    except OSError:
        lock = None  # read-only location: read without a lock
    try:
        if lock is not None:
            fcntl.flock(lock.fileno(), fcntl.LOCK_SH)
        try:
            text = target.read_text(encoding="utf-8")
        finally:
            if lock is not None:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
    finally:
        if lock is not None:
            lock.close()
    try:
        return json.loads(text)
    except json.JSONDecodeError as err:
        raise StateFileError(f"{target} cannot be parsed: {err.msg}") from None


def read_gate_status(path: str | os.PathLike[str]) -> Any:
    """Return the stored document ``{"version": 1, "tasks": {task_id: record}}``.

    An absent file records no statuses and returns ``{}`` (Req 24.15). Raises
    ``StateFileError`` naming the file when it exists but is unparsable or has the
    wrong shape (Req 24.14).
    """
    try:
        data = read_json(path)
    except FileNotFoundError:
        return {}
    tasks = data.get("tasks") if isinstance(data, dict) else None
    if not isinstance(tasks, dict) or not all(isinstance(v, dict) for v in tasks.values()):
        raise StateFileError(f"{path} cannot be parsed: expected an object with a 'tasks' mapping")
    return data


def status_of(records: dict[str, dict[str, Any]], task_id: str) -> str | None:
    """Status string of ``task_id`` or None when the file records none."""
    rec = records.get(task_id)
    if rec is None:
        return None
    status = rec.get("status")
    return status if isinstance(status, str) else None
