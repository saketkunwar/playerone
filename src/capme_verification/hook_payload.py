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


def parse(text: str) -> HookPayload:
    """Accept ``task_id``, ``taskId`` or ``task.id`` and ``tasks_file``, ``tasksFilePath``
    or ``spec_path``. Unparsable input yields a payload with no task ID."""
    try:
        data = json.loads(text) if text.strip() else {}
    except ValueError:
        data = {}
    raw_id = _first(
        data,
        (("task_id",), ("taskId",), ("task", "id"), ("task", "taskId"), ("task", "task_id")),
    )
    m = _ID.match(raw_id) if raw_id else None
    tasks_file = _first(data, (("tasks_file",), ("tasksFilePath",), ("spec_path",)))
    return HookPayload(task_id=m.group(1) if m else None, tasks_file=tasks_file)
