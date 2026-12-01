"""Speech repair: the phone's recogniser writes "food" for "wood" and "take" for "thick".

Two sources of repair, and code decides in both:

- **The owner corrects it**: "I meant wood, not food". Code finds the earlier sentence that holds the
  wrong word and replays it with the right one. The owner's word is taken as it is said.
- **The model proposes it**: it says a word looks misheard and what was probably meant. Code accepts
  the proposal only when the two words sound alike (a short edit distance or a known homophone), and
  the answer says "I took X as Y", so the owner can say no.

A repair never changes a number, and the owner's original words are never overwritten.
"""

from __future__ import annotations

import re
from typing import NamedTuple

_WORD = r"[A-Za-z][A-Za-z']*"
# Words that sound the same and that a recogniser confuses. Kept small and about the workshop.
HOMOPHONES: dict[str, str] = {"would": "wood", "wud": "wood"}

_NUMBER_WORDS = {
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven",
    "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty",
    "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety", "hundred", "thousand", "half",
}

_MEANT = re.compile(
    rf"\b(?:i\s+)?(?:meant|mean|said)\s+(?:the\s+word\s+|to\s+say\s+)?(?P<meant>{_WORD}(?:\s+{_WORD})?)"
    rf"\s*,?\s+(?:and\s+)?(?:not|instead\s+of|rather\s+than)\s+(?P<wrong>{_WORD})\b",
    re.IGNORECASE,
)
_NOT_FIRST = re.compile(
    rf"\bnot\s+(?P<wrong>{_WORD})\s*,?\s+(?:but\s+|i\s+meant\s+|i\s+mean\s+)(?P<meant>{_WORD})\b", re.IGNORECASE
)


class Correction(NamedTuple):
    meant: str  # what the owner says they meant
    wrong: str  # the word that was heard wrongly


def is_number(word: str) -> bool:
    return bool(re.search(r"\d", word)) or word.lower() in _NUMBER_WORDS


def parse_correction(text: str) -> Correction | None:
    """"I meant wood, not food" gives (wood, food). A correction that involves a number is not one."""
    for pattern in (_MEANT, _NOT_FIRST):
        found = pattern.search(text)
        if found is None:
            continue
        meant = " ".join(found.group("meant").split()).lower()
        wrong = found.group("wrong").lower()
        meant = HOMOPHONES.get(meant, meant)
        if is_number(wrong) or any(is_number(w) for w in meant.split()) or meant == wrong:
            return None
        return Correction(meant, wrong)
    return None


def replace_word(text: str, wrong: str, meant: str) -> str | None:
    """``text`` with the whole word ``wrong`` replaced everywhere by ``meant``, or None if it is not there."""
    pattern = re.compile(rf"(?<![A-Za-z']){re.escape(wrong)}(?![A-Za-z'])", re.IGNORECASE)
    if not pattern.search(text):
        return None

    def swap(match: re.Match[str]) -> str:
        found = match.group(0)
        return meant.capitalize() if found[:1].isupper() else meant

    return pattern.sub(swap, text)


def distance(a: str, b: str) -> int:
    """Edit distance between two words."""
    a, b = a.lower(), b.lower()
    row = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        previous, row[0] = row[0], i
        for j, cb in enumerate(b, start=1):
            previous, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, previous + (ca != cb))
    return row[-1]


def sounds_alike(said: str, meant: str) -> bool:
    """True when ``said`` could be a recogniser's mistake for ``meant``.

    The words must differ, hold no number, be within a small edit distance, and share the first letter,
    the last letter or the last two letters ("food/wood", "take/thick", "hamel/hammer").
    """
    a, b = said.lower(), meant.lower()
    if a == b or is_number(a) or is_number(b) or " " in a or " " in b:
        return False
    if HOMOPHONES.get(a) == b:
        return True
    if len(a) < 3 or len(b) < 3:
        return False
    close = distance(a, b) <= (4 if min(len(a), len(b)) >= 4 else 2)
    return close and (a[0] == b[0] or a[-1] == b[-1] or a[-2:] == b[-2:])


def plausible_repair(text: str, said: str, meant: str) -> bool:
    """True when ``said`` is a whole word of ``text`` and may be a mishearing of ``meant``."""
    present = re.search(rf"(?<![A-Za-z']){re.escape(said)}(?![A-Za-z'])", text, re.IGNORECASE)
    return present is not None and sounds_alike(said, meant)


def apply_to_words(text: str, said: str, meant: str) -> str:
    """``text`` with the word replaced, used only to check names; the stored words stay the owner's."""
    return replace_word(text, said, meant) or text
