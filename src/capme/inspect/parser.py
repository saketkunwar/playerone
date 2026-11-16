"""tasks.md parser (Req 21.1, 21.4). Same header and metadata regexes as capme_verification.tiers."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

_HEADER = re.compile(r"^\s*- \[([ x\-~])\](\*?)\s+(\d+(?:\.\d+)*)\.?\s+(.+?)\s*$")
_META = re.compile(r"^\s*-\s+_(Tier|Tags|Stubs|Requirements):\s*(.*?)_\s*$")
_META_START = re.compile(r"^\s*-\s+_(Tier|Tags|Requirements|Stubs)")
_SECTION = re.compile(r"^###\s+(.*?)\s*$")


@dataclass
class TaskRecord:
    id: str
    title: str
    checked: bool
    optional: bool
    tier: int | None
    section: str
    line: int


@dataclass
class Malformed:
    file: str
    line: int
    text: str
    reason: str


@dataclass
class Section:
    name: str
    line: int
    on_hold: bool = False


@dataclass
class ParsedTasks:
    file: str = "tasks.md"
    tasks: list[TaskRecord] = field(default_factory=list)
    sections: list[Section] = field(default_factory=list)
    malformed: list[Malformed] = field(default_factory=list)


def parse_tasks_md(text: str, file: str = "tasks.md") -> ParsedTasks:
    out = ParsedTasks(file=file)
    section: Section | None = None
    seen_task_in_section = False
    cur: TaskRecord | None = None
    cur_meta: set[str] = set()
    for no, line in enumerate(text.splitlines(), start=1):
        s = _SECTION.match(line)
        if s:
            section = Section(name=s.group(1), line=no)
            out.sections.append(section)
            seen_task_in_section = False
            cur = None
            continue
        if section is not None and not seen_task_in_section and line.startswith("> ON HOLD"):
            section.on_hold = True
            continue
        h = _HEADER.match(line)
        if h:
            cur = TaskRecord(
                id=h.group(3),
                title=h.group(4),
                checked=h.group(1) == "x",
                optional=h.group(2) == "*",
                tier=None,
                section=section.name if section else "",
                line=no,
            )
            cur_meta = set()
            out.tasks.append(cur)
            seen_task_in_section = True
            continue
        m = _META.match(line)
        if m:
            if cur is not None and m.group(1) not in cur_meta:
                cur_meta.add(m.group(1))
                if m.group(1) == "Tier":
                    v = m.group(2).strip()
                    if v in {"0", "1", "2"}:
                        cur.tier = int(v)
                    else:
                        out.malformed.append(Malformed(file, no, line.strip(), f"invalid tier {v!r}"))
            continue
        if _META_START.match(line):
            out.malformed.append(Malformed(file, no, line.strip(), "malformed metadata line"))
    return out
