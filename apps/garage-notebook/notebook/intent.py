"""Which parts of a narration are questions.

Found by rules, not by the model: the model is never asked to decide what the speaker meant to do.
A clause is a question when the speaker's words end it with "?" or it starts like one ("why",
"how do", "which wood", "should I", "remind me"). Speech recognizers often leave the question mark
out, so the opening words carry most of the weight.

A question may also sit inside a longer clause ("I am making a hammer in Nepal what kind of wood
should I use", "the head is 6 inch long, do you think this is appropriate"). Such a clause is a
statement as well, so the narration is kept as a run and the question is answered too.

A request is a plea for a plan or help ("step by step guiding making the hammer", "guide me").
It is answered like a question and has its own kind. A question about whether something is right
("is this an appropriate size") has the kind ``critique``.

A narration that is only questions is not a run. One that mixes statements and questions is a run
and its questions are answered too.
"""

from __future__ import annotations

import re
from typing import NamedTuple

from . import notes, parse

_OPENER = re.compile(
    r"^\s*(?:"
    r"why|which|where|whose|who"
    r"|how\s+(?:do|does|did|can|could|should|would|much|many|long|come|about|is|are)"
    r"|what\s+(?:should|would|is|are|was|were|kind|type|sort|do|does|did|about|if|else)"
    r"|when\s+(?:should|would|do|does|did|can|is|are)"
    r"|(?:should|shall|can|could|would|do|does|did|is|are|will)\s+(?:i|we|you|it|the|this|that|there)"
    r"|remind\s+me|tell\s+me|show\s+me|any\s+(?:idea|advice|suggestion|tip)s?|recommend"
    r"|can\s+you|could\s+you|would\s+you"
    r")\b",
    re.IGNORECASE,
)


# Words that start a clause without carrying meaning, ignored when looking for an opener.
_LEAD_FILLER = re.compile(
    r"^(?:(?:so|ok|okay|um|uh|er|well|and|but|now|then|also|hey|hi|alright|right|yeah|please)\b[,\s]*)+",
    re.IGNORECASE,
)
_MODAL = r"(?:should|can|could|would|do|does|must|shall|will)"
# A question word, up to seven words, then a modal and "I" or "we": "what kind of wood should I use".
_WH_MODAL = re.compile(rf"\b(?:what|which|how|where|when|why)\b(?:\s+[\w']+){{0,7}}?\s+{_MODAL}\s+(?:i|we)\b", re.IGNORECASE)
_EMBEDDED = (
    _WH_MODAL,
    re.compile(r"\b(?:do|would|will|can|could)\s+you\s+(?:think|say|recommend|suggest|reckon|advise)\b", re.IGNORECASE),
    re.compile(r"\b(?:should|shall)\s+(?:i|we)\b", re.IGNORECASE),
    re.compile(
        r"\bis\s+(?:this|that|it)\s+(?:(?:a|an|the|too|very|quite|really|big|small)\s+){0,2}"
        r"(?:ok|okay|fine|good|right|enough|suitable|appropriate\w*|reasonable|correct|realistic|"
        r"sensible|normal|safe|big|small|long|short|thick|thin|heavy|light|wide|narrow|size|sized|"
        r"too\s+\w+)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b(?:any|some)\s+(?:idea|advice|suggestion|tip|recommendation)s?\b", re.IGNORECASE),
)
_CRITIQUE = re.compile(
    r"\b(?:appropriate\w*|suitable|reasonable|realistic|sensible|too\s+\w+|(?:good|right|proper|correct)\s+size|"
    r"do\s+you\s+think|would\s+you\s+say|"
    r"is\s+(?:this|that|it)\s+(?:good|right|correct|normal|safe|ok|okay|fine|enough))\b",
    re.IGNORECASE,
)
_REQUEST = (
    re.compile(r"\bstep\s+by\s+step\b", re.IGNORECASE),
    re.compile(r"\bguide\s+(?:me|us)\b|\bwalk\s+(?:me|us)\s+through\b|\b(?:help|teach)\s+(?:me|us)\b", re.IGNORECASE),
    re.compile(
        r"\b(?:give|show|write|draft|create|make|prepare)\s+(?:me\s+|us\s+)?(?:a\s+|the\s+|some\s+)?"
        r"(?:plan|steps|step\s+list|procedure|instructions|checklist)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\bhow\s+to\s+(?:make|build|start|do|carve|cut|finish|turn|shape|fix)\b", re.IGNORECASE),
)
# At least this many meaningful words before an embedded question make the clause a statement too.
_LEAD_WORDS = 2

KINDS = ("question", "request", "critique")


class Question(NamedTuple):
    text: str  # the question as spoken, without the question mark
    clause: int  # the index of its clause among the narration's clauses
    kind: str = "question"  # question, request (asks for a plan or help) or critique (is this right?)
    mixed: bool = False  # the clause also states something, so the narration is a run as well


def _kind(text: str) -> str:
    return "critique" if _CRITIQUE.search(text) else "question"


def _embedded(clause: str) -> Question | None:
    """A question inside a clause that does not start like one, with what comes before it."""
    for pattern in _EMBEDDED:
        found = pattern.search(clause)
        if found is None:
            continue
        # A "what kind of" or "which" that starts the question belongs to it: look back for one.
        start = found.start()
        lead = clause[:start]
        said = notes.note_text(lead)
        meaningful = [w for w in re.findall(r"[a-z0-9']+", said.lower()) if w not in notes._FILLER]
        tail = clause[start:]
        return Question(tail.strip(" ,.;:-"), 0, _kind(tail), len(meaningful) >= _LEAD_WORDS)
    return None


def find_questions(text: str) -> list[Question]:
    """The questions and requests of ``text``, in order. An empty list means it asks nothing."""
    found: list[Question] = []
    for index, (start, end) in enumerate(parse._clauses(text)):
        clause = notes.note_text(text[start:end])
        if not clause:
            continue
        stripped = _LEAD_FILLER.sub("", clause, count=1) or clause
        asked = text[end : end + 1] == "?"
        if asked or _OPENER.match(stripped):
            found.append(Question(clause, index, _kind(stripped)))
            continue
        embedded = _embedded(stripped)
        if embedded is not None:
            found.append(embedded._replace(clause=index))
            continue
        if any(p.search(stripped) for p in _REQUEST):
            found.append(Question(clause, index, "request"))
    return found


def only_questions(text: str) -> bool:
    """True when every clause that says anything is only a question or request, with nothing stated."""
    said = [
        index for index, (start, end) in enumerate(parse._clauses(text)) if notes.note_text(text[start:end])
    ]
    asked = {q.clause for q in find_questions(text) if not q.mixed}
    return bool(said) and all(index in asked for index in said)


def statement_part(clause: str) -> str:
    """What a clause states, without the question or request in it.

    "5 inch in diameter do you think this is appropriate" gives "5 inch in diameter". A clause that
    only asks gives "". The model that reads values is shown this, so it is not asked to read a question.
    """
    stripped = _LEAD_FILLER.sub("", clause, count=1) or clause
    if _OPENER.match(stripped) or any(p.search(stripped) for p in _REQUEST):
        return ""
    for pattern in _EMBEDDED:
        found = pattern.search(stripped)
        if found is not None:
            return stripped[: found.start()].strip(" ,.;:-")
    return clause
