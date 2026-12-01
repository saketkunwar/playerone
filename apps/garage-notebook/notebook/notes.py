"""Free notes: everything said that is not a change or a measurement.

A narration such as "I want to make an Indian club, the blank has a crack near the handle" names no
number, but it is part of the project record. Each clause the profile's rules did not use becomes a
note, sorted by cue phrases into a category. Sorting is deterministic: the same words always get
the same category, and a note with no cue is an observation. The note keeps the speaker's words.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import NamedTuple

from .profiles import Profile

CATEGORIES = ("goal", "question", "problem", "todo", "idea", "observation")

# Checked in this order; the first category with a matching cue wins.
DEFAULT_CUES: dict[str, tuple[str, ...]] = {
    "goal": (
        "want to make", "want to build", "want to turn", "want to create", "wanna make", "wanna build",
        "going to make", "going to build", "gonna make", "gonna build", "trying to make",
        "trying to build", "planning to make", "plan to make", "plan is to", "would like to make",
        "like to make", "my goal", "the goal", "goal is", "aim is", "project is", "i'm making",
        "i am making", "i'm building", "i am building", "working on a", "start a new", "starting a new",
        "new project",
    ),
    "problem": (
        "problem", "issue", "crack", "cracked", "cracking", "split", "splitting", "tear out", "tearout",
        "torn", "broke", "broken", "snapped", "failed", "doesn't work", "didn't work", "not working",
        "won't", "wouldn't", "can't", "couldn't", "too loose", "too tight", "too thin", "too thick",
        "mistake", "wrong", "burned", "burnt", "scorched", "wobble", "wobbles", "wobbling", "chatter",
        "catch", "dig in", "warped", "uneven", "rough", "blotchy", "bubbles", "drips", "hurt", "danger",
    ),
    "question": (
        "why", "how do", "how can", "how should", "should i", "do i need", "is it", "wonder",
        "not sure", "no idea", "which one", "what is", "what's the",
    ),
    "todo": (
        "next time", "next i", "next step", "need to", "needs to", "have to", "has to", "should",
        "must", "remember to", "don't forget", "todo", "to do", "tomorrow", "later i", "later today",
        "then i will", "i will", "i'll",
    ),
    "idea": (
        "maybe", "idea", "might try", "could try", "what if", "try using", "perhaps", "instead",
        "alternatively",
    ),
}

LABELS = {
    "goal": "Goal",
    "problem": "Problem",
    "question": "Question",
    "todo": "To do",
    "idea": "Idea",
    "observation": "Noted",
}

# Words that carry nothing on their own ("okay so", "um").
_FILLER = {
    "ok", "okay", "so", "um", "uh", "er", "hmm", "right", "alright", "yeah", "yes", "well", "now",
    "and", "then", "also", "anyway", "like", "the", "a", "an", "oh", "hello", "hi", "hey",
}
# "Run 3:", "Run three," at the start. Only a number counts, so "Run the lathe" keeps its words.
_NUMBER_WORD = (
    r"zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|"
    r"sixteen|seventeen|eighteen|nineteen|twenty"
)
_RUN_PREFIX = re.compile(rf"^\s*(?:run|entry)\s+(?:\d+|{_NUMBER_WORD})\b\s*[:,.\-]?\s*", re.IGNORECASE)
MAX_NOTE_CHARS = 400
# Speech recognizers often leave out the question mark, so a clause that starts like a question is one.
_QUESTION_START = re.compile(
    r"^\s*(?:why|how (?:do|does|did|can|could|should|much|many|long|come)|which|should i|shall i|"
    r"can i|could i|do i|does (?:it|the|this)|did (?:it|the|this)|is it|is there|are there|will it)\b",
    re.IGNORECASE,
)


class Note(NamedTuple):
    category: str
    text: str
    clause: int


def note_text(clause_text: str) -> str:
    """The clause without a leading "Run 3:" and with spaces tidied, or "" if only filler is left."""
    text = _RUN_PREFIX.sub("", clause_text, count=1) if _RUN_PREFIX.match(clause_text) else clause_text
    text = " ".join(text.split()).strip(" ,.;:-")
    words = re.findall(r"[a-z0-9']+", text.lower())
    if not words or all(w in _FILLER for w in words):
        return ""
    return text[:MAX_NOTE_CHARS]


@lru_cache(maxsize=64)
def _compiled(extra: tuple[tuple[str, tuple[str, ...]], ...]) -> list[tuple[str, re.Pattern[str]]]:
    added = dict(extra)
    compiled = []
    for category in CATEGORIES[:-1]:
        phrases = [*DEFAULT_CUES[category], *added.get(category, ())]
        alternatives = "|".join(
            r"\s+".join(re.escape(word) for word in phrase.lower().split()) for phrase in phrases
        )
        compiled.append((category, re.compile(rf"(?<![\w'])(?:{alternatives})(?![\w'])", re.IGNORECASE)))
    return compiled


def categorize(text: str, profile: Profile | None = None, asked: bool = False) -> str:
    """The note's category: the first category whose cue phrase appears in the text.

    ``asked`` says the speaker's words ended with a question mark.
    """
    extra = tuple(sorted((k, tuple(v)) for k, v in (profile.note_cues if profile else {}).items()))
    normalized = text.replace("’", "'")
    if asked or normalized.rstrip().endswith("?") or _QUESTION_START.match(normalized):
        return "question"
    for category, pattern in _compiled(extra):
        if pattern.search(normalized):
            return category
    return "observation"


def extract_notes(
    text: str, clauses: list[tuple[int, int]], used: set[int], profile: Profile | None = None
) -> list[Note]:
    """A note for every clause of ``text`` that no change or measurement came from.

    With no clause list (the cleaned text split differently from the spoken words), the whole
    narration is one note, but only when nothing else was found in it.
    """
    if not clauses:
        if used:
            return []
        body = note_text(text)
        return [Note(categorize(body, profile), body, 0)] if body else []
    notes: list[Note] = []
    for index, (start, end) in enumerate(clauses):
        if index in used:
            continue
        body = note_text(text[start:end])
        if body:
            # The clause splitter drops the punctuation that ends a clause, so look just past it.
            asked = text[end:end + 1] == "?"
            notes.append(Note(categorize(body, profile, asked), body, index))
    return notes
