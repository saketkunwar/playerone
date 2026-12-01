"""Tests for the shared service logic."""

import pytest

from notebook import service
from notebook.service import NarrationError, build_entry, narration_lines


class TestBuildEntry:
    def test_run_number_is_taken_from_text(self):
        entry = build_entry("Run 4: Replaced R1 with 1000 ohm resistor, voltage now 5.6.", 99)
        assert entry.run_number == 4
        assert entry.text.startswith("Run 4")

    def test_missing_run_number_uses_next_run(self):
        entry = build_entry("Changed R1 to 3300 ohms, voltage reads 5.4", 10)
        assert entry.run_number == 10
        assert entry.text.startswith("Run 10: ")
        assert [s.span_id.split(":")[1] for s in entry.csp.provenance_ledger] == ["10", "10"]

    def test_empty_narration(self):
        with pytest.raises(NarrationError) as info:
            build_entry("   ", 1)
        assert info.value.code == "empty_narration"

    def test_too_long_narration(self):
        with pytest.raises(NarrationError) as info:
            build_entry("Run 1: " + "x" * service.MAX_NARRATION_CHARS, 1)
        assert info.value.code == "narration_too_long"

    def test_nothing_heard(self):
        with pytest.raises(NarrationError) as info:
            build_entry("Okay, um, so", 1)
        assert info.value.code == "nothing_heard"
        assert "did not catch" in info.value.spoken

    def test_ambiguous_comparison_is_kept_and_needs_clarification(self):
        entry = build_entry("Run 8: Made some changes, it's better now.", 8)
        assert service.needs_clarification(entry.csp)


class TestNarrationLines:
    def test_skips_blank_comment_and_non_narration_lines(self):
        content = "# comment\n\nPROJECT ROOT: /tmp\nRun 1: voltage reads 5.0\n- Run 2 is a bullet\n  run 3: x"
        assert narration_lines(content) == ["Run 1: voltage reads 5.0", "run 3: x"]

    def test_demo_narrations_are_eleven_runs(self):
        assert len(service.load_demo_narrations()) == 11


class TestReferenceRun:
    def test_reads_number_from_answer(self):
        assert service.reference_run_from_answer("better than run 6") == 6
        assert service.reference_run_from_answer("6") == 6

    def test_no_number(self):
        assert service.reference_run_from_answer("the last one") is None
