"""Append-only Verification_Log writer (design "Verification_Log writer"; Req 25.1-25.5, 25.12, 24.41).

Every writer goes through ``append``. An exclusive ``flock`` on the log file
serialises appends across processes and ``O_APPEND`` keeps existing bytes
untouched.
"""
from __future__ import annotations

import fcntl
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

from pydantic import ValidationError

from capme.security.redact import redact
from capme_verification.config import VerificationSettings
from capme_verification.log.schema import parse_event, to_line


@dataclass(frozen=True)
class ToolError:
    code: str  # SCHEMA | LOG_TAIL_INCOMPLETE | DUPLICATE_EVENT_ID | IO
    message: str


def redact_tree(value: Any) -> Any:
    """Apply ``redact`` to every string (keys and values) of a JSON-like tree."""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {redact_tree(k): redact_tree(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_tree(v) for v in value]
    return value


def _index_path(log_path: Path) -> Path:
    return log_path.with_name(log_path.name + ".ids")


def _scan_ids(log_path: Path) -> set[str]:
    ids: set[str] = set()
    if not log_path.exists():
        return ids
    with log_path.open("rb") as f:
        for raw in f:
            try:
                obj = json.loads(raw)
            except ValueError:
                continue
            if isinstance(obj, dict):
                eid = obj.get("event_id")
                if isinstance(eid, str):
                    ids.add(eid)
    return ids


def _load_index(log_path: Path, expected_size: int) -> set[str]:
    """Load the ID index; rebuild by scanning the log when it is stale or unreadable."""
    idx = _index_path(log_path)
    try:
        lines = idx.read_text(encoding="utf-8").splitlines()
        if lines and int(lines[0]) == expected_size:
            return set(lines[1:])
    except (OSError, ValueError):
        pass
    return _scan_ids(log_path)


def _store_index(log_path: Path, ids: set[str], size: int) -> None:
    idx = _index_path(log_path)
    tmp = idx.with_name(idx.name + ".tmp")
    body = "\n".join([str(size), *sorted(ids)]) + "\n"
    with tmp.open("w", encoding="utf-8") as f:
        f.write(body)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, idx)


def append(raw: dict[str, Any], log_path: Path, project_id: str) -> UUID | ToolError:
    """Redact, validate and append one event as one line; return its ``event_id``.

    ``project_id`` overrides any caller-supplied value (Req 24.41). Nothing is
    written when validation fails, the ID is a duplicate, or the log tail is
    incomplete.
    """
    candidate = dict(redact_tree(raw))
    candidate["project_id"] = project_id
    try:
        ev = parse_event(candidate)
    except ValidationError as e:
        return ToolError("SCHEMA", redact(str(e)))
    data = to_line(ev).encode("utf-8")
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(log_path, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o644)
    except OSError as e:
        return ToolError("IO", redact(str(e)))
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            size = os.fstat(fd).st_size
            if size and os.pread(fd, 1, size - 1) != b"\n":
                return ToolError("LOG_TAIL_INCOMPLETE", "last byte of the log is not a newline")
            ids = _load_index(log_path, size)
            eid = str(ev.event_id)
            if eid in ids:
                return ToolError("DUPLICATE_EVENT_ID", eid)
            view = memoryview(data)
            while view:
                n = os.write(fd, view)
                view = view[n:]
            os.fsync(fd)
            ids.add(eid)
            _store_index(log_path, ids, size + len(data))
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError as e:
        return ToolError("IO", redact(str(e)))
    finally:
        os.close(fd)
    return ev.event_id


class VerificationLogWriter:
    """Writer bound to the configured log path and project ID.

    Given a ``Path``, the project ID is read from ``VERIFICATION_PROJECT_ID``
    (``KeyError`` naming it when unset; an empty value is rejected at append by the schema).
    """

    def __init__(self, settings: VerificationSettings | Path) -> None:
        if isinstance(settings, Path):
            self.log_path = settings
            self.project_id = os.environ["VERIFICATION_PROJECT_ID"]
            return
        self.log_path = settings.VERIFICATION_LOG_PATH
        self.project_id = settings.VERIFICATION_PROJECT_ID

    def append(self, raw: dict[str, Any]) -> UUID | ToolError:
        return append(raw, self.log_path, self.project_id)
