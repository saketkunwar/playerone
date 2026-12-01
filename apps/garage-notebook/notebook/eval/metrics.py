"""Scoring for the parser evaluation. Pure functions, no I/O.

An *item* is one change or measurement a sentence states. A case lists the items a person reads in
the sentence (``expected``) and what must not be produced (``forbidden``). A parser's output is
scored against that answer key:

- covered:   an expected item the parser produced with the right value.
- wrong:     a produced item for an expected variable with the wrong value, or any produced item
             that a ``forbidden`` entry names. The gate is: wrong must be 0.
- spurious:  a produced item that matches no expected item and no forbidden entry. Reported, not gated,
             because the answer key can miss a legitimate item.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

Value = float | str | None


@dataclass(frozen=True)
class Item:
    kind: str  # "change" or "measurement"
    variable: str
    old: Value = None
    new: Value = None  # a measurement's value is kept in ``new``

    @staticmethod
    def from_expected(raw: dict[str, Any]) -> Item:
        if raw["kind"] == "measurement":
            return Item("measurement", raw["variable"], None, raw["value"])
        return Item("change", raw["variable"], raw.get("old"), raw["new"])


def same_value(a: Value, b: Value) -> bool:
    if isinstance(a, str) and isinstance(b, str):
        return a.casefold() == b.casefold()
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and not isinstance(b, bool):
        return math.isclose(float(a), float(b), rel_tol=0.0, abs_tol=1e-9)
    return a is None and b is None


def _agrees(expected: Item, produced: Item) -> bool:
    """Same kind, variable and new value. An old value is compared only when both state one."""
    if (expected.kind, expected.variable) != (produced.kind, produced.variable):
        return False
    if not same_value(expected.new, produced.new):
        return False
    if expected.old is not None and produced.old is not None and not same_value(expected.old, produced.old):
        return False
    return True


def _forbids(spec: dict[str, str], produced: Item) -> bool:
    if "variable" in spec and spec["variable"] != produced.variable:
        return False
    if "kind" in spec and spec["kind"] != produced.kind:
        return False
    return bool(spec)


@dataclass
class CaseScore:
    case_id: str
    expected: int = 0
    covered: int = 0
    wrong: list[Item] = field(default_factory=list)
    spurious: list[Item] = field(default_factory=list)
    missing: list[Item] = field(default_factory=list)
    produced: int = 0


def score_case(case_id: str, expected: list[Item], forbidden: list[dict[str, str]], produced: list[Item]) -> CaseScore:
    score = CaseScore(case_id, expected=len(expected), produced=len(produced))
    unmatched = list(expected)
    for item in produced:
        hit = next((e for e in unmatched if _agrees(e, item)), None)
        if hit is not None:
            unmatched.remove(hit)
            score.covered += 1
            continue
        same_variable = any((e.kind, e.variable) == (item.kind, item.variable) for e in expected)
        if same_variable or any(_forbids(spec, item) for spec in forbidden):
            score.wrong.append(item)
        else:
            score.spurious.append(item)
    score.missing = unmatched
    return score


@dataclass
class Totals:
    cases: int = 0
    expected: int = 0
    covered: int = 0
    produced: int = 0
    wrong: int = 0
    spurious: int = 0

    @property
    def coverage(self) -> float:
        return self.covered / self.expected if self.expected else 1.0

    @property
    def wrong_value_rate(self) -> float:
        return self.wrong / self.produced if self.produced else 0.0


def total(scores: list[CaseScore]) -> Totals:
    totals = Totals(cases=len(scores))
    for s in scores:
        totals.expected += s.expected
        totals.covered += s.covered
        totals.produced += s.produced
        totals.wrong += len(s.wrong)
        totals.spurious += len(s.spurious)
    return totals


def regressions(rules_only: list[Item], with_llm: list[Item]) -> list[Item]:
    """Items the rules produced that the run with the LLM lost or changed. The gate is: none."""
    return [item for item in rules_only if not any(_agrees(item, other) and _agrees(other, item) for other in with_llm)]


@dataclass
class EarconScore:
    """Conflict handling over a demo, compared with the hand-written expected earcon per run."""

    runs: int = 0
    matched: int = 0
    false_conflicts: list[int] = field(default_factory=list)  # produced an alert where a verified chime was expected
    missed_conflicts: list[int] = field(default_factory=list)  # produced a chime where an alert was expected

    @property
    def false_conflict_rate(self) -> float:
        return len(self.false_conflicts) / self.runs if self.runs else 0.0


def score_earcon(run: int, expected: str, produced: str, into: EarconScore) -> None:
    into.runs += 1
    if expected == produced:
        into.matched += 1
    elif expected == "CHIME_VERIFIED":
        into.false_conflicts.append(run)
    elif produced == "CHIME_VERIFIED":
        into.missed_conflicts.append(run)
