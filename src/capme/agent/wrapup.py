"""The agent's end-of-turn summary for the catch-up report.

Every prompt the Kiro_ACP_Backend sends asks the agent to end its final message with a fixed marker
line and two short paragraphs for the project owner. The report shows the latest such summary as
unverified agent text (Req 28.4: "an excerpt of the agent's final message labelled as unverified
agent text"). It is the agent's own claim; nothing here checks it.

The instruction is added only to the text sent to kiro-cli. The Turn_Record keeps the user's prompt
as it was typed or spoken.
"""

from __future__ import annotations

import re

SUMMARY_MARKER = "Summary for the catch-up:"
SUMMARY_CHARS = 1500

WRAP_UP_INSTRUCTION = (
    "\n\n---\n"
    "(Standing instruction from CAPME, the tool that runs this session; it is not part of the user's request.)\n"
    f"End your final message with a line that reads exactly `{SUMMARY_MARKER}` and then two short paragraphs "
    "in plain English for the project owner. First paragraph: what you built or changed in this turn, and which "
    "tests or checks you ran and whether they passed. Second paragraph: what is broken, unfinished or needs the "
    "owner. Report only what you did and saw; if you did not run something, say so."
)

_MARKER = re.compile(r"^[\s*_#>`]*" + re.escape(SUMMARY_MARKER.rstrip(":")) + r"[\s*_`]*:?[\s*_`]*", re.IGNORECASE | re.MULTILINE)


def with_wrap_up(prompt: str) -> str:
    """The prompt text sent to the agent: the user's prompt followed by the wrap-up instruction."""
    return prompt + WRAP_UP_INSTRUCTION


def extract_summary(message: str | None) -> str | None:
    """The text after the last summary marker of an agent message, or None when there is none.

    The marker may be wrapped in Markdown (``**Summary for the catch-up:**``, a heading). The result
    is clipped to ``SUMMARY_CHARS`` characters on a word boundary.
    """
    if not message:
        return None
    matches = list(_MARKER.finditer(message))
    if not matches:
        return None
    text = message[matches[-1].end():].strip()
    if not text:
        return None
    if len(text) > SUMMARY_CHARS:
        text = text[:SUMMARY_CHARS].rsplit(" ", 1)[0].rstrip() + " ..."
    return text
