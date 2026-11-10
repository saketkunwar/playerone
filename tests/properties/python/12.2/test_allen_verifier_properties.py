"""Locked property harness for task 12.2 (Allen_Verifier)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from hypothesis import given, settings, strategies as st

from capme.epistemic.allen import (
    COMP,
    OVERLAP,
    SEQUENTIAL,
    AllenRelation,
    Interval,
    classify_pair,
    compose,
    relation,
)


_ALL_RELATIONS = frozenset(AllenRelation)
_CONVERSE = {
    AllenRelation.BEFORE: AllenRelation.AFTER,
    AllenRelation.AFTER: AllenRelation.BEFORE,
    AllenRelation.MEETS: AllenRelation.MET_BY,
    AllenRelation.MET_BY: AllenRelation.MEETS,
    AllenRelation.OVERLAPS: AllenRelation.OVERLAPPED_BY,
    AllenRelation.OVERLAPPED_BY: AllenRelation.OVERLAPS,
    AllenRelation.STARTS: AllenRelation.STARTED_BY,
    AllenRelation.STARTED_BY: AllenRelation.STARTS,
    AllenRelation.DURING: AllenRelation.CONTAINS,
    AllenRelation.CONTAINS: AllenRelation.DURING,
    AllenRelation.FINISHES: AllenRelation.FINISHED_BY,
    AllenRelation.FINISHED_BY: AllenRelation.FINISHES,
    AllenRelation.EQUALS: AllenRelation.EQUALS,
}


def _intervals() -> st.SearchStrategy[Interval]:
    starts = st.one_of(st.just(float("-inf")), st.integers(-6, 6).map(float))
    ends = st.one_of(st.integers(-6, 6).map(float), st.just(float("inf")))
    return st.builds(Interval, starts, ends).filter(lambda x: x.start < x.end)


def _finite_intervals() -> st.SearchStrategy[Interval]:
    starts = st.integers(0, 5).map(float)
    ends = st.integers(1, 6).map(float)
    return st.builds(Interval, starts, ends).filter(lambda x: x.start < x.end)


def _expected_relation(a: Interval, b: Interval) -> AllenRelation:
    """Independent endpoint oracle from the Allen_Verifier design."""

    if a.end < b.start:
        return AllenRelation.BEFORE
    if b.end < a.start:
        return AllenRelation.AFTER
    if a.end == b.start:
        return AllenRelation.MEETS
    if b.end == a.start:
        return AllenRelation.MET_BY
    if a.start == b.start and a.end == b.end:
        return AllenRelation.EQUALS
    if a.start == b.start:
        return AllenRelation.STARTS if a.end < b.end else AllenRelation.STARTED_BY
    if a.end == b.end:
        return AllenRelation.FINISHES if a.start > b.start else AllenRelation.FINISHED_BY
    if b.start < a.start and a.end < b.end:
        return AllenRelation.DURING
    if a.start < b.start and b.end < a.end:
        return AllenRelation.CONTAINS
    return AllenRelation.OVERLAPS if a.start < b.start else AllenRelation.OVERLAPPED_BY


def _span_time(value: float) -> datetime | None:
    if value in (float("-inf"), float("inf")):
        return None
    return datetime(2020, 1, 1, tzinfo=UTC) + timedelta(days=value)


def _span(interval: Interval, value: str) -> SimpleNamespace:
    return SimpleNamespace(
        span_id=f"span-{interval.start}-{interval.end}-{value}",
        entity_key="entity",
        claim_predicate="state",
        value=value,
        valid_from=_span_time(interval.start),
        valid_to=_span_time(interval.end),
    )


def _name(value: object) -> str:
    name = getattr(value, "name", None)
    return name if isinstance(name, str) else str(value).rsplit(".", 1)[-1]


@settings(max_examples=200, deadline=None)
@given(a=_intervals(), b=_intervals())
def test_allen_relation_is_unique_and_converse_consistent(
    a: Interval, b: Interval
) -> None:
    """Property 15: all valid pairs have one relation and a converse."""

    actual = relation(a, b)
    assert actual in _ALL_RELATIONS
    assert actual == _expected_relation(a, b)
    assert relation(b, a) == _CONVERSE[actual]


@settings(max_examples=200, deadline=None)
@given(a=_intervals(), b=_intervals(), same_value=st.booleans())
def test_pair_classification_partitions_span_pairs(
    a: Interval, b: Interval, same_value: bool
) -> None:
    """Property 16: same values are consistent; different values use Allen classes."""

    left_value = "same" if same_value else "left"
    right_value = "same" if same_value else "right"
    result = classify_pair(_span(a, left_value), _span(b, right_value))
    label = _name(result)
    assert label in {"CONFLICT_DETECTED", "TEMPORAL_EVOLUTION", "CONSISTENT"}

    if same_value:
        assert label == "CONSISTENT"
        return

    allen = _expected_relation(a, b)
    expected = "CONFLICT_DETECTED" if allen in OVERLAP else "TEMPORAL_EVOLUTION"
    assert allen in OVERLAP or allen in SEQUENTIAL
    assert label == expected


@settings(max_examples=200, deadline=None)
@given(a=_finite_intervals(), b=_finite_intervals(), c=_finite_intervals())
def test_allen_composition_table_is_sound(
    a: Interval, b: Interval, c: Interval
) -> None:
    """Property 17: relation(a,c) is included in r(a,b) composed with r(b,c)."""

    r_ab = relation(a, b)
    r_bc = relation(b, c)
    r_ac = relation(a, c)
    assert len(COMP) == 13 * 13
    assert COMP[(r_ab, r_bc)] <= _ALL_RELATIONS
    assert r_ac in COMP[(r_ab, r_bc)]
    assert compose(frozenset({r_ab}), frozenset({r_bc})) == COMP[(r_ab, r_bc)]


@settings(max_examples=200, deadline=None)
@given(first=_finite_intervals(), second=_finite_intervals())
def test_composition_is_sound_for_containing_third_interval(
    first: Interval, second: Interval
) -> None:
    """Composition remains sound when the two input relations are sampled freely."""

    third = Interval(
        min(first.start, second.start) - 1.0,
        max(first.end, second.end) + 1.0,
    )
    r_ab = relation(first, second)
    r_bc = relation(second, third)
    assert relation(first, third) in COMP[(r_ab, r_bc)]
