"""Read ``telemetry.jsonl`` and JUnit reports into ``OracleResult`` (design "Locked harness run
and Hypothesis_Telemetry"; Req 24.4, 25.9).

Each helper (pytest conftest, ``_telemetry.ts``, ``CapmeProp.kt``) appends one JSON line per
property: ``{oracle_name, property_id, examples_tried, shrink_steps, counterexample, seed,
wall_clock_ms, outcome, language}``. JUnit supplements it: a failing, erroring or skipped
test case that has no telemetry line still yields a non-PASSED result, and a skip is never
a pass.
"""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from capme.security.redact import redact_with
from capme_verification.log.schema import MrClass, OracleType
from capme_verification.schemas import Language, OracleOutcome, OracleResult

_VALID_OUTCOMES: frozenset[str] = frozenset({"PASSED", "FAILED", "ERROR"})
_ORACLE_TYPES: frozenset[str] = frozenset(OracleType.__args__)  # type: ignore[attr-defined]
_MR_CLASSES: frozenset[str] = frozenset(MrClass.__args__)  # type: ignore[attr-defined]
_RANK = {"PASSED": 0, "FAILED": 1, "ERROR": 2}


@dataclass(frozen=True)
class JunitCase:
    name: str
    classname: str
    outcome: OracleOutcome
    time_ms: int
    message: str | None


@dataclass(frozen=True)
class IrEntry:
    oracle_type: OracleType
    mr_class: MrClass | None
    requirement_ids: list[str]


def _to_int(v: Any) -> int | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float) and v == int(v):
        return int(v)
    if isinstance(v, str):
        m = re.search(r"\d+", v)
        return int(m.group()) if m else None
    return None


def read_telemetry(path: Path, language: Language) -> list[dict[str, Any]]:
    """Telemetry lines for ``language``. Absent file gives ``[]``; malformed lines are skipped."""
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict) and row.get("language", language) == language \
                and isinstance(row.get("oracle_name"), str):
            rows.append(row)
    return rows


def read_junit(path: Path) -> list[JunitCase]:
    """Test cases of a JUnit XML file; absent or unparsable file gives ``[]``."""
    if not path.is_file():
        return []
    try:
        tree = ET.parse(path)
    except ET.ParseError:
        return []
    cases: list[JunitCase] = []
    for tc in tree.getroot().iter("testcase"):
        outcome: OracleOutcome = "PASSED"
        message: str | None = None
        for child in tc:
            if child.tag == "failure":
                outcome, message = "FAILED", child.get("message")
            elif child.tag == "error":
                outcome, message = "ERROR", child.get("message")
            elif child.tag == "skipped":
                outcome, message = "ERROR", f"skipped: {child.get('message') or ''}".strip()
            if outcome != "PASSED":
                break
        try:
            ms = int(float(tc.get("time") or 0) * 1000)
        except ValueError:
            ms = 0
        cases.append(JunitCase(tc.get("name") or "", tc.get("classname") or "", outcome, ms, message))
    return cases


def read_ir(path: Path) -> dict[int, IrEntry]:
    """Property IR entries by property number; unreadable IR gives ``{}``."""
    try:
        data: Any = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    items = data.get("properties") if isinstance(data, dict) else data
    out: dict[int, IrEntry] = {}
    if not isinstance(items, list):
        return out
    for it in items:
        if not isinstance(it, dict):
            continue
        pid = _to_int(it.get("property_id"))
        ot = it.get("oracle_type")
        if pid is None or ot not in _ORACLE_TYPES:
            continue
        mr = it.get("mr_class")
        reqs = it.get("requirement_ids")
        out[pid] = IrEntry(
            oracle_type=ot,
            mr_class=mr if mr in _MR_CLASSES else None,
            requirement_ids=[str(r) for r in reqs] if isinstance(reqs, list) else [],
        )
    return out


def _opt_count(v: Any) -> int | None:
    n = _to_int(v)
    return n if n is not None and n >= 0 else None


def _ir_for(ir: dict[int, IrEntry], pid: int) -> IrEntry:
    return ir.get(pid) or IrEntry("PBT_INVARIANT", None, [])


def _matches(oracle_name: str, case: JunitCase) -> bool:
    return bool(oracle_name) and (
        case.name == oracle_name or oracle_name in case.name or oracle_name in case.classname
    )


def build_results(
    language: Language,
    telemetry: list[dict[str, Any]],
    junit: list[JunitCase],
    ir: dict[int, IrEntry],
    secret_values: Iterable[str] = (),
) -> list[OracleResult]:
    """Merge telemetry and JUnit. The worse outcome wins; counterexamples are redacted."""
    values = tuple(secret_values)
    results: list[OracleResult] = []
    used: set[int] = set()
    for row in telemetry:
        name = str(row["oracle_name"])
        outcome: OracleOutcome = row.get("outcome") if row.get("outcome") in _VALID_OUTCOMES \
            else "ERROR"  # type: ignore[assignment]
        wall = _opt_count(row.get("wall_clock_ms")) or 0
        for i, case in enumerate(junit):
            if _matches(name, case):
                used.add(i)
                if _RANK[case.outcome] > _RANK[outcome]:
                    outcome = case.outcome
        pid = _to_int(row.get("property_id"))
        pid = pid if pid is not None else (_to_int(name) or 0)
        entry = _ir_for(ir, pid)
        cex = row.get("counterexample")
        seed = row.get("seed")
        results.append(OracleResult(
            oracle_name=name,
            property_id=pid,
            oracle_type=entry.oracle_type,
            mr_class=entry.mr_class,
            requirement_ids=entry.requirement_ids,
            language=language,
            outcome=outcome,
            counterexample=redact_with(str(cex), values) if cex is not None else None,
            hypothesis_examples_tried=_opt_count(row.get("examples_tried")),
            hypothesis_shrink_steps=_opt_count(row.get("shrink_steps")),
            seed=str(seed) if seed is not None else None,
            wall_clock_ms=wall,
        ))
    for i, case in enumerate(junit):
        if i in used:
            continue
        pid = _to_int(case.name) or 0
        entry = _ir_for(ir, pid)
        results.append(OracleResult(
            oracle_name=case.name or case.classname or "unnamed",
            property_id=pid,
            oracle_type=entry.oracle_type,
            mr_class=entry.mr_class,
            requirement_ids=entry.requirement_ids,
            language=language,
            outcome=case.outcome,
            counterexample=redact_with(case.message, values) if case.message else None,
            hypothesis_examples_tried=None,
            hypothesis_shrink_steps=None,
            seed=None,
            wall_clock_ms=case.time_ms,
        ))
    return results


def error_result(language: Language, name: str, message: str,
                 secret_values: Iterable[str] = ()) -> OracleResult:
    """An ERROR result for a harness that could not run (never counts as a pass)."""
    return OracleResult(
        oracle_name=name, property_id=0, oracle_type="PBT_INVARIANT", mr_class=None,
        requirement_ids=[], language=language, outcome="ERROR",
        counterexample=redact_with(message, tuple(secret_values)),
        hypothesis_examples_tried=None, hypothesis_shrink_steps=None, seed=None, wall_clock_ms=0,
    )
