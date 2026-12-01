"""The same engine on other domains: woodworking and the generic fallback."""

from __future__ import annotations

import asyncio

import pytest
from capme.epistemic.conflicts import conflicting_span_ids
from fastapi.testclient import TestClient

from notebook import demo, service
from notebook.csp_builder import build_csp_from_narration
from notebook.profiles import registry
from notebook.server import create_app
from notebook.state import state_from_spans

CAPTURED = "2025-01-01T00:00:00Z"


def run_through(profile_id, lines):
    profile = registry.get(profile_id)
    csps, texts = [], {}
    for number, line in enumerate(lines, 1):
        spans = [s for c in csps for s in c.provenance_ledger]
        csps.append(build_csp_from_narration(line, profile, state_from_spans(spans, profile, texts)))
        texts[number] = line
    return csps


def headline(csp):
    return csp.spoken_projection.bluf_headline


@pytest.mark.parametrize("profile_id", ["electronics", "woodworking", "generic"])
class TestSeededDemos:
    def test_the_demo_checks_itself_and_passes(self, profile_id):
        assert asyncio.run(demo.main(profile_id)) == 0

    def test_every_seeded_run_has_an_expectation(self, profile_id):
        count = len(service.load_demo_narrations(profile_id))
        assert set(demo.EXPECTED[profile_id]) == set(range(1, count + 1))

    def test_profile_files_load_and_hash(self, profile_id):
        profile = registry.get(profile_id)
        assert profile.id == profile_id and len(profile.content_hash()) == 64


class TestWoodworking:
    LINES = service.load_demo_narrations("woodworking")
    CSPS = run_through("woodworking", LINES)

    def test_a_normal_run_is_verified_and_spoken_in_woodworking_words(self):
        assert self.CSPS[1].epistemic_summary.earcon_cue.name == "CHIME_VERIFIED"
        assert headline(self.CSPS[1]).startswith("Run 2 recorded. Sanding with 220 grit. Smoothness is 7 out of ten.")

    def test_two_changes_in_one_run_are_flagged_by_name(self):
        assert "Multiple changes in run 4: finish, sanding" in headline(self.CSPS[3])

    def test_an_ambiguous_comparison_asks_the_question(self):
        assert service.needs_clarification(self.CSPS[5])
        assert not service.needs_clarification(self.CSPS[0])

    def test_the_engine_finds_a_contradiction_no_woodworking_rule_covers(self):
        assert conflicting_span_ids(self.CSPS[6].provenance_ledger) == {"run:7:prior:0", "ctx:run:6:change:0"}

    def test_a_coarser_result_after_finer_paper_is_a_fit_mismatch(self):
        assert "sanding went from 400 to 600 grit but smoothness fell from 9 to 5" in headline(self.CSPS[7])

    def test_spoken_numbers_use_the_profiles_own_units(self):
        csps = run_through("woodworking", ["Run 1: sanded with two hundred grit, took twenty minutes, smoothness is six"])
        values = {s.claim_predicate: s.value for s in csps[0].provenance_ledger if ":phrase:" not in s.span_id}
        assert values == {"grit": "200.0", "sanding_minutes": "20.0", "smoothness": "6.0"}

    def test_lower_is_better_for_sanding_time(self):
        profile = registry.get("woodworking")
        assert profile.variable("sanding_minutes").better == "lower"
        assert profile.variable("smoothness").better == "higher"

    def test_electronics_words_are_only_notes_here(self):
        entry = service.build_entry("Run 1: swapped the 10k resistor for 4.7k, voltage now 5.2", 1,
                                    registry.get("woodworking"))
        kinds = {s.span_id.split(":")[2] for s in service.own_spans(entry.csp)}
        assert kinds == {"note"}

    def test_the_causal_answer_uses_smoothness(self):
        result = service.causal_response_from_spans(
            "u", [s for c in self.CSPS for s in c.provenance_ledger], None, registry.get("woodworking"))
        assert result["metric"] == "smoothness" and result["isolated"]
        assert result["best_runs"] == [2]


class TestGeneric:
    LINES = service.load_demo_narrations("generic")
    CSPS = run_through("generic", LINES)

    def test_it_records_things_it_was_never_told_about(self):
        csps = run_through("generic", ["Run 1: The humidity is 40, the fan speed is 3"])
        names = {s.claim_predicate for s in csps[0].provenance_ledger if s.span_id.startswith("run:")}
        assert {"humidity", "fan_speed"} <= names

    def test_a_change_to_any_named_thing_is_recorded(self):
        csps = run_through("generic", ["Run 1: Changed the heater power to 300"])
        change = next(s for s in csps[0].provenance_ledger if ":change:" in s.span_id)
        assert (change.entity_key, change.claim_predicate, change.value) == (
            "heater_power", "heater_power_setting", "300.0")

    def test_a_change_with_no_stated_value_is_recorded_as_unknown(self):
        csps = run_through("generic", ["Run 1: Replaced the blade"])
        change = next(s for s in csps[0].provenance_ledger if ":change:" in s.span_id)
        assert change.value is None and change.claim_predicate == "blade_changed"

    def test_two_changes_are_flagged_even_when_the_second_has_no_verb(self):
        assert "Multiple changes in run 4: flour, proofing time" in headline(self.CSPS[3])

    def test_the_engine_still_finds_contradictions_between_runs(self):
        assert conflicting_span_ids(self.CSPS[5].provenance_ledger) == {"run:6:prior:0", "ctx:run:3:change:0"}

    def test_spoken_numbers_work_with_its_unit_list(self):
        csps = run_through("generic", ["Run 1: Changed the oven temperature to two hundred degrees"])
        change = next(s for s in csps[0].provenance_ledger if ":change:" in s.span_id)
        assert change.value == "200.0"

    def test_causal_without_a_declared_metric_uses_the_most_measured_variable(self):
        result = service.causal_response_from_spans(
            "u", [s for c in self.CSPS for s in c.provenance_ledger], None, registry.get("generic"),
            {n for n, c in enumerate(self.CSPS, 1) if c.epistemic_summary.has_unresolved_conflict})
        assert result["metric"] == "crumb_score" and result["found"]
        assert result["set_aside"] == [4]

    def test_nothing_measured_gives_a_plain_answer(self):
        result = service.causal_response_from_spans("u", [], None, registry.get("generic"))
        assert result["found"] is False and "Nothing has been measured" in result["answer"]


class TestSeedingThroughTheApi:
    @pytest.fixture
    def client(self, tmp_path):
        with TestClient(create_app(tmp_path / "n.sqlite3")) as client:
            yield client

    def test_each_profile_seeds_and_numbers_itself(self, client):
        wood = client.post("/demo/seed", params={"profile": "woodworking"}).json()
        generic = client.post("/demo/seed", params={"profile": "generic"}).json()
        electronics = client.post("/demo/seed").json()
        assert wood["seeded"] == list(range(1, 9))
        assert generic["seeded"] == list(range(1, 7))
        assert electronics["seeded"] == list(range(1, 12))

    def test_seeding_twice_adds_nothing(self, client):
        client.post("/demo/seed", params={"profile": "woodworking"})
        again = client.post("/demo/seed", params={"profile": "woodworking"}).json()
        assert again["seeded"] == [] and again["skipped"] == list(range(1, 9))

    def test_seeded_conflicts_match_the_expectations(self, client):
        client.post("/demo/seed", params={"profile": "woodworking"})
        runs = client.get("/runs", params={"profile": "woodworking"}).json()["runs"]
        assert [r["run_number"] for r in runs if r["has_conflict"]] == [4, 6, 7, 8]

    def test_the_timeline_view_is_in_the_profiles_words(self, client):
        client.post("/demo/seed", params={"profile": "woodworking"})
        view = client.get("/runs", params={"profile": "woodworking"}).json()["view"]
        tiles = {t["label"]: t for t in view["data"]["notebook.summary"]["value"]["tiles"]}
        assert tiles["Runs"]["value"] == 8 and "Latest smoothness" in tiles
