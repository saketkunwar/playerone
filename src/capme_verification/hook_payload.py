"""Tolerant parser for Kiro's hook stdin JSON (design "CLI contract")."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

_ID = re.compile(r"^\s*(\d+(?:\.\d+)*)")


@dataclass(frozen=True)
class HookPayload:
    task_id: str | None
    tasks_file: str | None
    spec: str | None = None


def _dig(obj: Any, path: tuple[str, ...]) -> Any:
    for key in path:
        if not isinstance(obj, dict) or key not in obj:
            return None
        obj = obj[key]
    return obj


def _first(obj: Any, paths: tuple[tuple[str, ...], ...]) -> str | None:
    for p in paths:
        v = _dig(obj, p)
        if isinstance(v, (str, int)) and not isinstance(v, bool) and str(v).strip():
            return str(v).strip()
    return None


_ID_PATHS: tuple[tuple[str, ...], ...] = (
    ("task_id",),
    ("taskId",),
    ("task", "id"),
    ("task", "taskId"),
    ("task", "task_id"),
    ("task_name",),
)
_FILE_PATHS: tuple[tuple[str, ...], ...] = (
    ("tasks_file",),
    ("tasksFilePath",),
    ("spec_path",),
    ("spec_name",),
)


def _task_id(data: Any) -> str | None:
    """First candidate that starts with a decimal task ID (``4.1``, ``5.`` -> ``5``)."""
    for path in _ID_PATHS:
        value = _first(data, (path,))
        m = _ID.match(value) if value else None
        if m:
            return m.group(1)
    return None


def _tasks_file(data: Any) -> str | None:
    """First candidate path. Kiro sends ``spec_name`` as the absolute path of tasks.md;
    a bare spec name (no path separator, not ``.md``) is not a file and is ignored."""
    for path in _FILE_PATHS:
        value = _first(data, (path,))
        if value and (path != ("spec_name",) or "/" in value or value.endswith(".md")):
            return value
    return None


_SPEC_FROM_PATH = re.compile(r"(?:^|/)\.?kiro/specs/([^/]+)/tasks\.md$|(?:^|/)specs/([^/]+)/tasks\.md$")
_SPEC_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def _spec(data: Any, tasks_file: str | None) -> str | None:
    """Spec name: an explicit ``spec`` field, else the directory of a ``.kiro/specs/<spec>/tasks.md``
    path, else a bare ``spec_name``. None means the caller's default (the engine spec)."""
    explicit = _first(data, (("spec",), ("spec_id",)))
    if explicit and _SPEC_NAME.match(explicit):
        return explicit
    if tasks_file:
        m = _SPEC_FROM_PATH.search(tasks_file.replace("\\", "/"))
        if m:
            return m.group(1) or m.group(2)
    bare = _first(data, (("spec_name",),))
    if bare and "/" not in bare and not bare.endswith(".md") and _SPEC_NAME.match(bare):
        return bare
    return None


def parse(text: str) -> HookPayload:
    """Accept Kiro's ``task_name`` (leading ID, e.g. ``4.1 (a) Write ...`` or ``5. Checkpoint``)
    and ``spec_name`` (absolute path of tasks.md), plus the older spellings ``task_id``,
    ``taskId``, ``task.id`` and ``tasks_file``, ``tasksFilePath``, ``spec_path``.
    Unparsable input yields a payload with no task ID."""
    try:
        data = json.loads(text) if text.strip() else {}
    except ValueError:
        data = {}
    tasks_file = _tasks_file(data)
    return HookPayload(task_id=_task_id(data), tasks_file=tasks_file, spec=_spec(data, tasks_file))
