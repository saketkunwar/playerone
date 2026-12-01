"""Profile model, loader and registry."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from notebook.profiles import ProfileError, ProfileRegistry, UnknownProfile, load_profile_file, parse_profile
from notebook.profiles.model import MAX_PATTERN_CHARS

BUILTIN = Path(__file__).resolve().parent.parent / "notebook" / "profiles" / "builtin"


def minimal() -> dict:
    return {
        "id": "baking",
        "name": "Baking",
        "variables": [
            {"id": "oven_temp_c", "label": "Oven temperature", "kind": "parameter", "unit": "C"},
            {"id": "crumb_score", "label": "Crumb score", "kind": "measurement", "better": "higher",
             "spoken": "Crumb score is {value:g}."},
        ],
        "change_rules": [
            {"id": "set_temp", "variable": "oven_temp_c", "entity": "oven",
             "pattern": "set (?:the )?oven to <<new>>"},
        ],
        "measurement_rules": [
            {"id": "crumb", "variable": "crumb_score", "pattern": "crumb(?: score)?\\s*<<filler>><<value>>"},
        ],
        "metric": "crumb_score",
    }


def problem_text(data: dict) -> str:
    with pytest.raises(ProfileError) as info:
        parse_profile(data)
    return str(info.value)


class TestValidProfiles:
    def test_minimal_profile_loads(self):
        profile = parse_profile(minimal())
        assert profile.id == "baking"
        assert profile.variable("crumb_score") is not None
        assert profile.variable("missing") is None

    def test_builtin_electronics_loads(self):
        profile = load_profile_file(BUILTIN / "electronics.json")
        assert profile.metric == "voltage_v"
        assert profile.variable("resistance_ohms").scale_for("k") == 1000
        assert profile.variable("resistance_ohms").scale_for("K") == 1000
        assert profile.variable("resistance_ohms").scale_for("") == 1.0

    def test_content_hash_is_stable_and_changes_with_content(self):
        first = parse_profile(minimal())
        again = parse_profile(minimal())
        changed = minimal()
        changed["version"] = 2
        assert first.content_hash() == again.content_hash()
        assert first.content_hash() != parse_profile(changed).content_hash()


class TestInvalidProfiles:
    def test_unknown_field_rejected(self):
        data = minimal()
        data["surprise"] = 1
        assert "surprise" in problem_text(data)

    def test_bad_id_rejected(self):
        data = minimal()
        data["id"] = "Not An Id"
        assert "id" in problem_text(data)

    def test_unknown_variable_in_change_rule(self):
        data = minimal()
        data["change_rules"][0]["variable"] = "nope"
        assert "unknown variable" in problem_text(data)

    def test_change_rule_needs_new_group(self):
        data = minimal()
        data["change_rules"][0]["pattern"] = "set the oven"
        assert "<<new>>" in problem_text(data)

    def test_change_rule_needs_an_entity_source(self):
        data = minimal()
        del data["change_rules"][0]["entity"]
        assert "entity" in problem_text(data)

    def test_measurement_rule_needs_value(self):
        data = minimal()
        data["measurement_rules"][0]["pattern"] = "crumb score"
        assert "<<value>>" in problem_text(data)

    def test_parameter_cannot_be_measured(self):
        data = minimal()
        data["measurement_rules"][0]["variable"] = "oven_temp_c"
        assert "not a measurement" in problem_text(data)

    def test_duplicate_variable_rejected(self):
        data = minimal()
        data["variables"].append(copy.deepcopy(data["variables"][0]))
        assert "defined twice" in problem_text(data)

    def test_metric_must_be_a_measurement(self):
        data = minimal()
        data["metric"] = "oven_temp_c"
        assert "metric" in problem_text(data)

    def test_all_problems_are_listed_together(self):
        data = minimal()
        data["id"] = "BAD"
        data["surprise"] = 1
        text = problem_text(data)
        assert "id" in text and "surprise" in text


class TestPatternSafety:
    @pytest.mark.parametrize("pattern", ["(a+)+ <<new>>", "(\\w*)* <<new>>", "(?:x+){2,} <<new>>"])
    def test_nested_quantifiers_rejected(self, pattern):
        data = minimal()
        data["change_rules"][0]["pattern"] = pattern
        assert "nested quantifiers" in problem_text(data)

    def test_oversized_pattern_rejected(self):
        data = minimal()
        data["change_rules"][0]["pattern"] = "a" * MAX_PATTERN_CHARS + " <<new>>"
        assert "longer than" in problem_text(data)

    def test_pattern_that_does_not_compile_rejected(self):
        data = minimal()
        data["change_rules"][0]["pattern"] = "set (oven <<new>>"
        assert "does not compile" in problem_text(data)

    def test_ambiguity_phrase_is_checked_too(self):
        data = minimal()
        data["ambiguity_phrases"] = ["(a+)+"]
        assert "nested quantifiers" in problem_text(data)

    def test_template_cannot_reach_attributes(self):
        data = minimal()
        data["variables"][1]["spoken"] = "{value.__class__}"
        assert "unknown field" in problem_text(data) or "format" in problem_text(data)

    def test_template_rejects_unknown_field(self):
        data = minimal()
        data["variables"][1]["spoken"] = "Score {secret}"
        assert "unknown field" in problem_text(data)

    def test_fit_rule_names_must_exist(self):
        data = minimal()
        data["fit_rules"] = [{
            "id": "f", "when": {"variable": "oven_temp_c", "direction": "increase"},
            "expect": {"variable": "ghost", "direction": "increase"}, "message": "x",
        }]
        assert "ghost" in problem_text(data)


class TestRegistry:
    def test_lists_builtins(self, tmp_path):
        reg = ProfileRegistry(tmp_path)
        assert [i.id for i in reg.list()] == ["electronics", "generic", "joinery", "woodworking"]
        assert all(i.built_in for i in reg.list())

    def test_user_profile_is_listed_and_loaded(self, tmp_path):
        (tmp_path / "baking.json").write_text(json.dumps(minimal()), encoding="utf-8")
        reg = ProfileRegistry(tmp_path)
        assert {i.id for i in reg.list()} == {"electronics", "generic", "joinery", "woodworking", "baking"}
        assert reg.get("baking").name == "Baking"
        assert not reg.is_built_in("baking")

    def test_builtin_cannot_be_replaced_by_a_user_file(self, tmp_path):
        data = minimal()
        data["id"] = "electronics"
        (tmp_path / "electronics.json").write_text(json.dumps(data), encoding="utf-8")
        reg = ProfileRegistry(tmp_path)
        assert reg.get("electronics").name == "Electronics bench"
        assert "built-in" in reg.problems()["electronics"]

    def test_file_name_must_match_id(self, tmp_path):
        (tmp_path / "other.json").write_text(json.dumps(minimal()), encoding="utf-8")
        reg = ProfileRegistry(tmp_path)
        assert "other" in reg.problems()
        with pytest.raises(UnknownProfile):
            reg.get("baking")

    def test_broken_file_is_reported_not_fatal(self, tmp_path):
        (tmp_path / "broken.json").write_text("{not json", encoding="utf-8")
        reg = ProfileRegistry(tmp_path)
        assert [i.id for i in reg.list()] == ["electronics", "generic", "joinery", "woodworking"]
        assert "not valid JSON" in reg.problems()["broken"]

    def test_unknown_profile(self, tmp_path):
        with pytest.raises(UnknownProfile):
            ProfileRegistry(tmp_path).get("nope")
