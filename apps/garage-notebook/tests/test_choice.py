"""Choice variables: a value that is one of a profile's allowed words, such as a finish."""

from __future__ import annotations

import copy
import json
from typing import Any

import pytest

from notebook import parse, service
from notebook.profiles import ProfileError, parse_profile, registry
from notebook.profiles.model import Profile, expand
from notebook.state import state_from_spans

PROFILE_DATA: dict[str, Any] = {
    "id": "choicetest",
    "name": "Choice test",
    "variables": [
        {"id": "finish_type", "label": "Finish", "kind": "choice", "allowed": ["oil", "wax", "shellac", "varnish"],
         "spoken_change": "Finish is {value}."},
        {"id": "coats", "label": "Coats", "kind": "parameter", "unit": "coats", "unit_words": ["coat", "coats"],
         "spoken_change": "{value:g} coats of finish."},
        {"id": "smoothness", "label": "Smoothness", "kind": "measurement", "unit": "/10", "aliases": ["smoothness"],
         "spoken": "Smoothness is {value:g} out of ten."},
    ],
    "change_rules": [
        {"id": "finish_from", "variable": "finish_type", "entity": "finish",
         "pattern": r"(?:switch(?:ed|ing)|chang(?:ed|ing)|went)\s+(?:the\s+)?finish\s+from\s+<<old_choice>>\s+to\s+<<new_choice>>"},
        {"id": "finish_is", "variable": "finish_type", "entity": "finish",
         "pattern": r"(?:appl(?:ied|ying)|using|used)\s+<<new_choice>>"},
        {"id": "coats", "variable": "coats", "entity": "coats", "pattern": r"(?:put on|applied)\s+<<new>>\s*coats?"},
    ],
    "measurement_rules": [
        {"id": "smooth", "variable": "smoothness", "pattern": r"smooth(?:ness)?\s*<<filler>><<value>>"},
    ],
}


def make_profile(**changes: Any) -> Profile:
    data = copy.deepcopy(PROFILE_DATA)
    data.update(changes)
    return parse_profile(data, source="test profile")


@pytest.fixture
def profile() -> Profile:
    return make_profile()


def chain(profile: Profile, narrations: list[str]) -> list[service.BuiltEntry]:
    entries: list[service.BuiltEntry] = []
    for text in narrations:
        spans = [s for e in entries for s in e.csp.provenance_ledger]
        previous = state_from_spans(spans, profile, {e.run_number: e.text for e in entries})
        entries.append(service.build_entry(text, len(entries) + 1, profile, previous))
    return entries


# ---- the profile model --------------------------------------------------------------------------


def test_a_choice_variable_needs_allowed_words() -> None:
    data = copy.deepcopy(PROFILE_DATA)
    data["variables"][0]["allowed"] = []
    with pytest.raises(ProfileError, match="needs allowed words"):
        parse_profile(data)


def test_only_a_choice_variable_has_allowed_words() -> None:
    data = copy.deepcopy(PROFILE_DATA)
    data["variables"][1]["allowed"] = ["one"]
    with pytest.raises(ProfileError, match="only a choice variable"):
        parse_profile(data)


@pytest.mark.parametrize("words", [["Oil"], ["oil", "oil"], ["two words"], ["x" * 21], ["1oil"]])
def test_allowed_words_are_checked(words: list[str]) -> None:
    data = copy.deepcopy(PROFILE_DATA)
    data["variables"][0]["allowed"] = words
    with pytest.raises(ProfileError):
        parse_profile(data)


def test_a_choice_cannot_use_a_number_format() -> None:
    data = copy.deepcopy(PROFILE_DATA)
    data["variables"][0]["spoken_change"] = "Finish is {value:g}."
    with pytest.raises(ProfileError, match="word"):
        parse_profile(data)


def test_a_choice_has_no_unit() -> None:
    data = copy.deepcopy(PROFILE_DATA)
    data["variables"][0]["unit"] = "grit"
    with pytest.raises(ProfileError, match="no unit"):
        parse_profile(data)


def test_choice_and_number_placeholders_are_not_mixed() -> None:
    data = copy.deepcopy(PROFILE_DATA)
    data["change_rules"][1]["pattern"] = r"used\s+<<new>>"
    with pytest.raises(ProfileError, match="new_choice"):
        parse_profile(data)
    data = copy.deepcopy(PROFILE_DATA)
    data["change_rules"][2]["pattern"] = r"put on\s+<<new_choice>>"
    with pytest.raises(ProfileError, match="pattern needs <<new>>"):
        parse_profile(data)


def test_a_choice_cannot_be_in_a_fit_rule() -> None:
    data = copy.deepcopy(PROFILE_DATA)
    data["fit_rules"] = [{"id": "f", "when": {"variable": "finish_type", "direction": "increase"},
                          "expect": {"variable": "smoothness", "direction": "increase"}, "message": "{entity}"}]
    with pytest.raises(ProfileError, match="numeric parameter"):
        parse_profile(data)


def test_expand_matches_whole_allowed_words_only() -> None:
    import re

    pattern = re.compile(expand(r"to <<new_choice>>", "", ("oil", "wax")), re.IGNORECASE)
    assert pattern.search("changed to wax today")
    assert pattern.search("changed to WAX")
    assert not pattern.search("changed to waxed")
    assert not re.compile(expand(r"to <<new_choice>>", "", ())).search("to anything")


def test_a_profile_without_choices_serializes_and_hashes_as_before() -> None:
    for info in registry.list():
        profile = registry.get(info.id)
        dumped = json.dumps(profile.model_dump(mode="json", by_alias=True))
        has_choice = any(v.kind == "choice" for v in profile.variables)
        assert ('"allowed"' in dumped) == has_choice, info.id  # only a profile with a choice shows the field
    assert registry.get("electronics").content_hash() == "417d4a69bc62be819ba695484dfc58618850c1620bffa1d5b7a2956af7c10d0f"
    # woodworking and generic changed on purpose (version 2): they turned open_fields on.
    assert registry.get("woodworking").content_hash() == "e07207857326b835577cc449075ee78c7aa191828fc6366cce967c597d5a4fdd"
    assert registry.get("generic").content_hash() == "86cd18f5a07584ef019719f16f252f138870637f9980f0f20fdf8af4a59bfd1c"


def test_a_choice_profile_keeps_its_allowed_words_when_dumped() -> None:
    dumped = make_profile().model_dump(mode="json", by_alias=True)
    assert dumped["variables"][0]["allowed"] == ["oil", "wax", "shellac", "varnish"]
    assert "allowed" not in dumped["variables"][1]
    assert parse_profile(dumped).content_hash() == make_profile().content_hash()


# ---- parsing -------------------------------------------------------------------------------------


def test_a_choice_change_reads_the_old_and_new_word(profile: Profile) -> None:
    narration = parse.parse_narration("Run 2: Switched the finish from Oil to WAX, smoothness is 7.", profile)
    assert narration is not None
    assert [(c.entity_key, c.predicate, c.old_value, c.new_value) for c in narration.changes] == [("finish", "finish_type", "oil", "wax")]
    assert [(m.predicate, m.value) for m in narration.measurements] == [("smoothness", 7.0)]


def test_a_choice_change_without_an_old_word(profile: Profile) -> None:
    narration = parse.parse_narration("Run 1: Applied shellac.", profile)
    assert narration is not None
    assert [(c.old_value, c.new_value) for c in narration.changes] == [(None, "shellac")]


def test_a_word_that_is_not_allowed_is_not_a_change(profile: Profile) -> None:
    narration = parse.parse_narration("Run 1: Applied lacquer.", profile)
    assert narration is not None and narration.changes == []


def test_a_longer_word_does_not_match_an_allowed_one(profile: Profile) -> None:
    narration = parse.parse_narration("Run 1: Applied waxed paper.", profile)
    assert narration is not None and narration.changes == []


def test_numeric_changes_still_parse_as_numbers(profile: Profile) -> None:
    narration = parse.parse_narration("Run 3: Put on 2 coats, smoothness is 8.", profile)
    assert narration is not None
    assert [(c.predicate, c.new_value) for c in narration.changes] == [("coats", 2.0)]


# ---- runs, state and conflicts --------------------------------------------------------------------


def test_the_span_holds_the_word_and_the_headline_says_it(profile: Profile) -> None:
    (entry,) = chain(profile, ["Applied oil."])
    spans = [s for s in entry.csp.provenance_ledger if s.span_id.startswith("run:1:change")]
    assert [(s.claim_predicate, s.value) for s in spans] == [("finish_type", "oil")]
    assert "Finish is oil" in entry.csp.spoken_projection.bluf_headline
    assert entry.csp.epistemic_summary.earcon_cue is not None
    assert entry.csp.epistemic_summary.earcon_cue.name == "CHIME_VERIFIED"


def test_a_consistent_old_word_is_not_a_conflict(profile: Profile) -> None:
    entries = chain(profile, ["Applied oil.", "Switched the finish from oil to wax."])
    assert entries[1].csp.epistemic_summary.earcon_cue.name == "CHIME_VERIFIED"  # type: ignore[union-attr]
    assert "Finish is wax" in entries[1].csp.spoken_projection.bluf_headline


def test_a_wrong_old_word_is_a_conflict_the_engine_finds(profile: Profile) -> None:
    entries = chain(profile, ["Applied oil.", "Switched the finish from oil to wax.", "Switched the finish from shellac to oil."])
    third = entries[2].csp
    assert third.epistemic_summary.earcon_cue.name == "ALERT_CONFLICT"  # type: ignore[union-attr]
    assert "finish was wax after run 2, but run 3 says it was shellac before the change" in third.spoken_projection.bluf_headline


def test_the_state_remembers_the_last_word(profile: Profile) -> None:
    entries = chain(profile, ["Applied oil.", "Switched the finish from oil to wax, smoothness is 7."])
    spans = [s for e in entries for s in e.csp.provenance_ledger]
    state = state_from_spans(spans, profile, {e.run_number: e.text for e in entries})
    assert state.parameters[("finish", "finish_type")] == "wax"
    assert state.measurements == {"smoothness": 7.0}


def test_the_matrix_cell_holds_the_word(profile: Profile) -> None:
    (entry,) = chain(profile, ["Applied oil, smoothness is 7."])
    matrix = entry.csp.comparative_matrix
    assert matrix is not None
    values = {c.attribute_id: c.value for c in matrix.cells}
    assert values == {"finish_type": "oil", "smoothness": 7.0}


def test_two_choice_changes_in_one_run_are_multiple_changes() -> None:
    data = copy.deepcopy(PROFILE_DATA)
    data["variables"].append({"id": "wood", "label": "Wood", "kind": "choice", "allowed": ["oak", "ash"], "spoken_change": "Wood is {value}."})
    data["change_rules"].append({"id": "wood_is", "variable": "wood", "entity": "wood", "pattern": r"(?:chose|picked)\s+<<new_choice>>"})
    profile = parse_profile(data)
    (entry,) = chain(profile, ["Applied oil and chose ash."])
    assert entry.csp.epistemic_summary.earcon_cue.name == "ALERT_CONFLICT"  # type: ignore[union-attr]
    assert "Multiple changes in run 1: finish, wood" in entry.csp.spoken_projection.bluf_headline
