"""Checker (a) as data: fit rules compared with the earlier runs, plus profile-driven headlines and tracer."""

from __future__ import annotations

from datetime import UTC, datetime

from capme.csp.models import ProvenanceSpan

from notebook import service, tracer
from notebook.csp_builder import build_csp_from_narration
from notebook.profiles import parse_profile, registry
from notebook.state import RunState, entity_of, state_from_spans

ELECTRONICS = registry.get("electronics")


def run_through(lines: list[str], profile=ELECTRONICS):
    """Build the lines in order, each checked against the runs before it."""
    csps = []
    texts = {}
    for line in lines:
        spans = [s for c in csps for s in c.provenance_ledger]
        csps.append(build_csp_from_narration(line, profile, state_from_spans(spans, profile, texts)))
        texts[len(csps)] = line
    return csps


def claims(csp):
    return [a.statement for a in csp.audit_claims]


class TestFitRuleNeedsEarlierRuns:
    def test_lower_resistance_with_lower_voltage_is_flagged(self):
        csps = run_through([
            "Run 1: Changed R1 to 4700 ohms, voltage now 5.0",
            "Run 2: Changed R1 to 1000 ohms, voltage now 4.2",
        ])
        assert csps[0].audit_claims == []
        assert claims(csps[1]) == [
            "R1 went from 4700 to 1000 ohms but output voltage also fell from 5 to 4.2 volts. Check the load."
        ]
        assert csps[1].epistemic_summary.has_unresolved_conflict

    def test_cited_spans_are_the_change_and_the_measurement(self):
        csps = run_through([
            "Run 1: Changed R1 to 4700 ohms, voltage now 5.0",
            "Run 2: Changed R1 to 1000 ohms, voltage now 4.2",
        ])
        assert csps[1].audit_claims[0].cited_span_ids == [
            "run:2:change:0", "run:2:meas:0", "ctx:run:1:change:0", "ctx:run:1:meas:0"
        ]

    def test_without_earlier_runs_nothing_is_flagged(self):
        csp = build_csp_from_narration("Run 2: Changed R1 to 1000 ohms, voltage now 4.2", ELECTRONICS, None)
        assert csp.audit_claims == []

    def test_lower_resistance_with_higher_voltage_is_fine(self):
        csps = run_through([
            "Run 1: Changed R1 to 4700 ohms, voltage now 5.0",
            "Run 2: Changed R1 to 1000 ohms, voltage now 5.6",
        ])
        assert csps[1].audit_claims == []

    def test_higher_resistance_is_not_covered_by_the_rule(self):
        csps = run_through([
            "Run 1: Changed R1 to 1000 ohms, voltage now 5.6",
            "Run 2: Changed R1 to 4700 ohms, voltage now 5.0",
        ])
        assert csps[1].audit_claims == []

    def test_stated_old_value_is_used_when_nothing_is_known(self):
        previous = RunState(measurements={"voltage_v": 5.3})
        csp = build_csp_from_narration(
            "Run 2: Changed R1 from 4700 to 1000 ohms, voltage now 4.2", ELECTRONICS, previous
        )
        assert "R1 went from 4700 to 1000 ohms" in claims(csp)[0]

    def test_unchanged_voltage_is_not_a_contradiction(self):
        csps = run_through([
            "Run 1: Changed R1 to 4700 ohms, voltage now 5.0",
            "Run 2: Changed R1 to 1000 ohms, voltage now 5.0",
        ])
        assert csps[1].audit_claims == []

    def test_seeded_demo_flags_only_the_expected_runs(self):
        csps = run_through(service.load_demo_narrations())
        flagged = [i for i, c in enumerate(csps, 1) if c.epistemic_summary.has_unresolved_conflict]
        assert flagged == [7, 8, 10, 11]
        assert "fell from 5.3 to 4.2" in claims(csps[9])[0]


class TestState:
    def test_last_stated_value_wins(self):
        csps = run_through(service.load_demo_narrations()[:6])
        state = state_from_spans([s for c in csps for s in c.provenance_ledger], ELECTRONICS)
        assert state.parameters[("R1", "resistance_ohms")] == 4700.0
        assert state.measurements["voltage_v"] == 5.3
        assert state.last_run == 6

    def test_entity_of_drops_the_run(self):
        span = ProvenanceSpan(
            span_id="run:3:change:0", source_title="t", byte_start=0, byte_end=1, entity_key="run:3:R1",
            claim_predicate="resistance_ohms", value="1", valid_from=datetime.now(UTC), recorded_at=datetime.now(UTC),
        )
        assert entity_of(span) == "R1"


class TestProfileWithoutFitRules:
    PROFILE = parse_profile({
        "id": "wood", "name": "Wood",
        "variables": [
            {"id": "grit", "label": "Grit", "kind": "parameter", "unit": "grit", "spoken_change": "{entity} sanded at grit {value:g}."},
            {"id": "smooth", "label": "Smoothness", "kind": "measurement", "better": "higher"},
            {"id": "sand_minutes", "label": "Sanding time", "kind": "measurement", "unit": "min", "better": "lower"},
        ],
        "change_rules": [{"id": "sand", "variable": "grit", "entity": "board", "pattern": "sanded with <<new>> grit"}],
        "measurement_rules": [
            {"id": "smooth", "variable": "smooth", "pattern": "smoothness\\s*<<filler>><<value>>"},
            {"id": "minutes", "variable": "sand_minutes", "pattern": "<<value>> minutes"},
        ],
        "metric": "smooth",
    })

    def test_no_fit_rules_means_no_mismatch_flags(self):
        csps = run_through([
            "Run 1: sanded with 120 grit, smoothness 5",
            "Run 2: sanded with 220 grit, smoothness 3",
        ], self.PROFILE)
        assert all(c.audit_claims == [] for c in csps)

    def test_headline_uses_profile_sentences_and_meets_the_word_minimum(self):
        csp = build_csp_from_narration("Run 1: sanded with 120 grit, smoothness 5", self.PROFILE)
        headline = csp.spoken_projection.bluf_headline
        assert "board sanded at grit 120." in headline
        assert "Smoothness reads 5." in headline
        assert len(headline.split()) >= 12

    def test_matrix_units_come_from_the_profile(self):
        csp = build_csp_from_narration("Run 1: sanded with 120 grit, 20 minutes", self.PROFILE)
        units = {a.attribute_id: a.unit for a in csp.comparative_matrix.attributes}
        assert units == {"grit": "grit", "sand_minutes": "min"}

    def test_multiple_changes_works_in_any_domain(self):
        profile = parse_profile({
            "id": "two", "name": "Two",
            "variables": [
                {"id": "a", "label": "A", "kind": "parameter"},
                {"id": "b", "label": "B", "kind": "parameter"},
            ],
            "change_rules": [
                {"id": "ca", "variable": "a", "entity": "alpha", "pattern": "set alpha to <<new>>"},
                {"id": "cb", "variable": "b", "entity": "beta", "pattern": "set beta to <<new>>"},
            ],
        })
        csp = build_csp_from_narration("Run 1: set alpha to 1 and set beta to 2", profile)
        assert claims(csp) == ["Multiple changes in run 1: alpha, beta. Cannot isolate cause."]

    def test_profile_ambiguity_phrase_is_flagged(self):
        profile = parse_profile({
            "id": "feel", "name": "Feel",
            "variables": [{"id": "a", "label": "A", "kind": "parameter"}],
            "change_rules": [{"id": "ca", "variable": "a", "entity": "alpha", "pattern": "set alpha to <<new>>"}],
            "ambiguity_phrases": ["\\bsmoother now\\b"],
        })
        csp = build_csp_from_narration("Run 1: set alpha to 1, feels smoother now", profile)
        assert csp.epistemic_summary.has_unresolved_conflict
        assert service.needs_clarification(csp)


class TestTracerDirection:
    def spans(self, values):
        now = datetime.now(UTC)
        out = []
        for run, value in enumerate(values, 1):
            if run > 1:
                out.append(ProvenanceSpan(span_id=f"run:{run}:change:0", source_title="t", byte_start=0, byte_end=1,
                    entity_key=f"run:{run}:X", claim_predicate="p", value="1", valid_from=now, recorded_at=now))
            out.append(ProvenanceSpan(span_id=f"run:{run}:meas:0", source_title="t", byte_start=0, byte_end=1,
                entity_key=f"run:{run}:m", claim_predicate="m", value=str(value), valid_from=now, recorded_at=now))
        return out

    def test_lower_is_better_counts_a_drop_as_improvement(self):
        result = tracer.find_cause_of_improvement(self.spans([10, 8]), metric="m", better="lower")
        assert result is not None
        assert result.improvement_traces[0].delta == 2

    def test_lower_is_better_ignores_a_rise(self):
        assert tracer.find_cause_of_improvement(self.spans([8, 10]), metric="m", better="lower") is None

    def test_neutral_variable_has_no_improvement(self):
        assert tracer.find_cause_of_improvement(self.spans([8, 10]), metric="m", better="neutral") is None

    def test_service_uses_the_profile_metric_and_direction(self):
        spans = self.spans([5.0, 5.4])
        for s in spans:  # relabel to the electronics voltage so the profile's default metric applies
            object.__setattr__(s, "claim_predicate", "voltage_v" if s.claim_predicate == "m" else s.claim_predicate)
        result = service.causal_response_from_spans("u", spans)
        assert result["found"] and result["metric"] == "voltage_v"
