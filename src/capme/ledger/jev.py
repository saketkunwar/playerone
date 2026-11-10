"""Jev call sites for the Continuity_Ledger (Req 14.8, 14.9; design component 13).

* ``score_pin_memo``: the ``contains_pin_memo`` Score for a Transcript, asked alone at call
  site ``pin_memo``. A voice turn that already asked ``contains_pin_memo`` in its
  ``voice_intent`` batch passes that Score to ``ContinuityLedger.create_from_voice`` instead.
* ``score_supersession``: a ``SupersessionScorer`` for ``ContinuityLedger.supersede_by_turn``.
  One Score per entry at call site ``pin_superseded_by_turn``; the ledger batches 16 per call.

A safe default is not a classifier answer, so it counts as 0.0 and never stores a memo or
supersedes an entry (Req 21.17).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final
from uuid import UUID

from capme.jev import callsites
from capme.jev.client import JevQuestion, JevScoreResult, is_safe_default
from capme.ledger.ledger import LedgerEntry

__all__ = ["PIN_MEMO_SITE", "SUPERSEDED_SITE", "score_pin_memo", "score_supersession", "supersession_question"]

PIN_MEMO_SITE: Final = "pin_memo"
SUPERSEDED_SITE: Final = "pin_superseded_by_turn"

_MEMO_LEVELS: Final = ["no memo", "a few words of context", "a clear note", "a detailed note"]
_SUPERSEDED_LEVELS: Final = [
    "unrelated",
    "related but still open",
    "partly answered",
    "fully answered or replaced",
]


def supersession_question(entry_id: UUID) -> str:
    return f"pin_superseded_by_turn_{entry_id}"


async def score_pin_memo(transcript: str) -> float:
    """``contains_pin_memo`` for ``transcript``; 0.0 when Jev gives no answer."""
    questions = {
        "contains_pin_memo": JevQuestion(
            type="score",
            instructions="How much note content beyond the command?",
            criteria=list(_MEMO_LEVELS),
        )
    }
    results = await callsites.call(PIN_MEMO_SITE, {"transcript": transcript}, questions)
    result = results["contains_pin_memo"]
    if is_safe_default(result) or not isinstance(result, JevScoreResult):
        return 0.0
    return result.value


async def score_supersession(turn_text: str, entries: Sequence[LedgerEntry]) -> dict[UUID, float]:
    """``pin_superseded_by_turn`` per entry; entries without a classifier answer score 0.0."""
    if not entries:
        return {}
    state = {
        "turn_text": turn_text,
        "entries": [
            {
                "entry_id": str(e.entry_id),
                "bluf_headline": e.bluf_headline,
                "voice_note_transcript": e.voice_note_transcript,
            }
            for e in entries
        ],
    }
    questions = {
        supersession_question(e.entry_id): JevQuestion(
            type="score",
            instructions=(
                "How far does the user's new turn answer or replace the pinned item "
                f"{str(e.entry_id)!r}?"
            ),
            criteria=list(_SUPERSEDED_LEVELS),
        )
        for e in entries
    }
    results = await callsites.call(SUPERSEDED_SITE, state, questions)
    scores: dict[UUID, float] = {}
    for e in entries:
        result = results[supersession_question(e.entry_id)]
        if is_safe_default(result) or not isinstance(result, JevScoreResult):
            scores[e.entry_id] = 0.0
        else:
            scores[e.entry_id] = result.value
    return scores
