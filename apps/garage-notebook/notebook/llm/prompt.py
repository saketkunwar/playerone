"""The prompt: what the model is asked, and how its answer is read.

The model is shown only the parts of the narration the rules did not understand, plus the profile's
vocabulary. It is never asked to decide conflicts, comparisons or what caused what. Changing the
text below changes ``PROMPT_VERSION``, which invalidates every cached answer.
"""

from __future__ import annotations

import json
import re

from ..profiles import Profile
from ..profiles.model import Variable
from .proposal import MAX_ITEMS, Proposal

PROMPT_VERSION = "v1"
# The text added for profiles that allow open fields has its own revision, so the recorded evaluation of
# "v1" (which has no open fields) stays true. Revision 2 added the speech-repair rule.
OPEN_FIELDS_REVISION = "open2"


def version_for(profile: Profile) -> str:
    """The prompt version a run with this profile was made with."""
    return f"{PROMPT_VERSION}+{OPEN_FIELDS_REVISION}" if profile.open_fields else PROMPT_VERSION


_INSTRUCTIONS = """You read short voice-note text from a workshop notebook and list the changes and measurements it states.

Answer with one JSON object and nothing else: {"items": [ ... ]}. Each item has:
  "kind":     "change" or "measurement"
  "variable": one id from the list of variables below
  "new":      the number stated, or for a choice variable one of its allowed words
  "old":      the earlier value, only when the quote states it (omit it otherwise)
  "quote":    words copied exactly from the text, as short as possible, that contain the value and a word naming the variable

Rules:
- Use only what the speaker says was done or measured in this run.
- Skip doubts ("maybe", "I think"), negations ("did not change"), plans ("tomorrow I will"), advice, and values that belong to other people.
- Skip anything that is not one of the listed variables.
- Do not convert units and do not calculate. Write numbers as spoken ("two hundred" is 200).
- A choice variable takes only one of its allowed words.
- One quote states one value. Do not put two numbers in one quote.
- If the text states nothing from the list, answer {"items": []}.
- At most %d items."""


def _describe(variable: Variable) -> str:
    kinds = {"parameter": "change, number", "choice": "change, one word", "measurement": "measurement, number"}
    parts = [f"- {variable.id} ({kinds[variable.kind]}): {variable.label}"]
    if variable.kind == "choice":
        parts.append(f"; allowed words: {', '.join(variable.allowed)}")
    elif variable.unit:
        parts.append(f"; unit {variable.unit}")
    names = [*variable.aliases, *variable.unit_words]
    if names:
        parts.append(f"; also said as: {', '.join(names)}")
    return "".join(parts)


_OPEN_FIELDS = """
Open fields (this project type allows them):
- You may also report a number the speaker measured or described that is not in the list, for example a length, a width or a count of parts.
- Report it only as kind "measurement", with a new "variable": lowercase words joined by underscores, taken from the quote (for example "head_width" for "the head is 3 inches wide"). Every word of the name must appear in the quote.
- Do not report settings or changes this way. Do not report a number that belongs to a listed variable.
- The text comes from a speech recogniser and may contain a misheard word (for example "take" for "thick", "hamel" for "hammer"). If a word in the quote is probably a mishearing, add "misheard" (the word exactly as written in the quote) and "meant" (the word you think was said). Name the variable with the word meant. Never use this for numbers."""


def system_prompt(profile: Profile) -> str:
    lines = [_INSTRUCTIONS % MAX_ITEMS, "", f"Project type: {profile.name}. {profile.description}".strip(), "", "Variables:"]
    lines += [_describe(v) for v in profile.variables]
    if profile.open_fields:
        lines.append(_OPEN_FIELDS)
    return "\n".join(lines)


def user_prompt(gap_texts: list[str]) -> str:
    """The unparsed text, one piece per line. Nothing else is sent."""
    return "Text:\n" + "\n".join(gap_texts)


def parse_reply(text: str) -> Proposal | None:
    """The proposal in a reply, or None when the reply is not the requested JSON."""
    body = text.strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", body, re.DOTALL)
    if fenced:
        body = fenced.group(1).strip()
    start, end = body.find("{"), body.rfind("}")
    if start < 0 or end < start:
        return None
    try:
        data = json.loads(body[start : end + 1])
        return Proposal.model_validate(data)
    except (ValueError, TypeError):
        return None
