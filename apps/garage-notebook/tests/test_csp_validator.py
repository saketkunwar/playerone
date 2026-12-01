"""Tests for the validator wrapper. These use the engine's real validator."""

import pytest

from notebook.csp_builder import build_csp_from_narration
from notebook.csp_validator import validate_csp_wrapper
from notebook.service import load_demo_narrations

NARRATION = "Run 2: Swapped the 10k resistor for 4.7k, output voltage now reads 5.2."


def test_valid_csp_passes():
    csp = build_csp_from_narration(NARRATION)
    assert validate_csp_wrapper(csp, NARRATION) is True


@pytest.mark.parametrize("narration", load_demo_narrations())
def test_every_seeded_narration_passes(narration):
    csp = build_csp_from_narration(narration)
    assert validate_csp_wrapper(csp, narration) is True


def test_short_headline_is_rejected():
    csp = build_csp_from_narration(NARRATION)
    short = csp.spoken_projection.model_copy(update={"bluf_headline": "Run 2 done"})
    bad = csp.model_copy(update={"spoken_projection": short})
    with pytest.raises(ValueError, match="headline"):
        validate_csp_wrapper(bad, NARRATION)


def test_span_outside_source_is_rejected():
    csp = build_csp_from_narration(NARRATION)
    with pytest.raises(ValueError, match="source bytes"):
        validate_csp_wrapper(csp, "Run 2")


def test_non_ascii_narration_passes():
    text = "Run 3: Changed R1 to 2200 \u03a9, voltage now 5.4."
    csp = build_csp_from_narration(text)
    assert validate_csp_wrapper(csp, text) is True
