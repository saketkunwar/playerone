"""Schema-bearing system prompt (design component 2, "System prompt"; Req 2.3, 2.4, 18.7).

The prompt is built from the CSP JSON Schema, so the model sees the same contract the
validator enforces. Field order matters: the stream scanner emits the draft earcon from the
first ``epistemic_summary`` key (Req 2.6), so ``earcon_cue`` must come first.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from capme.csp.models import CSP
from capme.csp.validator import MIN_HEADLINE_WORDS, SUPPORTED_CSP_VERSION

GLOSSARY_WORD_LIMIT = 25


@dataclass(frozen=True)
class SourceSegment:
    """One row of the source segment table the model may cite."""

    title: str
    length: int


def csp_json_schema() -> str:
    return json.dumps(CSP.model_json_schema(), separators=(",", ":"), sort_keys=False)


def build_system_prompt(
    *,
    message_id: UUID,
    headline_ceiling: int,
    sources: Sequence[SourceSegment] = (),
    concepts_to_define: Sequence[str] = (),
    retry_reason: str | None = None,
) -> str:
    """The system prompt for one attempt of one user turn."""
    parts = [
        "You answer by emitting exactly one JSON object and nothing else. No prose, no "
        "markdown fence. The object must conform to this JSON Schema "
        f"(csp_version {SUPPORTED_CSP_VERSION!r}):",
        csp_json_schema(),
        "Emit the top-level fields in this order: `epistemic_summary`, `spoken_projection`, "
        "then the remaining fields. Inside `epistemic_summary`, `earcon_cue` must be the "
        "first key.",
        f"Set `csp_version` to {SUPPORTED_CSP_VERSION!r} and `message_id` to {message_id}.",
        f"The `bluf_headline` must have at least {MIN_HEADLINE_WORDS} and at most {headline_ceiling} words.",
    ]
    if sources:
        table = "\n".join(f"- {s.title} ({s.length} bytes)" for s in sources)
        parts.append("Cite spans only from these sources, by title and byte range:\n" + table)
    for concept in concepts_to_define:
        parts.append(f"Define {concept} in at most {GLOSSARY_WORD_LIMIT} words in `glossary`.")
    if retry_reason:
        parts.append(f"Your previous output was rejected: {retry_reason}. Correct it.")
    return "\n\n".join(parts)
