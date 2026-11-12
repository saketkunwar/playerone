"""Tier_Registry generation and lookup (design "Tier_Registry generation"; Req 24.12 to 24.15).

``python -m capme_verification.tiers sync [tasks.md] [--out registry.json]``
"""
from __future__ import annotations

import argparse
import hashlib
import re
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from capme_verification.gate_status import StateFileError, read_json, write_json_atomic
from capme_verification.specs import ENGINE, discover_specs, migrate_registry_doc

DEFAULT_TASKS_MD = Path(f".kiro/specs/{ENGINE}/tasks.md")
DEFAULT_REGISTRY = Path("verification/tier_registry.json")
REGISTRY_VERSION = 2

_HEADER = re.compile(r"^\s*- \[[ x\-~]\]\*?\s+(\d+(?:\.\d+)*)\.?\s+(.+?)\s*$")
_META = re.compile(r"^\s*-\s+_(Tier|Tags|Stubs|Requirements):\s*(.*?)_\s*$")


class TaskEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_id: str
    title: str
    tier: Literal[0, 1, 2]
    tags: list[str]
    requirement_ids: list[str]
    stubs: list[str]


class TierRegistry(BaseModel):
    """The registry of ONE spec (a view of the v2 file's ``specs[spec]`` section)."""

    model_config = ConfigDict(extra="forbid")

    spec: str = ENGINE
    tasks_md_sha256: str
    tasks: list[TaskEntry]

    def lookup(self, task_id: str) -> TaskEntry | None:
        """Entry for ``task_id`` or None. The caller treats a miss as Tier 2 (Req 24.13)."""
        for t in self.tasks:
            if t.task_id == task_id:
                return t
        return None

    def tasks_before(self, task_id: str) -> list[TaskEntry]:
        """Registry tasks preceding ``task_id`` in tasks.md order."""
        out: list[TaskEntry] = []
        for t in self.tasks:
            if t.task_id == task_id:
                break
            out.append(t)
        return out


class SpecSection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tasks_md_sha256: str
    tasks: list[TaskEntry]


class RegistryFile(BaseModel):
    """Tier_Registry v2: ``{"version": 2, "specs": {"<spec>": {tasks_md_sha256, tasks}}}``."""

    model_config = ConfigDict(extra="forbid")

    version: Literal[2] = 2
    specs: dict[str, SpecSection] = {}


class TierParseError(ValueError):
    """tasks.md carries a malformed metadata line."""


def _split(value: str) -> list[str]:
    return [p.strip() for p in value.split(",") if p.strip()]


def parse_tasks_md(text: str) -> list[TaskEntry]:
    """Parse tasks in file order. A task without a ``_Tier:_`` line is omitted."""
    entries: list[TaskEntry] = []
    cur_id: str | None = None
    cur_title = ""
    meta: dict[str, str] = {}

    def flush() -> None:
        if cur_id is None or "Tier" not in meta:
            return
        tier_text = meta["Tier"].strip()
        if tier_text not in {"0", "1", "2"}:
            raise TierParseError(f"task {cur_id}: invalid tier {tier_text!r}")
        tier: Literal[0, 1, 2] = 0 if tier_text == "0" else 1 if tier_text == "1" else 2
        entries.append(
            TaskEntry(
                task_id=cur_id,
                title=cur_title,
                tier=tier,
                tags=_split(meta.get("Tags", "")),
                requirement_ids=_split(meta.get("Requirements", "")),
                stubs=_split(meta.get("Stubs", "")),
            )
        )

    for line in text.splitlines():
        h = _HEADER.match(line)
        if h:
            flush()
            cur_id, cur_title, meta = h.group(1), h.group(2), {}
            continue
        m = _META.match(line)
        if m and cur_id is not None and m.group(1) not in meta:
            meta[m.group(1)] = m.group(2)
    flush()
    return entries


def spec_of(tasks_md: Path) -> str:
    """Spec name of a ``.kiro/specs/<spec>/tasks.md`` path; the engine spec for any other path."""
    p = Path(tasks_md)
    return p.parent.name if p.name == "tasks.md" and p.parent.parent.name == "specs" else ENGINE


def build_registry(tasks_md: Path, spec: str | None = None) -> TierRegistry:
    raw = tasks_md.read_bytes()
    return TierRegistry(
        spec=spec or spec_of(tasks_md),
        tasks_md_sha256=hashlib.sha256(raw).hexdigest(),
        tasks=parse_tasks_md(raw.decode("utf-8")),
    )


def load_registry_file(path: Path = DEFAULT_REGISTRY) -> RegistryFile:
    """Load the whole v2 registry; a v1 file is read as the engine spec. Raises ``StateFileError``
    naming the file when it is missing or unparsable (Req 24.14)."""
    try:
        data = read_json(path)
    except FileNotFoundError:
        raise StateFileError(f"{path} is missing") from None
    try:
        return RegistryFile.model_validate(migrate_registry_doc(data))
    except ValidationError:
        raise StateFileError(f"{path} cannot be parsed: invalid Tier_Registry") from None


def _existing(out: Path) -> RegistryFile:
    try:
        return load_registry_file(out)
    except StateFileError:
        return RegistryFile()


def sync(
    tasks_md: Path = DEFAULT_TASKS_MD, out: Path = DEFAULT_REGISTRY, spec: str | None = None
) -> TierRegistry:
    """Regenerate one spec's section from ``tasks_md`` and write the v2 file atomically.

    Other specs' sections already in ``out`` are kept as they are.
    """
    reg = build_registry(tasks_md, spec)
    doc = _existing(out)
    doc.specs[reg.spec] = SpecSection(tasks_md_sha256=reg.tasks_md_sha256, tasks=reg.tasks)
    doc.specs = dict(sorted(doc.specs.items()))
    write_json_atomic(out, doc.model_dump(mode="json"))
    return reg


def sync_all(root: Path = Path("."), out: Path = DEFAULT_REGISTRY) -> list[TierRegistry]:
    """Regenerate every ``.kiro/specs/*/tasks.md`` section (Req 24.1)."""
    regs = [build_registry(p, spec) for spec, p in discover_specs(root).items()]
    doc = _existing(out)
    for reg in regs:
        doc.specs[reg.spec] = SpecSection(tasks_md_sha256=reg.tasks_md_sha256, tasks=reg.tasks)
    doc.specs = dict(sorted(doc.specs.items()))
    write_json_atomic(out, doc.model_dump(mode="json"))
    return regs


def load_registry(path: Path = DEFAULT_REGISTRY, spec: str = ENGINE) -> TierRegistry:
    """The registry of ``spec``. A spec with no section yields an empty registry, so every
    lookup misses and the task is treated as Tier 2 (Req 24.13); its hash never matches, so
    ``is_stale`` is true."""
    section = load_registry_file(path).specs.get(spec)
    if section is None:
        return TierRegistry(spec=spec, tasks_md_sha256="", tasks=[])
    return TierRegistry(spec=spec, tasks_md_sha256=section.tasks_md_sha256, tasks=section.tasks)


def lookup(task_id: str, path: Path = DEFAULT_REGISTRY, spec: str = ENGINE) -> TaskEntry | None:
    """Registry entry for ``task_id``, or None when absent (treated as Tier 2, Req 24.13)."""
    return load_registry(path, spec).lookup(task_id)


def is_stale(reg: TierRegistry, tasks_md: Path = DEFAULT_TASKS_MD) -> bool:
    """True when ``tasks_md`` no longer matches the hash stored in ``reg``."""
    return hashlib.sha256(tasks_md.read_bytes()).hexdigest() != reg.tasks_md_sha256


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="capme_verification.tiers")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_sync = sub.add_parser("sync", help="regenerate the Tier_Registry from tasks.md")
    p_sync.add_argument("tasks_md", nargs="?", type=Path, default=None,
                        help="one tasks.md; without it every .kiro/specs/*/tasks.md is synced")
    p_sync.add_argument("--out", type=Path, default=DEFAULT_REGISTRY)
    p_sync.add_argument("--spec", default=None, help="spec name for a tasks.md outside .kiro/specs")
    p_look = sub.add_parser("lookup", help="print the registry entry of a task")
    p_look.add_argument("task_id")
    p_look.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY)
    p_look.add_argument("--spec", default=ENGINE)
    args = parser.parse_args(argv)

    try:
        if args.cmd == "sync":
            if args.tasks_md is None:
                regs = sync_all(Path("."), args.out)
                print(f"wrote {args.out}: " + ", ".join(f"{r.spec} {len(r.tasks)} tasks" for r in regs))
            else:
                reg = sync(args.tasks_md, args.out, args.spec)
                print(f"wrote {args.out}: {reg.spec} {len(reg.tasks)} tasks")
            return 0
        entry = lookup(args.task_id, args.registry, args.spec)
    except (OSError, ValueError) as err:
        print(str(err), file=sys.stderr)
        return 1
    if entry is None:
        print(f"task {args.task_id} not in Tier_Registry; treated as Tier 2")
        return 0
    print(entry.model_dump_json(indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
