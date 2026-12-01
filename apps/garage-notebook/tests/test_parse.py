"""Tests for the parse module."""

import pytest

from notebook import parse

from notebook.parse import (
    _extract_changes,
    _extract_measurements,
    _parse_resistance,
    Narration,
    narration_to_span,
    parse_narration,
)


class TestParseResistance:
    def test_basic_value(self):
        assert _parse_resistance("10000", "") == 10000.0
    
    def test_kilo_prefix(self):
        assert _parse_resistance("10", "k") == 10000.0
        assert _parse_resistance("4.7", "K") == 4700.0
    
    def test_mega_prefix(self):
        assert _parse_resistance("1", "M") == 1000000.0


class TestExtractChanges:
    def test_swapped_resistor(self):
        text = "Swapped the 10k resistor for 4.7k"
        changes = _extract_changes(text, run_number=1)
        assert len(changes) == 1
        assert changes[0].entity_key == "R1"
        assert changes[0].predicate == "resistance_ohms"
        assert changes[0].old_value == 10000.0
        assert changes[0].new_value == 4700.0
    
    def test_changed_r1(self):
        text = "Changed R1 from 10000 to 4700 ohms"
        changes = _extract_changes(text, run_number=1)
        assert len(changes) == 1
        assert changes[0].entity_key == "R1"
        assert changes[0].old_value == 10000.0
        assert changes[0].new_value == 4700.0
    
    def test_replaced_resistor(self):
        text = "Replaced 10k with 4.7k"
        changes = _extract_changes(text, run_number=1)
        assert len(changes) == 1


class TestExtractMeasurements:
    def test_voltage_now_reads(self):
        text = "output voltage now reads 3.1"
        measurements = _extract_measurements(text, run_number=1)
        assert len(measurements) == 1
        assert measurements[0].predicate == "voltage_v"
        assert measurements[0].value == 3.1
    
    def test_voltage_with_v_suffix(self):
        text = "voltage now 5.6V"
        measurements = _extract_measurements(text, run_number=1)
        assert len(measurements) == 1


class TestParseNarration:
    def test_basic_narration(self):
        text = "Swapped the 10k resistor for 4.7k, output voltage now reads 3.1."
        narration = parse_narration(text)
        
        assert narration.run_number == 1
        assert len(narration.changes) == 1
        assert len(narration.measurements) == 1
        assert narration.changes[0].new_value == 4700.0
        assert narration.measurements[0].value == 3.1
    
    def test_narration_with_run_number(self):
        text = "Run 5: Changed R1 from 10000 to 4700 ohms, voltage now 5.6V."
        narration = parse_narration(text)
        
        assert narration.run_number == 5
        assert len(narration.changes) == 1
    
    def test_complex_narration(self):
        text = "Run 3: Swapped the 4.7k resistor for 2.2k, output voltage now reads 5.4."
        narration = parse_narration(text)
        
        assert narration.run_number == 3
        assert len(narration.changes) == 1
        assert len(narration.measurements) == 1
        assert narration.changes[0].new_value == 2200.0
        assert narration.measurements[0].value == 5.4


class TestRegressionChanges:
    def test_changed_entity_to_value(self):
        changes = _extract_changes("Changed R1 to 2200 ohms", run_number=5)
        assert len(changes) == 1
        assert changes[0].entity_key == "R1"
        assert changes[0].predicate == "resistance_ohms"
        assert changes[0].new_value == 2200.0
        assert changes[0].old_value is None

    def test_changed_to_does_not_become_generic_change(self):
        changes = _extract_changes("Changed R1 to 2200 ohms", run_number=5)
        assert all(c.predicate == "resistance_ohms" for c in changes)

    def test_replaced_entity_with_value(self):
        changes = _extract_changes("Replaced R1 with 1000 ohm resistor", run_number=4)
        assert len(changes) == 1
        assert changes[0].entity_key == "R1"
        assert changes[0].new_value == 1000.0

    def test_swapped_entity_back_to_value(self):
        changes = _extract_changes("Swapped R1 back to 4700 ohms", run_number=9)
        assert len(changes) == 1
        assert changes[0].entity_key == "R1"
        assert changes[0].new_value == 4700.0

    def test_swapped_entity_for_value_still_works(self):
        changes = _extract_changes("Swapped R1 for 4700 ohms", run_number=6)
        assert len(changes) == 1
        assert changes[0].new_value == 4700.0


class TestSpanByteRange:
    def test_ranges_count_bytes_not_characters_and_cover_the_clause(self):
        text = "Run 3: Changed R1 to 2200 \u03a9, voltage now 5.4."
        narration = parse_narration(text)
        spans = narration_to_span(narration)
        data = text.encode("utf-8")
        assert len(data) > len(text)
        by_kind = {s.span_id.split(":")[2]: data[s.byte_start : s.byte_end].decode("utf-8") for s in spans}
        assert by_kind["change"] == "Run 3: Changed R1 to 2200 \u03a9"
        assert by_kind["meas"] == "voltage now 5.4"

    def test_a_span_cites_only_the_clause_that_said_it(self):
        text = "Run 7: Changed R1 to 3300 ohms and voltage now 5.1"
        spans = narration_to_span(parse_narration(text))
        data = text.encode("utf-8")
        assert {s.span_id: data[s.byte_start : s.byte_end].decode() for s in spans} == {
            "run:7:change:0": "Run 7: Changed R1 to 3300 ohms",
            "run:7:meas:0": "voltage now 5.1",
        }

    def test_decimal_points_and_thousands_do_not_split_a_clause(self):
        assert [text[a:b] for text in ["Run 1: voltage now 5.2, R1 is 3,300 ohms."]
                for a, b in parse._clauses(text)] == ["Run 1: voltage now 5.2", "R1 is 3,300 ohms"]


class TestSpanIntervals:
    def test_entity_keys_are_the_same_in_every_run(self):
        first = narration_to_span(parse_narration("Run 1: Changed R1 to 4700 ohms, voltage now 5.0"))
        second = narration_to_span(parse_narration("Run 2: Changed R1 to 2200 ohms, voltage now 5.2"))
        assert {s.entity_key for s in first} == {s.entity_key for s in second} == {"R1", "voltage_v"}

    def test_a_parameter_stays_valid_until_changed_and_a_measurement_is_an_instant(self):
        spans = {s.span_id.split(":")[2]: s for s in narration_to_span(
            parse_narration("Run 1: Changed R1 to 4700 ohms, voltage now 5.0"))}
        assert spans["change"].valid_to is None
        assert spans["meas"].valid_to is not None and spans["meas"].valid_to > spans["meas"].valid_from

    def test_a_stated_old_value_becomes_a_prior_span_closed_at_this_run(self):
        spans = narration_to_span(parse_narration("Run 3: Changed R1 from 4700 to 2200 ohms, voltage now 5.4"))
        prior = [s for s in spans if ":prior:" in s.span_id]
        assert len(prior) == 1
        assert prior[0].value == "4700.0" and prior[0].valid_from is None
        change = next(s for s in spans if ":change:" in s.span_id)
        assert prior[0].valid_to == change.valid_from

    def test_no_prior_span_without_a_stated_old_value(self):
        spans = narration_to_span(parse_narration("Run 3: Changed R1 to 2200 ohms"))
        assert not [s for s in spans if ":prior:" in s.span_id]


class TestMeasurementRegressions:
    def test_voltage_with_colon(self):
        measurements = _extract_measurements("voltage: 5.4V", run_number=1)
        assert [m.value for m in measurements] == [5.4]

    def test_voltage_with_v_suffix_is_recorded_once(self):
        measurements = _extract_measurements("voltage 5.4V", run_number=1)
        assert [m.value for m in measurements] == [5.4]

    def test_current_reading(self):
        measurements = _extract_measurements("current reads 0.5 A", run_number=2)
        assert len(measurements) == 1
        assert measurements[0].predicate == "current_a"
        assert measurements[0].entity_key == "current_a"
        assert measurements[0].value == 0.5

    def test_swapped_entity_has_no_invented_old_value(self):
        changes = _extract_changes("Swapped R1 for 3300 ohms", run_number=7)
        assert changes[0].old_value is None


class TestSpeechRecognizerPhrasing:
    """Forms a speech recognizer produces: spaced letters, number words, kilo ohm, 'is'."""

    @pytest.mark.parametrize(
        ("text", "voltage"),
        [
            ("Run 11 changed R1 to 3300 ohms voltage reads 5.4", 5.4),
            ("changed R 1 to 3300 ohms voltage is 5.4 volts", 5.4),
            ("I changed R1 to 2200 ohms and the voltage is now 5.5", 5.5),
            ("changed resistor one to 2200 ohms voltage went up to 5.5 volts", 5.5),
            ("replaced the resistor with 1000 ohms measured 5.6 volts", 5.6),
            ("swapped the 10 kilo ohm resistor for 4.7 kilo ohm, output voltage now reads 3.1", 3.1),
            ("swapped the 10 k resistor for 4.7 k output voltage five point two", 5.2),
            ("changed R1 to 3,300 ohms and voltage is 5.4", 5.4),
        ],
    )
    def test_change_and_measurement_found(self, text, voltage):
        narration = parse_narration(text)
        assert len(narration.changes) == 1
        assert [m.value for m in narration.measurements] == [voltage]

    def test_spaced_letter_becomes_entity(self):
        narration = parse_narration("changed R 1 to 3300 ohms")
        assert narration.changes[0].entity_key == "R1"
        assert narration.changes[0].new_value == 3300.0

    def test_kilo_ohm_words_become_thousands(self):
        narration = parse_narration("swapped the 10 kilo ohm resistor for 4.7 kilo ohm")
        assert narration.changes[0].old_value == 10000.0
        assert narration.changes[0].new_value == 4700.0

    def test_comma_thousands(self):
        narration = parse_narration("changed R1 to 3,300 ohms")
        assert narration.changes[0].new_value == 3300.0

    def test_gerund_swapping(self):
        narration = parse_narration("the output reads 3.1 V after swapping the 10k for 4.7k")
        assert len(narration.changes) == 1
        assert narration.changes[0].new_value == 4700.0

    def test_original_text_is_kept_as_source(self):
        text = "changed R 1 to 3300 ohms"
        assert parse_narration(text).raw_text == text

    def test_normalize_leaves_plain_text_alone(self):
        from notebook.parse import normalize_speech

        assert normalize_speech("Run 7: Swapped R1 for 3300 ohms") == "Run 7: Swapped R1 for 3300 ohms"


class TestSpokenNumberWords:
    """Speech recognizers often return number words instead of digits."""

    def test_whole_number_words_before_a_unit(self):
        assert parse.normalize_speech("voltage reads five volts") == "voltage reads 5 volts"
        assert "10k" in parse.normalize_speech("a ten k resistor")
        assert "47 hundred" not in parse.normalize_speech("forty seven hundred ohms")

    def test_run_number_words(self):
        assert parse.find_run_number(parse.normalize_speech("run twelve voltage 5 volts")) == 12
        assert parse.find_run_number(parse.normalize_speech("Run one started")) == 1

    def test_words_to_int(self):
        assert parse.words_to_int("forty seven") == 47
        assert parse.words_to_int("two thousand two hundred") == 2200
        assert parse.words_to_int("banana") is None

    def test_plain_words_are_left_alone(self):
        assert parse.normalize_speech("it is one change, oh well") == "it is one change, oh well"

    def test_full_spoken_narration(self):
        narration = parse.parse_narration(
            "run two swapped the ten k resistor for four point seven k output voltage now reads five point two"
        )
        assert narration is not None
        assert narration.run_number == 2
        assert [c.new_value for c in narration.changes] == [4700.0]
        assert [m.value for m in narration.measurements] == [5.2]


class TestProfileDrivenParsing:
    """The parser applies whatever profile it is given."""

    def baking(self):
        from notebook.profiles import parse_profile

        return parse_profile({
            "id": "baking", "name": "Baking",
            "variables": [
                {"id": "oven_temp_c", "label": "Oven temperature", "kind": "parameter", "unit": "C"},
                {"id": "flour_g", "label": "Flour", "kind": "parameter", "unit": "g", "unit_scales": {"k": 1000}},
                {"id": "crumb_score", "label": "Crumb score", "kind": "measurement", "better": "higher"},
            ],
            "change_rules": [
                {"id": "set_oven", "variable": "oven_temp_c", "entity": "oven",
                 "pattern": "set (?:the )?oven (?:from <<old>> )?to <<new>>"},
                {"id": "flour", "variable": "flour_g", "entity": "flour",
                 "pattern": "used <<new>>\\s*(?:g|grams|kilos?)? of flour"},
            ],
            "measurement_rules": [
                {"id": "crumb", "variable": "crumb_score", "pattern": "crumb(?: score)?\\s*<<filler>><<value>>"},
            ],
            "speech_fixes": [{"from": "crum", "to": "crumb"}],
            "metric": "crumb_score",
        })

    def test_non_electronics_profile_parses_changes_and_measurements(self):
        profile = self.baking()
        narration = parse_narration("Run 2: set the oven from 180 to 200, crumb score now 7", profile)
        assert narration is not None
        assert narration.run_number == 2
        assert [(c.entity_key, c.predicate, c.old_value, c.new_value) for c in narration.changes] == [
            ("oven", "oven_temp_c", 180.0, 200.0)
        ]
        assert [(m.predicate, m.value) for m in narration.measurements] == [("crumb_score", 7.0)]

    def test_electronics_words_mean_nothing_in_another_profile(self):
        narration = parse_narration("Run 1: swapped the 10k resistor for 4.7k, voltage now 5.2", self.baking())
        assert narration is not None
        assert narration.changes == [] and narration.measurements == []

    def test_unit_prefix_scales_come_from_the_variable(self):
        changes = _extract_changes("used 2k of flour", 1, self.baking())
        assert changes[0].new_value == 2000.0

    def test_profile_speech_fix_runs_before_parsing(self):
        narration = parse_narration("Run 1: crum score is 6", self.baking())
        assert narration is not None
        assert [(m.predicate, m.value) for m in narration.measurements] == [("crumb_score", 6.0)]

    def test_electronics_speech_fixes_from_the_phone(self):
        # What the phone's recognizer actually returned.
        text = "Run one started with a 10k register out with voltage reach 5 volts"
        narration = parse_narration(text)
        assert narration is not None
        assert narration.run_number == 1
        assert [(m.predicate, m.value) for m in narration.measurements] == [("voltage_v", 5.0)]
        assert "resistor" in parse.normalize_speech(text)
        assert narration.raw_text == text  # the original words stay as the source

    def test_malformed_number_is_skipped_not_fatal(self):
        found = _extract_changes("changed R1 to 1.2.3 ohms", 1)
        assert all(c.predicate != "resistance_ohms" for c in found)

    def test_compiled_rules_are_cached_per_profile_content(self):
        profile = self.baking()
        first = parse._compiled(profile)
        assert parse._compiled(profile) is first


class TestBareSpokenNumbers:
    """"smoothness is six" has no unit word after the number, so the verb before it is the clue."""

    def test_numbers_after_a_verb_of_stating_a_value(self):
        assert parse.normalize_speech("smoothness is six") == "smoothness is 6"
        assert parse.normalize_speech("voltage now five point two") == "voltage now 5.2"
        assert parse.normalize_speech("moisture reads twelve") == "moisture reads 12"
        assert parse.normalize_speech("temperature was two hundred and ten") == "temperature was 210"

    @pytest.mark.parametrize("text", [
        "it is one change",
        "that was one of those days",
        "there is one more thing",
        "I changed one thing at a time",
        "it was one time only",
        "oh well",
    ])
    def test_ordinary_phrases_are_left_alone(self, text):
        assert parse.normalize_speech(text) == text

    def test_a_full_narration_with_no_units_at_all(self):
        from notebook.profiles import registry

        narration = parse_narration("run three the smoothness is six", registry.get("woodworking"))
        assert narration is not None and narration.run_number == 3
        assert [(m.predicate, m.value) for m in narration.measurements] == [("smoothness", 6.0)]
