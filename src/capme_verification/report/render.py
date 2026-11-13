"""Render summary_report.md from the Verification_Log only (engine Req 26.18; frontend Req 24.8).

Output depends only on the log bytes: no clock, no environment, sorted iteration, so two runs
over the same log are byte-identical.
"""
from __future__ import annotations

import json
import os
from collections import Counter
from pathlib import Path

from pydantic import ValidationError

from capme_verification.log.schema import AnyEvent, HardenedFalseNegativeEvent, parse_event

DEFAULT_LOG = "verification/log/verification_log.jsonl"
DEFAULT_REPORT = "verification/log/summary_report.md"
NA = "n/a"


def read_events(log_path: Path) -> tuple[list[AnyEvent], int]:
    """Events of the log and the number of lines that do not validate (never rewritten)."""
    events: list[AnyEvent] = []
    unreadable = 0
    if not log_path.exists():
        return events, unreadable
    with log_path.open("rb") as f:
        for raw in f:
            if not raw.strip():
                continue
            try:
                events.append(parse_event(json.loads(raw)))
            except (ValueError, ValidationError):
                unreadable += 1
    return events, unreadable


def _task_key(ref: str) -> tuple[str, tuple[int, ...], str]:
    spec, sep, tid = ref.rpartition("/")
    nums = tuple(int(p) if p.isdigit() else -1 for p in tid.split("."))
    return (spec if sep else "capme-engine", nums, tid)


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _task_table(ref: str, title: str, events: list[AnyEvent]) -> list[str]:
    caught = sum(1 for e in events if e.outcome == "CAUGHT_BUG")
    fps = sum(1 for e in events if e.outcome == "FALSE_POSITIVE")
    hfn = [e for e in events if isinstance(e, HardenedFalseNegativeEvent)]
    rows = [
        ("tests executed", NA, NA), ("PBT examples", NA, NA), ("line coverage", NA, NA),
        ("branch coverage", NA, NA), ("mutation kill rate", NA, NA),
        ("bugs caught", NA, str(caught)), ("false negatives", NA, NA),
        ("false positives", NA, str(fps)),
        ("hardened false negatives", NA, str(len(hfn))),
        ("execution time", NA, NA), ("cost", NA, NA),
    ]
    out = [f"### Task {_cell(ref)}: {_cell(title)}", "",
           "| Metric | Vanilla SDD | Hardened Pipeline |", "|---|---|---|"]
    out += [f"| {m} | {v} | {h} |" for m, v, h in rows]
    return [*out, ""]


def _hfn_section(n: int, e: HardenedFalseNegativeEvent) -> list[str]:
    return [
        f"### Hardened false negative {n}: {_cell(e.task_id)}, criterion {_cell(e.violated_criterion)}",
        "",
        f"- Spec: {e.spec}",
        f"- Task: {e.task_id} ({e.task_title})",
        f"- Violated requirement criterion: {e.violated_criterion}",
        f"- Defect: {e.defect_summary}",
        f"- Found by: {e.finder} ({e.finder_ref})",
        f"- Fixed in task: {e.fixing_task_id}",
        f"- Recorded: {e.ts_utc.strftime('%Y-%m-%dT%H:%M:%SZ')} (event {e.event_id})",
        "",
    ]


def render_report(events: list[AnyEvent], unreadable: int = 0) -> str:
    tier2: dict[str, list[AnyEvent]] = {}
    titles: dict[str, str] = {}
    for e in events:
        if e.tier == 2:
            tier2.setdefault(e.task_id, []).append(e)
            titles.setdefault(e.task_id, e.task_title)
    hfn = sorted(
        (e for e in events if isinstance(e, HardenedFalseNegativeEvent)),
        key=lambda e: (_task_key(e.task_id), e.violated_criterion, e.finder_ref, str(e.event_id)),
    )
    by_finder = Counter(e.finder for e in hfn)
    lines = ["# Showcase_Report", "",
             "Generated from the Verification_Log only. PARTIAL: the full generator (engine "
             "task 34) is not implemented; cells the log does not hold are n/a.", "",
             "## Executive summary", "",
             f"- Tier 2 tasks with events: {len(tier2)}",
             f"- Events read: {len(events)}; unreadable log lines skipped: {unreadable}",
             f"- Hardened false negatives (defects found after a Tier 2 gate PASSED): {len(hfn)}"
             f" (vanilla {by_finder['vanilla']}, live_test {by_finder['live_test']},"
             f" later_task {by_finder['later_task']})", "",
             "## Tier 2 tasks", ""]
    for ref in sorted(tier2, key=_task_key):
        lines += _task_table(ref, titles[ref], tier2[ref])
    lines += ["## Hardened false negatives", ""]
    if hfn:
        for n, e in enumerate(hfn, 1):
            lines += _hfn_section(n, e)
    else:
        lines += ["None recorded.", ""]
    lines += ["## Limitations", "",
              f"- Tasks compared: {NA} (vanilla comparison events are not aggregated by this generator).",
              f"- Declared model of each Model_Role: {NA} (not in the log).",
              "- The hardened arm combines a separate Verifier model with the Builder model, while "
              "the vanilla arm uses the Builder model only; a measured difference reflects both the "
              "method and model diversity.",
              "- Token budgets were not enforced to be equal.",
              "- The results come from one project.", ""]
    return "\n".join(lines)


def generate_showcase_report(log_path: Path, out_path: Path) -> Path:
    """Write the report for ``log_path`` to ``out_path`` (atomic replace) and return the path."""
    events, unreadable = read_events(log_path)
    data = render_report(events, unreadable).encode("utf-8")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_name(out_path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, out_path)
    return out_path
