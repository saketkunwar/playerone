"""PreToolUse guard (Req 24.40): deny writes under tests/properties/ unless the in-progress task
is tagged ``locked-tests`` in the Tier_Registry.

Reads Kiro's hook JSON on stdin. Exit 0 allows; exit 2 blocks with the reason on stderr.
Standard library only. Makes no LLM call. Fails closed when the tool targets
tests/properties/ and the active task cannot be determined.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

PROTECTED = "tests/properties"
LOCKED = "locked-tests"
ENGINE = "capme-engine"
READ_ONLY_TOOLS = {
    "read_file", "read_code", "list_directory", "grep_search", "file_search",
    "get_process_output", "list_processes",
}
SHELL_TOOLS = {"execute_bash", "control_bash_process"}
_WRITE_SHELL = re.compile(
    r"(>|\btee\b|\brm\b|\bmv\b|\bcp\b|\bsed\s+-i|\btouch\b|\bmkdir\b|\bchmod\b|\bln\b"
    r"|\bgit\s+(checkout|restore|apply|rm|mv|clean|stash)\b|\bdd\b|\btruncate\b|\bpatch\b)"
)
_IN_PROGRESS = re.compile(r"^\s*- \[-\]\*?\s+(\d+(?:\.\d+)*)\.?\s")


def _strings(obj: Any) -> list[str]:
    if isinstance(obj, str):
        return [obj]
    if isinstance(obj, dict):
        return [s for v in obj.values() for s in _strings(v)]
    if isinstance(obj, list):
        return [s for v in obj for s in _strings(v)]
    return []


def _touches_protected(tool: str, tool_input: Any) -> bool:
    values = _strings(tool_input)
    if tool in SHELL_TOOLS:
        return any(PROTECTED in v and _WRITE_SHELL.search(v) for v in values)
    return any(PROTECTED in v.replace("\\", "/") for v in values)


def _registry_tasks(reg: Any, spec: str) -> list[Any]:
    """Task entries of ``spec`` from a Tier_Registry in the v2 (``specs``) or v1 (engine only) shape."""
    if not isinstance(reg, dict):
        return []
    sections = reg.get("specs")
    if isinstance(sections, dict):
        section = sections.get(spec)
        tasks = section.get("tasks") if isinstance(section, dict) else None
    else:
        tasks = reg.get("tasks") if spec == ENGINE else None
    return tasks if isinstance(tasks, list) else []


def _active_tags(repo: Path) -> list[str] | None:
    """Tags of the single ``[-]`` task across every ``.kiro/specs/*/tasks.md``; None when there
    is not exactly one in-progress task or it is not in the registry (Req 24.1, 24.3)."""
    try:
        reg = json.loads((repo / "verification/tier_registry.json").read_text())
    except (OSError, ValueError):
        return None
    active: list[tuple[str, str]] = []
    for tasks_md in sorted((repo / ".kiro/specs").glob("*/tasks.md")):
        try:
            lines = tasks_md.read_text().splitlines()
        except OSError:
            return None
        active += [(tasks_md.parent.name, m.group(1)) for line in lines if (m := _IN_PROGRESS.match(line))]
    if len(active) != 1:
        return None
    spec, tid = active[0]
    for t in _registry_tasks(reg, spec):
        if isinstance(t, dict) and t.get("task_id") == tid:
            tags = t.get("tags", [])
            return [str(x) for x in tags] if isinstance(tags, list) else None
    return None


def main() -> int:
    try:
        data = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    tool = str(data.get("tool_name") or data.get("toolName") or "")
    if tool in READ_ONLY_TOOLS:
        return 0
    tool_input = data.get("tool_input", data.get("toolInput", data.get("input", {})))
    if not _touches_protected(tool, tool_input):
        return 0
    tags = _active_tags(Path.cwd())
    if tags is not None and LOCKED in tags:
        return 0
    print(
        f"denied: {tool or 'tool'} writes under {PROTECTED}/ and the active task is not tagged "
        f"{LOCKED} (or the active task could not be determined). Only the Verifier_Compiler "
        "writes the locked harness.",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
