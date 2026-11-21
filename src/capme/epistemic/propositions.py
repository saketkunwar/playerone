"""Atomic proposition splitting (design component 10, decision D-6; Req 11.3, 11.4, 11.6).

``split_propositions`` is a deterministic v1 heuristic: split at ``[.;!?]`` followed by
whitespace or the end of the text, then at the clause coordinators ``, and ``, ``, but ``,
``; `` and `` whereas ``; trim every part, drop parts with fewer than two words, and return
``[statement]`` when nothing remains. Pure function; no classifier is involved.
"""

from __future__ import annotations

import re
from typing import Final

__all__ = ["MIN_WORDS", "dropped_fragments", "split_propositions"]

MIN_WORDS: Final = 2

# One alternation, applied left to right. A run of sentence punctuation is consumed with the
# whitespace that follows it, or at the very end of the statement, so the final "." of
# "Alpha fact." does not remain in the last proposition.
_SPLIT: Final = re.compile(r"[.;!?]+(?:\s+|$)|, and |, but |; | whereas ")


def split_propositions(statement: str) -> list[str]:
    """Return the atomic propositions of ``statement`` in reading order."""

    parts = (part.strip() for part in _SPLIT.split(statement))
    kept = [part for part in parts if len(part.split()) >= MIN_WORDS]
    return kept or [statement]


def dropped_fragments(statement: str) -> list[str]:
    """The non-empty parts of ``statement`` that ``split_propositions`` would drop for being too short.

    A claim with such a fragment is verified on less than it says, so the narrative engine rejects it.
    """

    parts = (part.strip() for part in _SPLIT.split(statement))
    return [part for part in parts if part and len(part.split()) < MIN_WORDS]
