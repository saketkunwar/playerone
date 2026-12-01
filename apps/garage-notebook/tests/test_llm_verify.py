"""The verifier decides what a model's proposal may become. Properties and examples."""

from __future__ import annotations

import re
import string
from typing import Literal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic import ValidationError

from notebook.llm import verify as v
from notebook.llm.proposal import MAX_ITEMS, Proposal, ProposedItem
from notebook.profiles import registry

PROFILE = registry.get("joinery")
WORDS = PROFILE.variable("finish_type").allowed  # type: ignore[union-attr]


def one(text: str, **fields: object) -> v.Verdict:
    return v.verify(PROFILE, text, Proposal(items=[ProposedItem(**fields)]))  # type: ignore[arg-type]


def reason(verdict: v.Verdict) -> str:
    assert len(verdict.rejected) == 1 and not verdict.accepted, verdict
    return verdict.rejected[0].reason


# ---- properties -----------------------------------------------------------------------------------


@given(text=st.text(alphabet=string.ascii_letters + string.digits + " ,.", min_size=0, max_size=60),
       quote=st.text(alphabet=string.ascii_letters + string.digits + " ,.", min_size=1, max_size=40))
def test_a_quote_that_is_not_in_the_narration_is_always_rejected(text: str, quote: str) -> None:
    if quote in text:
        return
    assert reason(one(text, kind="change", variable="grit", new=120, quote=quote)) == "quote_not_verbatim"


@given(n=st.integers(1, 2000), delta=st.integers(1, 500))
def test_a_changed_number_is_always_rejected(n: int, delta: int) -> None:
    text = f"Sanded with {n} grit"
    assert reason(one(text, kind="change", variable="grit", new=n + delta, quote=text)) == "value_not_in_quote"
    assert reason(one(text, kind="change", variable="grit", new=n * 1.5 + 0.25, quote=text)) == "value_not_in_quote"


@given(n=st.integers(1, 2000))
def test_the_number_the_quote_states_is_accepted(n: int) -> None:
    text = f"Sanded with {n} grit"
    verdict = one(text, kind="change", variable="grit", new=n, quote=text)
    assert [(a.entity, a.new) for a in verdict.accepted] == [("sanding", float(n))]


@given(name=st.text(alphabet=string.ascii_lowercase + "_", min_size=1, max_size=20))
def test_a_variable_the_profile_does_not_declare_is_always_rejected(name: str) -> None:
    if PROFILE.variable(name) is not None:
        return
    assert reason(one("Sanded with 120 grit", kind="change", variable=name, new=120, quote="Sanded with 120 grit")) == "unknown_variable"


@given(word=st.text(alphabet=string.ascii_lowercase, min_size=2, max_size=12))
def test_a_choice_word_outside_the_allowed_list_is_always_rejected(word: str) -> None:
    if word in WORDS:
        return
    text = f"Applied {word}"
    # A word such as "if" is refused earlier, as not an assertion. Either way it is never stored.
    assert reason(one(text, kind="change", variable="finish_type", new=word, quote=text)) in {"word_not_allowed", "not_an_assertion"}


@pytest.mark.parametrize("word", WORDS)
def test_an_allowed_choice_word_in_the_quote_is_accepted(word: str) -> None:
    text = f"Applied {word.upper()} to the head"
    verdict = one(text, kind="change", variable="finish_type", new=word, quote=f"Applied {word.upper()}")
    assert [(a.entity, a.new) for a in verdict.accepted] == [("finish", word)]


@given(n=st.integers(1, 2000), filler=st.sampled_from(["maybe", "perhaps", "I think", "probably", "not", "tomorrow", "I will try"]))
def test_a_doubt_a_negation_or_a_plan_is_never_stored(n: int, filler: str) -> None:
    text = f"{filler} {n} grit"
    assert reason(one(text, kind="change", variable="grit", new=n, quote=text)) == "not_an_assertion"


SENTENCES = [
    ("Sanded with 120 grit, smoothness is 5.", "grit"), ("Weight is 640 grams.", "weight_g"), ("Applied oil.", "finish_type"),
    ("Head diameter now 70 millimetres.", "head_dia_mm"), ("Strike score is 7.", "strike_score"), ("Dried for 12 hours.", "drying_hours"),
]


@settings(max_examples=200)
@given(data=st.data())
def test_every_accepted_item_is_stated_in_its_own_quote(data: st.DataObject) -> None:
    """Whatever the model proposes, an accepted item's quote is in the text and states its value."""
    text, _ = data.draw(st.sampled_from(SENTENCES))
    variable = data.draw(st.sampled_from([x.id for x in PROFILE.variables]))
    kind: Literal["change", "measurement"] = "measurement" if PROFILE.variable(variable).kind == "measurement" else "change"  # type: ignore[union-attr]
    new = data.draw(st.one_of(st.integers(0, 3000), st.floats(0, 3000, allow_nan=False), st.sampled_from(WORDS + ["x"])))
    start = data.draw(st.integers(0, len(text) - 1))
    end = data.draw(st.integers(start + 1, len(text)))
    verdict = v.verify(PROFILE, text, Proposal(items=[ProposedItem(kind=kind, variable=variable, new=new, quote=text[start:end])]))
    for accepted in verdict.accepted:
        assert text[accepted.start:accepted.end] == accepted.item.quote
        variable_def = PROFILE.variable(accepted.item.variable)
        assert variable_def is not None
        if variable_def.kind == "choice":
            assert isinstance(accepted.new, str) and accepted.new in variable_def.allowed
            assert re.search(rf"\b{accepted.new}\b", accepted.item.quote, re.IGNORECASE)
        else:
            assert any(abs(c - float(accepted.new)) < 1e-9 for c in v.numbers_in(accepted.item.quote, PROFILE, variable_def))
        assert accepted.entity


# ---- examples ---------------------------------------------------------------------------------------


def test_number_words_and_decimals_are_read_like_the_parser_reads_them() -> None:
    cases = [("Rpm at nine hundred", "lathe_rpm", 900), ("Weight is two thousand four hundred grams", "weight_g", 2400),
             ("Balance point is fourteen point five centimetres", "balance_cm", 14.5), ("Rpm is now seven hundred", "lathe_rpm", 700)]
    for text, variable, value in cases:
        kind: Literal["change", "measurement"] = "measurement" if PROFILE.variable(variable).kind == "measurement" else "change"  # type: ignore[union-attr]
        assert one(text, kind=kind, variable=variable, new=value, quote=text).accepted, text


def test_a_unit_prefix_scales_the_number() -> None:
    electronics = registry.get("electronics")
    item = ProposedItem(kind="change", variable="resistance_ohms", new=4700, quote="R1 to 4.7k ohms")
    assert v.verify(electronics, "Changed R1 to 4.7k ohms", Proposal(items=[item])).accepted
    wrong = ProposedItem(kind="change", variable="resistance_ohms", new=4.7, quote="R1 to 4.7k ohms")
    assert reason(v.verify(electronics, "Changed R1 to 4.7k ohms", Proposal(items=[wrong]))) == "value_not_in_quote"


def test_letters_inside_words_are_not_numbers() -> None:
    text = "often 120 grit"
    assert reason(one(text, kind="change", variable="grit", new=10, quote=text)) == "value_not_in_quote"


def test_a_quote_with_another_number_is_refused() -> None:
    text = "Sanded with 120 grit, smoothness is 5."
    assert reason(one(text, kind="change", variable="grit", new=5, quote=text)) == "quote_has_other_numbers"
    assert reason(one(text, kind="change", variable="grit", new=120, quote="Sanded with 120 grit, smoothness is 5")) == "quote_has_other_numbers"


def test_a_number_must_belong_to_the_variable_named() -> None:
    assert reason(one("Dried for 12 hours", kind="change", variable="clamp_count", new=12, quote="for 12 hours")) == "variable_not_in_quote"


def test_old_and_new_values_must_both_be_in_the_quote() -> None:
    text = "Moved from 80 to 120 grit."
    ok = one(text, kind="change", variable="grit", new=120, old=80, quote="Moved from 80 to 120 grit")
    assert [(a.old, a.new) for a in ok.accepted] == [(80.0, 120.0)]
    assert reason(one(text, kind="change", variable="grit", new=120, old=60, quote="Moved from 80 to 120 grit")) == "value_not_in_quote"
    word = one("Switched the finish from oil to wax.", kind="change", variable="finish_type", new="wax", old="oil", quote="finish from oil to wax")
    assert [(a.old, a.new) for a in word.accepted] == [("oil", "wax")]
    assert reason(one("Switched to wax.", kind="change", variable="finish_type", new="wax", old="oil", quote="Switched to wax")) == "word_not_in_quote"


def test_the_kind_must_fit_the_variable() -> None:
    assert reason(one("Weight is 640 grams", kind="change", variable="weight_g", new=640, quote="Weight is 640 grams")) == "kind_mismatch"
    assert reason(one("Sanded with 120 grit", kind="measurement", variable="grit", new=120, quote="Sanded with 120 grit")) == "kind_mismatch"


def test_a_choice_value_must_be_a_word_and_a_number_must_be_a_number() -> None:
    assert reason(one("Applied oil", kind="change", variable="finish_type", new=1, quote="Applied oil")) == "word_not_allowed"
    assert reason(one("Sanded with 120 grit", kind="change", variable="grit", new="120", quote="Sanded with 120 grit")) == "value_not_a_number"
    assert reason(one("Sanded with 120 grit", kind="change", variable="grit", new=float("inf"), quote="Sanded with 120 grit")) == "value_not_a_number"


def test_a_variable_with_no_entity_is_refused() -> None:
    from notebook.profiles import parse_profile

    # A profile whose variable has no change rule and no default entity gives the variable nowhere to be recorded.
    profile = parse_profile({"id": "noentity", "name": "x",
                             "variables": [{"id": "speed", "label": "Speed", "kind": "parameter", "unit": "rpm"}]})
    item = ProposedItem(kind="change", variable="speed", new=5, quote="speed 5 rpm")
    assert reason(v.verify(profile, "speed 5 rpm", Proposal(items=[item]))) == "no_entity"


def test_caps_and_duplicates() -> None:
    text = "Sanded with 120 grit"
    item = ProposedItem(kind="change", variable="grit", new=120, quote=text)
    verdict = v.verify(PROFILE, text, Proposal(items=[item, item]))
    assert len(verdict.accepted) == 1 and [r.reason for r in verdict.rejected] == ["duplicate"]
    capped = v.verify(PROFILE, text, Proposal(items=[item, ProposedItem(kind="change", variable="grit", new=120.0, quote=text)]), max_items=1)
    assert len(capped.accepted) == 1 and capped.rejected[0].reason == "too_many_items"
    assert MAX_ITEMS == 12


def test_the_schema_refuses_extra_fields_and_long_quotes() -> None:
    with pytest.raises(ValidationError):
        ProposedItem(kind="change", variable="grit", new=1, quote="x", surprise=1)  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        ProposedItem(kind="change", variable="grit", new=1, quote="x" * 201)
    with pytest.raises(ValidationError):
        ProposedItem(kind="change", variable="grit", new=True, quote="x")
    assert Proposal().items == []
