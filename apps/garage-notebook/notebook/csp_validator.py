"""CSP validation wrapper around the engine's validator.

The engine's validator checks every span against the words it cites: it fetches the bytes from
the source, splices them in as the span's ``text``, and rejects a range that does not exist. A run
also carries spans copied from earlier runs, which cite those runs' narrations, so the reader
here holds every narration involved.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from capme.csp.errors import ValidationFailure
from capme.csp.models import CSP
from capme.csp.validator import csp_to_json, validate_csp

HEADLINE_CEILING = 100  # Words; the engine's own speech-time limit is stricter.
SOURCE_PREFIX = "voice:narration:"


@dataclass(frozen=True)
class _SourceRef:
    source_id: str


class NarrationSource:
    """Engine SourceReader over the narrations a CSP cites, keyed by "voice:narration:<run>"."""

    def __init__(self, narrations: Mapping[int, str]) -> None:
        self._data = {f"{SOURCE_PREFIX}{n}": text.encode("utf-8") for n, text in narrations.items()}

    def resolve(self, source_title: str) -> _SourceRef | None:
        return _SourceRef(source_id=source_title) if source_title in self._data else None

    def read_bytes(self, source_id: str, start: int, end: int) -> bytes:
        return self._data[source_id][start:end]

    def length(self, source_id: str) -> int:
        return len(self._data[source_id])


def own_run_number(csp: CSP) -> int | None:
    """The run a CSP describes: the number in the ids of its own spans ("run:7:change:0")."""
    for span in csp.provenance_ledger:
        parts = span.span_id.split(":")
        if parts[0] == "run" and len(parts) >= 2 and parts[1].isdigit():
            return int(parts[1])
    return None


def validate_and_splice(
    csp: CSP,
    narration_text: str,
    run_number: int | None = None,
    earlier: Mapping[int, str] | None = None,
) -> CSP:
    """Run the engine's validator and return the validated CSP.

    The result has each span's ``text`` filled with the cited words and any supplied confidence
    discarded, as the engine's pipeline does before it enriches a CSP. Raises ValueError with the
    engine's reason when the CSP is invalid.
    """
    number = run_number if run_number is not None else own_run_number(csp)
    narrations = dict(earlier or {})
    if number is not None:
        narrations[number] = narration_text
    result = validate_csp(
        csp_to_json(csp).decode("utf-8"),
        expected_message_id=csp.message_id,
        headline_ceiling=HEADLINE_CEILING,
        sources=NarrationSource(narrations),
    )
    if isinstance(result, ValidationFailure):
        raise ValueError(f"CSP validation failed at step {result.step}: {result.reason}")
    return result


def validate_csp_wrapper(
    csp: CSP,
    narration_text: str,
    run_number: int | None = None,
    earlier: Mapping[int, str] | None = None,
) -> bool:
    """Validate a CSP with the engine's validator against the narrations it cites.

    Returns True if valid. Raises ValueError with the engine's reason if not.
    """
    validate_and_splice(csp, narration_text, run_number, earlier)
    return True
