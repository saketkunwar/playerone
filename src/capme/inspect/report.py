"""Build the inspection report from files only (Req 21.1, 21.2, 21.5)."""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any
from collections.abc import Callable

from capme.inspect.parser import ParsedTasks, parse_tasks_md
from capme.inspect.verdict import compute_verdict


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _gate_lookup(tasks: dict[str, Any], is_v2: bool, spec: str, task_id: str) -> str | None:
    rec = tasks.get(f"{spec}/{task_id}")
    if rec is None and not is_v2:
        rec = tasks.get(task_id)
    if isinstance(rec, dict) and isinstance(rec.get("status"), str):
        return str(rec["status"])
    return None


def _resolve_gates(pt: ParsedTasks, lookup: Callable[[str], str | None]) -> dict[str, str | None]:
    """Gate status per task id. Gates are keyed on the (b) implementation task: an (a) task's
    harness belongs to its next sibling, a (c) task follows the nearest earlier (b) sibling, and
    a parent takes the worst status of its (b) descendants. An own entry always wins."""
    ids = {t.id: t for t in pt.tasks}

    def parent(i: str) -> str:
        return i.rsplit(".", 1)[0] if "." in i else ""

    out: dict[str, str | None] = {t.id: lookup(t.id) for t in pt.tasks}
    for t in pt.tasks:
        if out[t.id] is not None:
            continue
        head = t.title.lstrip()[:3]
        sibs = [x for x in pt.tasks if "." in x.id and parent(x.id) == parent(t.id)]
        if head == "(a)":
            nxt = f"{parent(t.id)}.{int(t.id.rsplit('.', 1)[1]) + 1}"
            if nxt in ids:
                out[t.id] = lookup(nxt)
        elif head == "(c)":
            earlier = [x for x in sibs if x.line < t.line and x.title.lstrip().startswith("(b)")]
            if earlier:
                out[t.id] = lookup(earlier[-1].id)
    for t in pt.tasks:
        if out[t.id] is not None:
            continue
        kids = [x for x in pt.tasks if x.id.startswith(t.id + ".") and x.title.lstrip().startswith("(b)")]
        sts = [lookup(k.id) for k in kids]
        if not kids or any(x is None for x in sts):
            continue
        bad = [x for x in sts if x not in ("PASSED", "WAIVED")]
        out[t.id] = str(bad[0]) if bad else ("WAIVED" if "WAIVED" in sts else "PASSED")
    return out


def _registry_hash(doc: Any, spec: str) -> str | None:
    if not isinstance(doc, dict):
        return None
    specs = doc.get("specs")
    if isinstance(specs, dict):
        sec = specs.get(spec)
        return str(sec.get("tasks_md_sha256")) if isinstance(sec, dict) else None
    if spec == "capme-engine":
        h = doc.get("tasks_md_sha256")
        return str(h) if h is not None else None
    return None


def inspect_project(root: Path | str) -> dict[str, Any]:
    root = Path(root)
    parsed: dict[str, ParsedTasks] = {}
    hashes: dict[str, str] = {}
    base = root / ".kiro" / "specs"
    if base.is_dir():
        for p in sorted(base.glob("*/tasks.md")):
            raw = p.read_bytes()
            hashes[p.parent.name] = hashlib.sha256(raw).hexdigest()
            parsed[p.parent.name] = parse_tasks_md(
                raw.decode("utf-8", errors="replace"), file=str(p.relative_to(root))
            )

    gate_doc = _read_json(root / "verification" / "gate_status.json")
    gate_tasks: dict[str, Any] = {}
    is_v2 = False
    if isinstance(gate_doc, dict) and isinstance(gate_doc.get("tasks"), dict):
        gate_tasks = gate_doc["tasks"]
        is_v2 = gate_doc.get("version") == 2
    reg_path = root / "verification" / "tier_registry.json"
    registry_present = reg_path.is_file()
    reg_doc = _read_json(reg_path) if registry_present else None
    stale_specs = sorted(s for s in parsed if registry_present and _registry_hash(reg_doc, s) != hashes[s])

    gate_by_key: dict[str, str | None] = {}
    for spec, pt in parsed.items():
        def lookup(tid: str, spec: str = spec) -> str | None:
            return _gate_lookup(gate_tasks, is_v2, spec, tid)

        resolved = _resolve_gates(pt, lookup)
        for t in pt.tasks:
            gate_by_key[f"{spec}/{t.id}"] = resolved[t.id]
    counts: Counter[str] = Counter(
        str(r.get("status")) for r in gate_tasks.values() if isinstance(r, dict)
    )
    verdict, reasons = compute_verdict(parsed, gate_by_key, bool(stale_specs), counts.get("WAIVED", 0))

    specs_out: dict[str, Any] = {}
    for spec, pt in parsed.items():
        secs: list[dict[str, Any]] = []
        names = [s.name for s in pt.sections]
        if any(t.section == "" for t in pt.tasks):
            names.insert(0, "")
        for name in names:
            ts = [t for t in pt.tasks if t.section == name]
            sec = next((s for s in pt.sections if s.name == name), None)
            secs.append(
                {
                    "name": name,
                    "on_hold": bool(sec and sec.on_hold),
                    "done": sum(t.checked for t in ts),
                    "open": sum(not t.checked and not t.optional for t in ts),
                    "optional_open": sum(not t.checked and t.optional for t in ts),
                    "optional": sum(t.optional for t in ts),
                    "tiers": dict(sorted(Counter(str(t.tier) for t in ts if t.tier is not None).items())),
                }
            )
        specs_out[spec] = {
            "file": pt.file,
            "done": sum(t.checked for t in pt.tasks),
            "open": sum(not t.checked and not t.optional for t in pt.tasks),
            "optional": sum(t.optional for t in pt.tasks),
            "sections": secs,
            "tasks": [
                {
                    "id": t.id,
                    "title": t.title,
                    "checked": t.checked,
                    "optional": t.optional,
                    "tier": t.tier,
                    "section": t.section,
                    "line": t.line,
                    "gate": gate_by_key[f"{spec}/{t.id}"],
                }
                for t in pt.tasks
            ],
            "malformed": [
                {"file": m.file, "line": m.line, "text": m.text, "reason": m.reason}
                for m in pt.malformed
            ],
        }
    return {
        "root": str(root),
        "verdict": verdict,
        "reasons": reasons,
        "specs": specs_out,
        "gate": {"present": gate_doc is not None, "by_status": dict(sorted(counts.items()))},
        "tier_registry": {"present": registry_present, "stale_specs": stale_specs, "stale": bool(stale_specs)},
    }


def render_text(report: dict[str, Any]) -> str:
    lines = [f"Verdict: {report['verdict']}"]
    lines += [f"  - {r}" for r in report["reasons"]]
    for spec, s in report["specs"].items():
        lines.append(f"{spec}: {s['done']} done, {s['open']} open, {s['optional']} optional")
        for sec in s["sections"]:
            hold = " [ON HOLD]" if sec["on_hold"] else ""
            lines.append(
                f"  {sec['name'] or '(no section)'}{hold}: {sec['done']} done, {sec['open']} open, "
                f"{sec['optional_open']} optional open, tiers {sec['tiers']}"
            )
        for m in s["malformed"]:
            lines.append(f"  malformed: {m['file']}:{m['line']}: {m['reason']}: {m['text']}")
    lines.append(f"Gate entries: {report['gate']['by_status']}")
    tr = report["tier_registry"]
    lines.append(f"Tier_Registry: {'stale' if tr['stale'] else 'current' if tr['present'] else 'absent'}")
    return "\n".join(lines)
