"""The engine's own reasoning drives the notebook: Allen intervals, Belnap values, the earcon rule.

These tests call the engine's functions directly on the CSPs the notebook built, so they fail if the
notebook ever goes back to deciding these things by itself.
"""

from __future__ import annotations

from capme.csp.earcon_rule import verified_cue
from capme.csp.models import Earcon, EdgeKind, EpistemicDerivation, NodeStatus
from capme.epistemic.allen import PairClass, interval_of, relation
from capme.epistemic.belnap import Belnap, claim_value, dominant, node_value
from capme.epistemic.conflicts import classified_pairs, conflicting_span_ids, is_unresolved

from notebook import service
from notebook.csp_builder import build_csp_from_narration
from notebook.csp_validator import validate_csp_wrapper
from notebook.profiles import registry
from notebook.state import state_from_spans

P = registry.get("electronics")


def run_through(lines, profile=P):
    csps, texts = [], {}
    for number, line in enumerate(lines, 1):
        spans = [s for c in csps for s in c.provenance_ledger]
        csps.append(build_csp_from_narration(line, profile, state_from_spans(spans, profile, texts)))
        texts[number] = line
    return csps, texts


DEMO = service.load_demo_narrations()
DEMO_CSPS, DEMO_TEXTS = run_through(DEMO)


class TestAllenIntervals:
    def test_a_legitimate_change_meets_the_value_it_replaces(self):
        csp = DEMO_CSPS[2]  # run 3 changes R1 from 4700 to 2200
        pairs = {(a.span_id, b.span_id): (relation(interval_of(a), interval_of(b)).value, k)
                 for a, b, k in classified_pairs(csp.provenance_ledger)}
        assert pairs[("run:3:change:0", "ctx:run:2:change:0")] == ("mi", PairClass.TEMPORAL_EVOLUTION)

    def test_a_stated_old_value_that_matches_is_consistent(self):
        csp = DEMO_CSPS[2]
        kinds = {(a.span_id, b.span_id): k for a, b, k in classified_pairs(csp.provenance_ledger)}
        assert kinds[("run:3:prior:0", "ctx:run:2:change:0")] is PairClass.CONSISTENT

    def test_a_stated_old_value_that_disagrees_is_a_contradiction_found_by_the_engine(self):
        csp = DEMO_CSPS[10]  # run 11 says R1 was 10k, but run 10 left it at 1000
        assert conflicting_span_ids(csp.provenance_ledger) == {"run:11:prior:0", "ctx:run:10:change:0"}
        assert is_unresolved(csp.provenance_ledger)
        claim = csp.audit_claims[0]
        assert claim.derivation is EpistemicDerivation.CONFLICT_DETECTED
        assert set(claim.cited_span_ids) == {"run:11:prior:0", "ctx:run:10:change:0"}

    def test_the_engine_found_it_even_though_no_domain_rule_fired(self):
        # Run 11's change fits the profile's rule (resistance fell, voltage rose).
        from notebook.checker import run_all_checkers
        spans = [s for s in DEMO_CSPS[10].provenance_ledger if s.span_id.startswith("run:11")]
        state = state_from_spans([s for c in DEMO_CSPS[:10] for s in c.provenance_ledger], P, DEMO_TEXTS)
        result = run_all_checkers(spans, DEMO[10], spans[0].valid_from, P, state, {("R1", "resistance_ohms"): 10000.0}, 11)
        assert result.conflicts == []

    def test_two_different_readings_of_one_variable_in_a_run_contradict_each_other(self):
        csps, _ = run_through(["Run 1: voltage now 5.0 and output 6.0"])
        assert conflicting_span_ids(csps[0].provenance_ledger) == {"run:1:meas:0", "run:1:meas:1"}
        assert csps[0].epistemic_summary.has_unresolved_conflict

    def test_runs_are_placed_strictly_after_each_other(self):
        csps, _ = run_through(["Run 1: voltage now 5.0", "Run 2: voltage now 5.1", "Run 3: voltage now 5.2"])
        starts = [s.valid_from for c in csps for s in c.provenance_ledger if s.span_id.startswith("run:")]
        assert starts == sorted(starts) and len(set(starts)) == len(starts)

    def test_precedes_edges_come_from_the_engine(self):
        edges = {(e.source, e.target, e.kind) for e in DEMO_CSPS[2].visual_topology.edges}
        assert ("ctx:run:2:change:0", "run:3:change:0", EdgeKind.PRECEDES) in edges
        assert ("ctx:run:2:meas:0", "run:3:meas:0", EdgeKind.PRECEDES) in edges


class TestBelnapAndEarcon:
    def test_only_the_nodes_in_conflict_are_marked(self):
        nodes = {n.id: n for n in DEMO_CSPS[10].visual_topology.nodes}
        assert {i for i, n in nodes.items() if n.status is NodeStatus.CONFLICT} == {
            "run:11:prior:0", "ctx:run:10:change:0"}
        assert node_value(nodes["run:11:prior:0"]) is Belnap.B
        assert node_value(nodes["run:11:change:0"]) is Belnap.T

    def test_a_clean_run_is_directly_extracted_with_the_verified_chime(self):
        csp = DEMO_CSPS[1]
        assert dominant(csp) is EpistemicDerivation.DIRECT_EXTRACTION
        assert csp.epistemic_summary.earcon_cue is Earcon.CHIME_VERIFIED
        assert not any(n.status is NodeStatus.CONFLICT for n in csp.visual_topology.nodes)

    def test_dominant_derivation_and_earcon_are_the_engines_for_every_run(self):
        for number, csp in enumerate(DEMO_CSPS, 1):
            assert csp.epistemic_summary.dominant_derivation is dominant(csp), number
            assert csp.epistemic_summary.earcon_cue is verified_cue(csp), number

    def test_a_conflict_claim_is_belnap_both(self):
        claim = DEMO_CSPS[10].audit_claims[0]
        assert claim_value(claim, DEMO_CSPS[10]) is Belnap.B

    def test_the_conflicted_runs_are_exactly_the_expected_ones(self):
        flagged = [n for n, c in enumerate(DEMO_CSPS, 1) if c.epistemic_summary.earcon_cue is Earcon.ALERT_CONFLICT]
        assert flagged == [7, 8, 10, 11]


class TestEvidence:
    def test_every_span_carries_the_words_it_cites(self):
        csp = DEMO_CSPS[6]  # run 7: two changes and a reading
        texts = {s.span_id: s.text for s in csp.provenance_ledger}
        assert texts["run:7:change:0"] == "Run 7: Swapped R1 for 3300 ohms"
        assert texts["run:7:change:1"] == "changed capacitor C1"
        assert texts["run:7:meas:0"] == "voltage now 5.1"
        assert texts["ctx:run:6:change:0"] == "Run 6: Swapped R1 for 4700 ohms"

    def test_the_ambiguous_phrase_is_cited_exactly(self):
        csp = DEMO_CSPS[7]  # run 8
        phrase = next(s for s in csp.provenance_ledger if ":phrase:" in s.span_id)
        assert phrase.text == "it's better now"
        assert csp.audit_claims[0].cited_span_ids == [phrase.span_id]

    def test_the_multiple_changes_claim_cites_only_the_changes(self):
        assert DEMO_CSPS[6].audit_claims[0].cited_span_ids == ["run:7:change:0", "run:7:change:1"]

    def test_a_stored_csp_validates_again_against_the_narrations(self):
        for number, csp in enumerate(DEMO_CSPS, 1):
            earlier = {n: t for n, t in DEMO_TEXTS.items() if n != number}
            assert validate_csp_wrapper(csp, DEMO[number - 1], number, earlier)

    def test_confidence_is_left_for_the_engine_and_not_invented(self):
        assert all(c.confidence is None for csp in DEMO_CSPS for c in csp.audit_claims)


class TestSpokenProjection:
    def test_compare_names_the_run_before_this_one(self):
        triggers = {t.phrase: t.mapped_action_id for t in DEMO_CSPS[4].spoken_projection.grammar_triggers}
        assert triggers["compare to run 4"] == "compare_run_4"

    def test_the_first_run_has_nothing_to_compare_to(self):
        phrases = [t.phrase for t in DEMO_CSPS[0].spoken_projection.grammar_triggers]
        assert not any(p.startswith("compare to run") for p in phrases)

    def test_glance_selection_names_the_most_important_node(self):
        prompt = DEMO_CSPS[10].spoken_projection.voice_options_prompt
        assert prompt.startswith("Most important: ")
