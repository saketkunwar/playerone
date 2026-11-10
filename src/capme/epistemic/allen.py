"""Allen_Verifier: interval relations, composition table and pair classification
(design component 11; Req 12.1 to 12.8).

Absent ``valid_from`` is -inf and absent ``valid_to`` is +inf (Req 12.2). Intervals are
half-open with ``start < end``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from itertools import product
from types import MappingProxyType
from typing import Final, Protocol

__all__ = [
    "COMP",
    "OVERLAP",
    "SEQUENTIAL",
    "AllenRelation",
    "Interval",
    "PairClass",
    "classify_intervals",
    "classify_pair",
    "compose",
    "converse",
    "interval_of",
    "relation",
]


class AllenRelation(StrEnum):
    BEFORE = "<"
    AFTER = ">"
    MEETS = "m"
    MET_BY = "mi"
    OVERLAPS = "o"
    OVERLAPPED_BY = "oi"
    STARTS = "s"
    STARTED_BY = "si"
    DURING = "d"
    CONTAINS = "di"
    FINISHES = "f"
    FINISHED_BY = "fi"
    EQUALS = "="


_R = AllenRelation

OVERLAP: Final = frozenset(
    {_R.OVERLAPS, _R.OVERLAPPED_BY, _R.STARTS, _R.STARTED_BY, _R.DURING, _R.CONTAINS,
     _R.FINISHES, _R.FINISHED_BY, _R.EQUALS}
)  # Req 12.4
SEQUENTIAL: Final = frozenset({_R.BEFORE, _R.AFTER, _R.MEETS, _R.MET_BY})  # Req 12.5

_CONVERSE: Final[Mapping[AllenRelation, AllenRelation]] = MappingProxyType(
    {
        _R.BEFORE: _R.AFTER, _R.AFTER: _R.BEFORE,
        _R.MEETS: _R.MET_BY, _R.MET_BY: _R.MEETS,
        _R.OVERLAPS: _R.OVERLAPPED_BY, _R.OVERLAPPED_BY: _R.OVERLAPS,
        _R.STARTS: _R.STARTED_BY, _R.STARTED_BY: _R.STARTS,
        _R.DURING: _R.CONTAINS, _R.CONTAINS: _R.DURING,
        _R.FINISHES: _R.FINISHED_BY, _R.FINISHED_BY: _R.FINISHES,
        _R.EQUALS: _R.EQUALS,
    }
)


def converse(r: AllenRelation) -> AllenRelation:
    return _CONVERSE[r]


@dataclass(frozen=True)
class Interval:
    start: float  # epoch ms; -inf when absent
    end: float  # epoch ms; +inf when absent


def relation(a: Interval, b: Interval) -> AllenRelation:
    if a.end < b.start:
        return _R.BEFORE
    if b.end < a.start:
        return _R.AFTER
    if a.end == b.start:
        return _R.MEETS
    if b.end == a.start:
        return _R.MET_BY
    if a.start == b.start and a.end == b.end:
        return _R.EQUALS
    if a.start == b.start:
        return _R.STARTS if a.end < b.end else _R.STARTED_BY
    if a.end == b.end:
        return _R.FINISHES if a.start > b.start else _R.FINISHED_BY
    if b.start < a.start and a.end < b.end:
        return _R.DURING
    if a.start < b.start and b.end < a.end:
        return _R.CONTAINS
    return _R.OVERLAPS if a.start < b.start else _R.OVERLAPPED_BY


def _build_comp() -> Mapping[tuple[AllenRelation, AllenRelation], frozenset[AllenRelation]]:
    ivs = [Interval(float(s), float(e)) for s in range(6) for e in range(s + 1, 6)]
    acc: dict[tuple[AllenRelation, AllenRelation], set[AllenRelation]] = {
        (r1, r2): set() for r1 in AllenRelation for r2 in AllenRelation
    }
    for a, b, c in product(ivs, repeat=3):
        acc[relation(a, b), relation(b, c)].add(relation(a, c))
    return MappingProxyType({k: frozenset(v) for k, v in acc.items()})


COMP: Final[Mapping[tuple[AllenRelation, AllenRelation], frozenset[AllenRelation]]] = _build_comp()


def compose(r1: frozenset[AllenRelation], r2: frozenset[AllenRelation]) -> frozenset[AllenRelation]:
    out: set[AllenRelation] = set()
    for x in r1:
        for y in r2:
            out |= COMP[x, y]
    return frozenset(out)


class PairClass(StrEnum):
    CONFLICT_DETECTED = "CONFLICT_DETECTED"
    TEMPORAL_EVOLUTION = "TEMPORAL_EVOLUTION"
    CONSISTENT = "CONSISTENT"


class _SpanLike(Protocol):
    @property
    def value(self) -> str | None: ...
    @property
    def valid_from(self) -> object: ...
    @property
    def valid_to(self) -> object: ...


def _ms(moment: object, absent: float) -> float:
    if moment is None:
        return absent
    return float(moment.timestamp() * 1000)  # type: ignore[attr-defined]


def interval_of(span: _SpanLike) -> Interval:
    return Interval(_ms(span.valid_from, float("-inf")), _ms(span.valid_to, float("inf")))


def classify_intervals(a_value: str | None, a: Interval, b_value: str | None, b: Interval) -> PairClass:
    """Req 12.4 to 12.6 on already-converted valid-time intervals."""
    if a_value == b_value:
        return PairClass.CONSISTENT
    if relation(a, b) in OVERLAP:
        return PairClass.CONFLICT_DETECTED
    return PairClass.TEMPORAL_EVOLUTION


def classify_pair(a: _SpanLike, b: _SpanLike) -> PairClass:
    return classify_intervals(a.value, interval_of(a), b.value, interval_of(b))
