"""What the app says aloud: a summary of the full reply, never a cut of it.

The spoken part is at most ``MAX_SPOKEN_WORDS`` words. When a reply is longer, the model's summary
is used after code checks that every number in it is in the full text. If there is no valid
summary, whole sentences that fit are used, then a fixed template. Words are never trimmed
mid-sentence. "Read it" speaks the full text in chunks that end at sentence boundaries.
"""

from __future__ import annotations

import re

MAX_SPOKEN_WORDS = 32
CHUNK_WORDS = 40
TEMPLATE = "That is long. The full text is on the screen. Say read it to hear all of it."

_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])")


def words(text: str) -> int:
    return len(text.split())


def sentences(text: str) -> list[str]:
    """The text split after . ! ? when a new sentence follows. Decimals ("15.2") are not split."""
    flat = " ".join(text.split())
    return [s for s in _SENTENCE_END.split(flat) if s]


def numbers(text: str) -> set[float]:
    return {float(n) for n in _NUMBER.findall(text)}


def numbers_preserved(summary: str, full: str) -> bool:
    """True when every number in the summary also appears in the full text."""
    return numbers(summary) <= numbers(full)


def whole_sentences(full: str, limit: int = MAX_SPOKEN_WORDS) -> str:
    """The leading whole sentences of ``full`` that fit in ``limit`` words, or "" when none fits."""
    taken: list[str] = []
    total = 0
    for sentence in sentences(full):
        count = words(sentence)
        if total + count > limit:
            break
        taken.append(sentence)
        total += count
    return " ".join(taken)


def compose(full: str, summary: str | None = None, limit: int = MAX_SPOKEN_WORDS) -> str:
    """The spoken form of ``full``.

    ``summary`` is the model's own short version. It is used only when it fits and keeps every
    number of the full text that it mentions. Otherwise code picks whole sentences, then a template.
    """
    flat = " ".join(full.split())
    if words(flat) <= limit:
        return flat
    if summary:
        candidate = " ".join(summary.split())
        if candidate and words(candidate) <= limit and numbers_preserved(candidate, flat) and _ends_cleanly(candidate):
            return candidate
    chosen = whole_sentences(flat, limit)
    return chosen or TEMPLATE


def _ends_cleanly(text: str) -> bool:
    return text.rstrip().endswith((".", "!", "?"))


def chunks(full: str, size: int = CHUNK_WORDS) -> list[str]:
    """The full text in pieces that end at sentence boundaries, for "read it".

    A sentence longer than ``size`` words is one piece on its own: it is not split.
    """
    pieces: list[str] = []
    current: list[str] = []
    count = 0
    for sentence in sentences(full):
        n = words(sentence)
        if current and count + n > size:
            pieces.append(" ".join(current))
            current, count = [], 0
        current.append(sentence)
        count += n
    if current:
        pieces.append(" ".join(current))
    return pieces
