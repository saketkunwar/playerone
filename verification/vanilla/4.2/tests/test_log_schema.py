"""Tests for capme_verification.log.schema (Req 25.6-25.11)."""
from __future__ import annotations

import json
import uuid
from typing import Any

import pytest
from pydantic import ValidationError

from capme_verification.log import schema
from capme_verification.log.schema import (
    VanillaBaselineEvent,
    VerificationEvent,
    parse_event,
    to_line,
)
from helpers import (
    ALL_ORACLE_TYPES,
    COMPARISON_FIELDS,
    EVENT_FIELDS,
    NON_NULL_FIELDS,
    NULLABLE_FIELDS,
    PROPERTY_ORACLE_TYPES,
    make_caught_bug,
    make_event,
    make_vanilla_event,
)


def _invalid(d: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        parse_event(d)


# --------------------------------------------------------------------------- valid events


class TestValidEvents:
    def test_baseline_event_parses(self) -> None:
        ev = parse_event(make_event())
        assert isinstance(ev, VerificationEvent)
        assert not isinstance(ev, VanillaBaselineEvent)
        assert ev.task_id == "4.2"

    def test_required_field_list_matches_spec(self) -> None:
        assert set(VerificationEvent.model_fields) == set(EVENT_FIELDS)

    def test_event_id_is_a_uuid(self) -> None:
        ev = parse_event(make_event())
        assert isinstance(ev.event_id, uuid.UUID)
        assert ev.event_id.version == 4

    def test_all_optional_fields_populated(self) -> None:
        ev = parse_event(
            make_event(
                mr_class="IDEMPOTENT",
                counterexample="x=1",
                hypothesis_examples_tried=10,
                hypothesis_shrink_steps=2,
                stage_wall_clock_ms=100,
                mutation_kill_rate=0.9,
                surviving_mutants=[
                    {"file": "a.py", "line": 3, "operator": "AOR", "status": "SURVIVED", "patch": "-a+b"}
                ],
                vanilla_shadow_missed=True,
                false_positive_reason="why",
                arbiter_resolution="BOTH",
                token_cost_usd=0.01,
                langfuse_trace_id="trace-1",
                notes="n",
            )
        )
        assert ev.surviving_mutants is not None and ev.surviving_mutants[0].status == "SURVIVED"

    def test_empty_requirement_list_allowed(self) -> None:
        parse_event(make_event(requirement_ids=[]))

    def test_empty_surviving_mutants_list_allowed(self) -> None:
        parse_event(make_event(surviving_mutants=[]))


# --------------------------------------------------------------------------- required keys


class TestRequiredKeys:
    @pytest.mark.parametrize("field", EVENT_FIELDS)
    def test_missing_key_is_rejected(self, field: str) -> None:
        d = make_event()
        del d[field]
        _invalid(d)

    @pytest.mark.parametrize("field", NULLABLE_FIELDS)
    def test_nullable_field_accepts_explicit_null(self, field: str) -> None:
        d = make_event(**{field: None})
        parse_event(d)

    @pytest.mark.parametrize("field", NON_NULL_FIELDS)
    def test_non_nullable_field_rejects_null(self, field: str) -> None:
        _invalid(make_event(**{field: None}))

    def test_unknown_key_is_rejected(self) -> None:
        _invalid(make_event(surprise=1))

    def test_empty_dict_rejected(self) -> None:
        _invalid({})


# --------------------------------------------------------------------------- field rules


class TestFieldConstraints:
    def test_event_id_must_be_uuid4(self) -> None:
        _invalid(make_event(event_id=str(uuid.uuid1())))

    def test_event_id_must_parse(self) -> None:
        _invalid(make_event(event_id="not-a-uuid"))

    def test_event_id_accepts_uuid_object(self) -> None:
        parse_event(make_event(event_id=uuid.uuid4()))

    @pytest.mark.parametrize("ts", ["2025-01-02T03:04:05Z", "2025-01-02T03:04:05+00:00", "2025-01-02T03:04:05.123456+00:00"])
    def test_utc_timestamps_accepted(self, ts: str) -> None:
        ev = parse_event(make_event(ts_utc=ts))
        offset = ev.ts_utc.utcoffset()
        assert offset is not None and offset.total_seconds() == 0

    def test_naive_timestamp_rejected(self) -> None:
        _invalid(make_event(ts_utc="2025-01-02T03:04:05"))

    @pytest.mark.parametrize("ts", ["2025-01-02T03:04:05+01:00", "2025-01-02T03:04:05-05:00"])
    def test_non_utc_offset_rejected(self, ts: str) -> None:
        _invalid(make_event(ts_utc=ts))

    def test_garbage_timestamp_rejected(self) -> None:
        _invalid(make_event(ts_utc="yesterday"))

    def test_empty_project_id_rejected(self) -> None:
        _invalid(make_event(project_id=""))

    @pytest.mark.parametrize("tier", [0, 1, 2])
    def test_valid_tiers(self, tier: int) -> None:
        parse_event(make_event(tier=tier))

    @pytest.mark.parametrize("tier", [-1, 3, 99])
    def test_invalid_tiers(self, tier: int) -> None:
        _invalid(make_event(tier=tier))

    @pytest.mark.parametrize("stage", [0, 1, 6])
    def test_valid_stages(self, stage: int) -> None:
        parse_event(make_event(stage=stage))

    @pytest.mark.parametrize("stage", [-1, 7, 100])
    def test_invalid_stages(self, stage: int) -> None:
        _invalid(make_event(stage=stage))

    @pytest.mark.parametrize("otype", [t for t in ALL_ORACLE_TYPES if t != "VANILLA_BASELINE"])
    def test_every_oracle_type_accepted(self, otype: str) -> None:
        parse_event(make_event(oracle_type=otype))

    def test_unknown_oracle_type_rejected(self) -> None:
        _invalid(make_event(oracle_type="MAGIC"))

    @pytest.mark.parametrize(
        "mr", ["INVERTIVE", "IDEMPOTENT", "PERMUTATIVE", "ADDITIVE", "INCLUSIVE", "DIFFERENTIAL"]
    )
    def test_every_mr_class_accepted(self, mr: str) -> None:
        parse_event(make_event(mr_class=mr))

    def test_unknown_mr_class_rejected(self) -> None:
        _invalid(make_event(mr_class="COMMUTATIVE"))

    @pytest.mark.parametrize("outcome", ["CAUGHT_BUG", "PASSED", "FALSE_POSITIVE", "ARBITER_INVOKED", "SPEC_DISPUTE"])
    def test_every_outcome_accepted(self, outcome: str) -> None:
        # CAUGHT_BUG needs counterexample data for property oracles; use a non-property type here.
        parse_event(make_event(oracle_type="MUTATION_GATE", outcome=outcome))

    def test_unknown_outcome_rejected(self) -> None:
        _invalid(make_event(outcome="MAYBE"))

    @pytest.mark.parametrize("res", ["SPEC_UPDATED", "TEST_UPDATED", "BOTH", "WONTFIX"])
    def test_arbiter_resolutions_accepted(self, res: str) -> None:
        parse_event(make_event(arbiter_resolution=res))

    def test_unknown_arbiter_resolution_rejected(self) -> None:
        _invalid(make_event(arbiter_resolution="IGNORED"))

    @pytest.mark.parametrize("field", ["hypothesis_examples_tried", "hypothesis_shrink_steps", "stage_wall_clock_ms"])
    def test_negative_counters_rejected(self, field: str) -> None:
        _invalid(make_event(**{field: -1}))

    @pytest.mark.parametrize("field", ["hypothesis_examples_tried", "hypothesis_shrink_steps", "stage_wall_clock_ms"])
    def test_zero_counters_accepted(self, field: str) -> None:
        parse_event(make_event(**{field: 0}))

    @pytest.mark.parametrize("rate", [0, 0.0, 0.5, 1, 1.0])
    def test_kill_rate_in_range(self, rate: float) -> None:
        parse_event(make_event(mutation_kill_rate=rate))

    @pytest.mark.parametrize("rate", [-0.01, 1.01, 2])
    def test_kill_rate_out_of_range(self, rate: float) -> None:
        _invalid(make_event(mutation_kill_rate=rate))

    def test_negative_cost_rejected(self) -> None:
        _invalid(make_event(token_cost_usd=-0.01))

    def test_zero_cost_accepted(self) -> None:
        parse_event(make_event(token_cost_usd=0))

    def test_requirement_ids_must_be_list_of_str(self) -> None:
        _invalid(make_event(requirement_ids="25.1"))

    def test_stage_must_be_integer(self) -> None:
        _invalid(make_event(stage="three"))


class TestMutant:
    def _m(self, **kw: Any) -> dict[str, Any]:
        m = {"file": "a.py", "line": 3, "operator": "AOR", "status": "KILLED", "patch": "p"}
        m.update(kw)
        return m

    @pytest.mark.parametrize("status", ["KILLED", "SURVIVED", "TIMEOUT", "NO_COVERAGE", "ERROR"])
    def test_statuses(self, status: str) -> None:
        parse_event(make_event(surviving_mutants=[self._m(status=status)]))

    def test_bad_status(self) -> None:
        _invalid(make_event(surviving_mutants=[self._m(status="MAYBE")]))

    def test_missing_field(self) -> None:
        m = self._m()
        del m["patch"]
        _invalid(make_event(surviving_mutants=[m]))

    def test_extra_field(self) -> None:
        _invalid(make_event(surviving_mutants=[self._m(extra=1)]))


# --------------------------------------------------------------------------- CAUGHT_BUG rule (Req 25.9)


class TestCaughtBugRule:
    def test_counterexample_types_constant(self) -> None:
        assert schema.COUNTEREXAMPLE_TYPES == frozenset(PROPERTY_ORACLE_TYPES)

    @pytest.mark.parametrize("otype", PROPERTY_ORACLE_TYPES)
    def test_complete_caught_bug_accepted(self, otype: str) -> None:
        parse_event(make_caught_bug(otype))

    @pytest.mark.parametrize("otype", PROPERTY_ORACLE_TYPES)
    @pytest.mark.parametrize("missing", ["counterexample", "hypothesis_examples_tried", "hypothesis_shrink_steps"])
    def test_caught_bug_missing_any_of_three_rejected(self, otype: str, missing: str) -> None:
        d = make_caught_bug(otype)
        d[missing] = None
        _invalid(d)

    @pytest.mark.parametrize("otype", ["MUTATION_GATE", "STAGE0_CONTRADICTION", "ARBITER_DISPUTE", "JEV_EVAL"])
    def test_other_oracles_may_catch_bug_without_counterexample(self, otype: str) -> None:
        parse_event(make_event(oracle_type=otype, outcome="CAUGHT_BUG"))

    @pytest.mark.parametrize("outcome", ["PASSED", "FALSE_POSITIVE", "SPEC_DISPUTE", "ARBITER_INVOKED"])
    def test_other_outcomes_need_no_counterexample(self, outcome: str) -> None:
        parse_event(make_event(oracle_type="PBT_INVARIANT", outcome=outcome))

    def test_zero_values_count_as_non_null(self) -> None:
        parse_event(
            make_event(
                outcome="CAUGHT_BUG",
                counterexample="",
                hypothesis_examples_tried=0,
                hypothesis_shrink_steps=0,
            )
        )

    def test_vanilla_baseline_caught_bug_needs_no_counterexample(self) -> None:
        parse_event(make_vanilla_event(outcome="CAUGHT_BUG"))


# --------------------------------------------------------------------------- vanilla comparison


class TestVanillaBaseline:
    def test_full_event_parses_as_vanilla_type(self) -> None:
        ev = parse_event(make_vanilla_event())
        assert isinstance(ev, VanillaBaselineEvent)
        assert ev.vanilla_test_type_breakdown is not None
        assert ev.vanilla_test_type_breakdown.integration == 2

    def test_comparison_field_list_matches_spec(self) -> None:
        assert set(VanillaBaselineEvent.model_fields) - set(EVENT_FIELDS) == set(COMPARISON_FIELDS)

    @pytest.mark.parametrize("field", COMPARISON_FIELDS)
    def test_missing_comparison_field_rejected(self, field: str) -> None:
        d = make_vanilla_event()
        del d[field]
        _invalid(d)

    @pytest.mark.parametrize("field", COMPARISON_FIELDS)
    def test_comparison_fields_may_be_null(self, field: str) -> None:
        parse_event(make_vanilla_event(**{field: None}))

    def test_all_comparison_null(self) -> None:
        parse_event(make_vanilla_event(**{f: None for f in COMPARISON_FIELDS}))

    @pytest.mark.parametrize("field", COMPARISON_FIELDS)
    def test_comparison_field_rejected_on_other_oracle_types(self, field: str) -> None:
        d = make_event()
        d[field] = None
        _invalid(d)

    def test_vanilla_event_without_comparison_fields_rejected(self) -> None:
        _invalid(make_event(oracle_type="VANILLA_BASELINE"))

    def test_base_fields_still_required_on_vanilla(self) -> None:
        d = make_vanilla_event()
        del d["notes"]
        _invalid(d)

    def test_breakdown_requires_all_three_keys(self) -> None:
        _invalid(make_vanilla_event(vanilla_test_type_breakdown={"unit": 1, "integration": 2}))

    def test_breakdown_rejects_extra_key(self) -> None:
        _invalid(make_vanilla_event(vanilla_test_type_breakdown={"unit": 1, "integration": 2, "example_based": 3, "x": 4}))

    def test_vanilla_event_tier_and_stage_still_validated(self) -> None:
        _invalid(make_vanilla_event(tier=5))
        _invalid(make_vanilla_event(stage=9))


# --------------------------------------------------------------------------- serialization (Req 25.11)


class TestToLine:
    def test_single_line_ending_in_one_newline(self) -> None:
        line = to_line(parse_event(make_event(notes="a\nb")))
        assert line.endswith("\n")
        assert line.count("\n") == 1  # embedded newline is escaped

    def test_is_compact_sorted_json_object(self) -> None:
        line = to_line(parse_event(make_event()))
        obj = json.loads(line)
        assert list(obj) == sorted(obj)
        assert line.startswith('{"arbiter_resolution":null,')
        assert '","' in line and '": ' not in line

    def test_nulls_are_explicit(self) -> None:
        obj = json.loads(to_line(parse_event(make_event())))
        for f in NULLABLE_FIELDS:
            assert f in obj
        assert obj["counterexample"] is None
        assert obj["mr_class"] is None

    def test_every_field_present(self) -> None:
        obj = json.loads(to_line(parse_event(make_event())))
        assert set(obj) == set(EVENT_FIELDS)

    def test_vanilla_line_has_comparison_fields(self) -> None:
        obj = json.loads(to_line(parse_event(make_vanilla_event())))
        assert set(COMPARISON_FIELDS) <= set(obj)
        assert obj["vanilla_test_type_breakdown"] == {"unit": 6, "integration": 2, "example_based": 2}

    def test_non_ascii_is_not_escaped(self) -> None:
        line = to_line(parse_event(make_event(notes="héllo 日本語")))
        assert "héllo 日本語" in line
        assert "\\u" not in line

    def test_event_id_serialised_as_string(self) -> None:
        eid = str(uuid.uuid4())
        obj = json.loads(to_line(parse_event(make_event(event_id=eid))))
        assert obj["event_id"] == eid

    def test_serialisation_is_deterministic(self) -> None:
        d = make_event()
        assert to_line(parse_event(d)) == to_line(parse_event(d))

    def test_key_order_of_input_does_not_matter(self) -> None:
        d = make_event()
        reordered = dict(reversed(list(d.items())))
        assert to_line(parse_event(d)) == to_line(parse_event(reordered))


class TestRoundTrip:
    @pytest.mark.parametrize(
        "raw",
        [
            make_event(),
            make_event(notes="unicode ✓ and \"quotes\" and \\ backslash and \t tab"),
            make_event(ts_utc="2025-06-07T08:09:10.123456+00:00"),
            make_event(ts_utc="2025-06-07T08:09:10Z"),
            make_event(mutation_kill_rate=0.8571428571428571, token_cost_usd=0.000123),
            make_event(
                surviving_mutants=[
                    {"file": "a.py", "line": 1, "operator": "AOR", "status": "SURVIVED", "patch": "@@ -1 +1 @@\n-a\n+b"}
                ]
            ),
            make_caught_bug("METAMORPHIC", mr_class="PERMUTATIVE"),
            make_vanilla_event(),
            make_vanilla_event(**{f: None for f in COMPARISON_FIELDS}),
        ],
    )
    def test_serialise_then_parse_equals_original(self, raw: dict[str, Any]) -> None:
        ev = parse_event(raw)
        assert parse_event(json.loads(to_line(ev))) == ev

    def test_round_trip_keeps_vanilla_type(self) -> None:
        ev = parse_event(make_vanilla_event())
        again = parse_event(json.loads(to_line(ev)))
        assert isinstance(again, VanillaBaselineEvent)

    def test_double_round_trip_line_is_stable(self) -> None:
        ev = parse_event(make_vanilla_event())
        line1 = to_line(ev)
        line2 = to_line(parse_event(json.loads(line1)))
        assert line1 == line2
