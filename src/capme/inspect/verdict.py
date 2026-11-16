"""Verdict (Req 21.3). Pure function."""
from __future__ import annotations

from collections.abc import Mapping

from capme.inspect.parser import ParsedTasks


def compute_verdict(
    specs: Mapping[str, ParsedTasks],
    gate_status: Mapping[str, str | None],
    stale: bool,
    waived_count: int,
) -> tuple[str, list[str]]:
    """``gate_status`` maps ``"<spec>/<task id>"`` to a status or None (no entry)."""
    blockers: list[str] = []
    gaps: list[str] = []
    for spec, parsed in specs.items():
        for t in parsed.tasks:
            if t.checked and t.tier == 2:
                st = gate_status.get(f"{spec}/{t.id}")
                if st not in ("PASSED", "WAIVED"):
                    blockers.append(
                        f"{spec} task {t.id} is ticked, Tier 2, and its gate entry is "
                        f"{'missing' if st is None else st}"
                    )
        by_section: dict[str, list[bool]] = {}
        open_optional: dict[str, int] = {}
        for t in parsed.tasks:
            if not t.optional:
                by_section.setdefault(t.section, []).append(t.checked)
            elif not t.checked:
                open_optional[t.section] = open_optional.get(t.section, 0) + 1
        for sec, n in open_optional.items():
            if all(by_section.get(sec, [])):
                gaps.append(f"{spec} section {sec!r} has {n} open optional task(s)")
    if stale:
        blockers.append("Tier_Registry is stale relative to tasks.md")
    if blockers:
        return "NOT READY", blockers
    if waived_count:
        gaps.append(f"{waived_count} WAIVED gate entr{'y' if waived_count == 1 else 'ies'}")
    if gaps:
        return "READY WITH GAPS", gaps
    return "READY", []


