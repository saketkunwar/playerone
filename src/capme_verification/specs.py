"""Multi-spec task keys and the v1 -> v2 state migration (design A24; Req 24.1, 24.2, 24.5, 24.6).

Two spellings of a task name exist:

* **key** ``"<spec>/<task_id>"``: how the state files store a task (Gate_Status_File v2, harness
  hashes v2, Tier_Registry v2).
* **ref** ``"<task_id>"`` for the engine spec and ``"<spec>/<task_id>"`` for any other spec: how
  the running code passes a task around. Because the engine ref is the bare id, every path built
  from a ref (``tests/properties/python/<ref>``, ``verification/ir/<ref>.json``,
  ``verification/task_state/<ref>.json``, snapshot refs) is unchanged for engine tasks and gets
  the added ``<spec>`` segment for other specs (Req 24.5).
"""
from __future__ import annotations

import copy
import shutil
from pathlib import Path
from typing import Any

from capme_verification.gate_status import StateFileError, read_json, write_json_atomic

ENGINE = "capme-engine"
SPECS_DIR = ".kiro/specs"
SHARED_KEY = "_shared"
STATE_VERSION = 2


def tasks_md_path(spec: str = ENGINE) -> Path:
    return Path(SPECS_DIR) / spec / "tasks.md"


def discover_specs(root: Path) -> dict[str, Path]:
    """``{spec: tasks.md}`` for every ``<root>/.kiro/specs/*/tasks.md``, sorted by spec name."""
    base = Path(root) / SPECS_DIR
    if not base.is_dir():
        return {}
    return {p.parent.name: p for p in sorted(base.glob("*/tasks.md"))}


def key(spec: str, task_id: str) -> str:
    return f"{spec}/{task_id}"


def ref(spec: str, task_id: str) -> str:
    return task_id if spec == ENGINE else f"{spec}/{task_id}"


def split_ref(task_ref: str) -> tuple[str, str]:
    """``(spec, task_id)`` of a ref. A bare id belongs to the engine spec."""
    spec, sep, tid = task_ref.rpartition("/")
    return (spec, tid) if sep else (ENGINE, task_ref)


def ref_to_key(task_ref: str) -> str:
    spec, tid = split_ref(task_ref)
    return key(spec, tid)


def key_to_ref(k: str) -> str:
    spec, tid = split_ref(k)
    return ref(spec, tid)


def _is_keyed(k: str) -> bool:
    return "/" in k


# ---------------------------------------------------------------- pure migrations
def migrate_gate_doc(doc: Any) -> Any:
    """v1 ``{"version": 1, "tasks": {id: rec}}`` -> v2 with ``capme-engine/<id>`` keys.

    Every record is carried over untouched. Idempotent: a v2 document comes back equal.
    """
    if not isinstance(doc, dict) or not isinstance(doc.get("tasks"), dict):
        return doc
    tasks = {(k if _is_keyed(k) else key(ENGINE, k)): copy.deepcopy(v) for k, v in doc["tasks"].items()}
    out = {k: v for k, v in doc.items() if k != "tasks"}
    out["version"] = STATE_VERSION
    out["tasks"] = tasks
    return out


def migrate_hashes_doc(doc: Any) -> Any:
    """v1 ``{id: [..], "_shared": [..]}`` -> v2 with ``capme-engine/<id>`` keys; ``_shared`` stays."""
    if not isinstance(doc, dict):
        return doc
    return {
        (k if k == SHARED_KEY or _is_keyed(k) else key(ENGINE, k)): copy.deepcopy(v)
        for k, v in doc.items()
    }


def migrate_registry_doc(doc: Any) -> Any:
    """v1 ``{"version": 1, "tasks_md_sha256", "tasks"}`` -> v2 ``{"version": 2, "specs": {engine: ..}}``."""
    if not isinstance(doc, dict) or "specs" in doc:
        return doc
    if "tasks" not in doc or "tasks_md_sha256" not in doc:
        return doc
    section = {"tasks_md_sha256": doc["tasks_md_sha256"], "tasks": copy.deepcopy(doc["tasks"])}
    return {"version": STATE_VERSION, "specs": {ENGINE: section}}


# ---------------------------------------------------------------- in-place migration
def _is_v1(kind: str, doc: Any) -> bool:
    if not isinstance(doc, dict):
        return False
    if kind == "gate":
        tasks = doc.get("tasks")
        return isinstance(tasks, dict) and doc.get("version") != STATE_VERSION
    if kind == "registry":
        return "specs" not in doc and "tasks" in doc
    # hashes carry no version field: v1 when any non-_shared key lacks a spec segment
    return any(k != SHARED_KEY and not _is_keyed(k) for k in doc)


_MIGRATE = {"gate": migrate_gate_doc, "hashes": migrate_hashes_doc, "registry": migrate_registry_doc}


def ensure_v2(path: Path, kind: str) -> bool:
    """Migrate ``path`` to v2 on first load. True when a migration happened.

    The original is kept once as ``<file>.v1.bak`` (never overwritten). An absent file is left
    absent; an unparsable file raises ``StateFileError`` and is not touched.
    """
    path = Path(path)
    try:
        doc = read_json(path)
    except FileNotFoundError:
        return False
    if not _is_v1(kind, doc):
        return False
    bak = path.with_name(path.name + ".v1.bak")
    if not bak.exists():
        shutil.copy2(path, bak)
    write_json_atomic(path, _MIGRATE[kind](doc))
    return True


def migrate_all(repo: Path) -> list[str]:
    """Migrate the three state files under ``repo/verification``; names of the files changed."""
    names = {"gate": "gate_status.json", "hashes": "harness_hashes.json", "registry": "tier_registry.json"}
    changed: list[str] = []
    for kind, name in names.items():
        if ensure_v2(Path(repo) / "verification" / name, kind):
            changed.append(name)
    return changed


def main(argv: list[str] | None = None) -> int:
    """``python -m capme_verification.specs migrate [repo]``: migrate the state files to v2."""
    import argparse
    import sys

    parser = argparse.ArgumentParser(prog="capme_verification.specs")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("migrate", help="migrate gate_status, harness_hashes and tier_registry to v2")
    p.add_argument("repo", nargs="?", type=Path, default=Path("."))
    args = parser.parse_args(argv)
    try:
        changed = migrate_all(args.repo)
    except (OSError, StateFileError) as err:
        print(str(err), file=sys.stderr)
        return 1
    print("migrated: " + ", ".join(changed) if changed else "nothing to migrate")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
