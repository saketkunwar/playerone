"""split_propositions: design component 10 (D-6), Req 11.3, 11.4, 11.6."""
from __future__ import annotations

import pytest

from capme.epistemic import propositions
from capme.epistemic.propositions import MIN_WORDS, split_propositions


def test_min_words_constant():
    assert MIN_WORDS == 2


def test_exports():
    assert set(propositions.__all__) == {"MIN_WORDS", "split_propositions"}


# --- sentence punctuation ------------------------------------------------------------

SENTENCE_CASES = [
    ("Alpha fact.", ["Alpha fact"]),
    ("Alpha fact", ["Alpha fact"]),
    ("Alpha fact!", ["Alpha fact"]),
    ("Alpha fact?", ["Alpha fact"]),
    ("Alpha fact;", ["Alpha fact"]),
    ("Alpha fact. Beta fact.", ["Alpha fact", "Beta fact"]),
    ("Alpha fact! Beta fact?", ["Alpha fact", "Beta fact"]),
    ("Alpha fact? Beta fact! Gamma fact.", ["Alpha fact", "Beta fact", "Gamma fact"]),
    ("Alpha fact. Beta fact", ["Alpha fact", "Beta fact"]),
    ("Alpha fact.   Beta fact.", ["Alpha fact", "Beta fact"]),
    ("Alpha fact.\nBeta fact.", ["Alpha fact", "Beta fact"]),
    ("Alpha fact.\tBeta fact.", ["Alpha fact", "Beta fact"]),
    ("Alpha fact.\n\nBeta fact.", ["Alpha fact", "Beta fact"]),
    ("Alpha fact?! Beta fact.", ["Alpha fact", "Beta fact"]),
    ("Alpha fact... Beta fact.", ["Alpha fact", "Beta fact"]),
    ("Alpha fact!!! Beta fact???", ["Alpha fact", "Beta fact"]),
    ("The sky is blue. The grass is green.", ["The sky is blue", "The grass is green"]),
    ("Revenue rose 4 percent. Costs fell 2 percent.", ["Revenue rose 4 percent", "Costs fell 2 percent"]),
]


@pytest.mark.parametrize(("statement", "expected"), SENTENCE_CASES)
def test_sentence_splitting(statement: str, expected: list[str]):
    assert split_propositions(statement) == expected


NO_SPLIT_INSIDE_TOKEN = [
    "Pi is about 3.14 in value",
    "The version is 2.0.1 today",
    "Visit example.com for details",
    "Price rose to 1,200.50 dollars",
    "Mr.Smith went home",
]


@pytest.mark.parametrize("statement", NO_SPLIT_INSIDE_TOKEN)
def test_punctuation_not_followed_by_space_does_not_split(statement: str):
    assert split_propositions(statement) == [statement]


# --- clause coordinators -------------------------------------------------------------

COORDINATOR_CASES = [
    ("Alpha fact, and beta fact", ["Alpha fact", "beta fact"]),
    ("Alpha fact, but beta fact", ["Alpha fact", "beta fact"]),
    ("Alpha fact; beta fact", ["Alpha fact", "beta fact"]),
    ("Alpha fact whereas beta fact", ["Alpha fact", "beta fact"]),
    ("Alpha fact, and beta fact, but gamma fact", ["Alpha fact", "beta fact", "gamma fact"]),
    ("Alpha fact; beta fact; gamma fact", ["Alpha fact", "beta fact", "gamma fact"]),
    (
        "Alpha fact, and beta fact whereas gamma fact; delta fact",
        ["Alpha fact", "beta fact", "gamma fact", "delta fact"],
    ),
    ("Alpha fact. Beta fact, and gamma fact.", ["Alpha fact", "Beta fact", "gamma fact"]),
    ("Sales grew, but profit fell.", ["Sales grew", "profit fell"]),
    ("Sales grew, and profit fell.", ["Sales grew", "profit fell"]),
    ("Sales grew whereas profit fell.", ["Sales grew", "profit fell"]),
]


@pytest.mark.parametrize(("statement", "expected"), COORDINATOR_CASES)
def test_clause_coordinators(statement: str, expected: list[str]):
    assert split_propositions(statement) == expected


NO_COORDINATOR_SPLIT = [
    "Alpha fact and beta fact",  # no comma
    "Alpha fact but beta fact",  # no comma
    "Alpha fact, or beta fact",  # not a listed coordinator
    "Alpha fact, so beta fact",
    "Alpha fact, however beta fact",
    "Whereas alpha fact holds true",  # coordinator needs a space before it
    "Alpha fact,and beta fact",  # missing space after the comma
    "Alpha fact ,and beta fact",
]


@pytest.mark.parametrize("statement", NO_COORDINATOR_SPLIT)
def test_non_coordinators_do_not_split(statement: str):
    assert split_propositions(statement) == [statement]


def test_comma_and_without_trailing_space_at_end_does_not_split():
    # ", and" at the very end has no trailing space, so it is not a coordinator.
    assert split_propositions("Alpha fact, and") == ["Alpha fact, and"]


# --- trimming, dropping short parts, fallback ----------------------------------------

def test_parts_are_trimmed():
    assert split_propositions("  Alpha fact  .  Beta fact  ") == ["Alpha fact", "Beta fact"]


def test_leading_and_trailing_whitespace_removed_from_single_part():
    assert split_propositions("   Alpha fact   ") == ["Alpha fact"]


def test_internal_whitespace_preserved_inside_a_part():
    assert split_propositions("Alpha   big   fact.") == ["Alpha   big   fact"]


DROP_SHORT_CASES = [
    ("Yes. The sky is blue.", ["The sky is blue"]),
    ("The sky is blue. Yes.", ["The sky is blue"]),
    ("The sky is blue. Yes. The grass is green.", ["The sky is blue", "The grass is green"]),
    ("Ok. Alpha fact. Fine.", ["Alpha fact"]),
    ("Alpha fact, and no", ["Alpha fact"]),
    ("Sales grew, and up", ["Sales grew"]),
    ("Alpha fact; no", ["Alpha fact"]),
    ("Alpha fact whereas no", ["Alpha fact"]),
    ("Alpha fact, but no", ["Alpha fact"]),
]


@pytest.mark.parametrize(("statement", "expected"), DROP_SHORT_CASES)
def test_one_word_parts_are_dropped(statement: str, expected: list[str]):
    assert split_propositions(statement) == expected


def test_exactly_two_words_is_kept():
    assert split_propositions("Alpha fact. Beta gamma.") == ["Alpha fact", "Beta gamma"]


def test_one_word_is_dropped_two_words_is_kept_boundary():
    assert split_propositions("Alpha. Beta gamma.") == ["Beta gamma"]
    assert split_propositions("Alpha beta. Gamma.") == ["Alpha beta"]


FALLBACK_CASES = [
    "Hello",
    "Hello.",
    "Yes!",
    "No?",
    "Hi. Ok.",
    "Hi; ok",
    "a",
    ".",
    "...",
    "!?",
    "",
    " ",
    "   ",
    "\n",
]


@pytest.mark.parametrize("statement", FALLBACK_CASES)
def test_returns_original_statement_when_no_part_survives(statement: str):
    assert split_propositions(statement) == [statement]


def test_fallback_returns_statement_untrimmed():
    assert split_propositions("  Hello.  ") == ["  Hello.  "]


def test_fallback_keeps_inner_punctuation():
    assert split_propositions("Yes. No.") == ["Yes. No."]


def test_result_is_a_list_of_str():
    result = split_propositions("Alpha fact. Beta fact.")
    assert isinstance(result, list)
    assert all(isinstance(p, str) for p in result)


def test_never_returns_empty_list():
    for statement in ("", "x", "a b", "..", "a. b."):
        assert split_propositions(statement)


def test_order_is_reading_order():
    parts = split_propositions("One two. Three four, and five six; seven eight whereas nine ten!")
    assert parts == ["One two", "Three four", "five six", "seven eight", "nine ten"]


def test_every_part_is_stripped_and_has_two_words_when_split():
    parts = split_propositions("  One two ;  three four .  five six  ")
    assert parts == ["One two", "three four", "five six"]
    assert all(p == p.strip() and len(p.split()) >= 2 for p in parts)


def test_function_is_deterministic():
    statement = "Alpha fact, and beta fact. Gamma fact."
    assert split_propositions(statement) == split_propositions(statement)


def test_unicode_text():
    assert split_propositions("Café ouvert. Thé chaud.") == ["Café ouvert", "Thé chaud"]


def test_long_statement_many_sentences():
    statement = " ".join(f"Fact number {i}." for i in range(50))
    parts = split_propositions(statement)
    assert len(parts) == 50
    assert parts[0] == "Fact number 0"
    assert parts[-1] == "Fact number 49"


def test_semicolon_followed_by_space_splits_once_not_twice():
    # "; " matches both the sentence rule and the coordinator rule; the result is one split.
    assert split_propositions("Alpha fact; beta fact") == ["Alpha fact", "beta fact"]


def test_comma_before_period_boundary():
    assert split_propositions("Alpha fact, beta fact.") == ["Alpha fact, beta fact"]


def test_question_mark_inside_word_run():
    assert split_propositions("Is it so? Yes it is.") == ["Is it so", "Yes it is"]
