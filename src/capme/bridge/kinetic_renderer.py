"""KineticRenderer (design D-5, component 2 "KineticRenderer"; Req 6.4, 6.5).

In Kinetic cells every output is speech, produced on the backend. The pre-speech earcon, the
headline and the options prompt are sent by the release path (``CspPipeline._release`` and
``AudioAdapter.speak_csp``), so ``on_release`` only remembers the active CSP. This module adds
the spoken summaries for voice intents:

* EXPAND_WHY: ``verbal_causal_summary`` then ``verbal_matrix_summary``;
* READ_SOURCE: ``source_speech`` ("Source: <source_title>, <date>").
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Any

from capme.csp.glance import glance_select
from capme.csp.models import CSP, ComparativeMatrix, MatrixCell

__all__ = [
    "NO_SOURCE_TEXT",
    "KineticRenderer",
    "source_speech",
    "verbal_causal_summary",
    "verbal_matrix_summary",
]

NO_SOURCE_TEXT = "No source is cited."
CAUSAL_NODE_CAP = 3

RegistrationDate = Callable[[str], date | None]


def verbal_causal_summary(csp: CSP) -> str | None:
    """"<label 1> is <status>. It connects to <label 2>[ and <label 3>]." or None without nodes."""
    topology = csp.visual_topology
    if topology is None:
        return None
    kept = glance_select(topology, k=CAUSAL_NODE_CAP)
    if not kept:
        return None
    first = kept[0]
    text = f"{first.label or first.id} is {first.status.value.lower()}."
    rest = [n.label or n.id for n in kept[1:]]
    if rest:
        text += f" It connects to {' and '.join(rest)}."
    return text


def _format_value(value: str | int | float) -> str:
    return f"{value:g}" if isinstance(value, float) else str(value)


def _cell(matrix: ComparativeMatrix, entity_id: str, attribute_id: str) -> MatrixCell | None:
    for cell in matrix.cells:
        if cell.entity_id == entity_id and cell.attribute_id == attribute_id:
            return cell
    return None


def verbal_matrix_summary(csp: CSP) -> str | None:
    """"<entity label>: <rank-1 attribute label> is <value><unit>." for the anomalous row."""
    matrix = csp.comparative_matrix
    if matrix is None or not matrix.attributes:
        return None
    entity = next((e for e in matrix.entities if e.is_anomalous), None)
    if entity is None:
        return None
    attribute = min(matrix.attributes, key=lambda a: (a.priority_rank, a.attribute_id))
    cell = _cell(matrix, entity.entity_id, attribute.attribute_id)
    if cell is None or cell.value is None:
        return None
    return f"{entity.label}: {attribute.label} is {_format_value(cell.value)}{attribute.unit or ''}."


def source_speech(csp: CSP, registration_date: RegistrationDate | None = None) -> str:
    """"Source: <source_title>, <recorded_at date or registration date>" for the first span."""
    if not csp.provenance_ledger:
        return NO_SOURCE_TEXT
    span = csp.provenance_ledger[0]
    when: date | None = span.recorded_at.date() if span.recorded_at is not None else None
    if when is None and registration_date is not None:
        when = registration_date(span.source_title)
    if when is None:
        return f"Source: {span.source_title}."
    return f"Source: {span.source_title}, {when.isoformat()}."


class KineticRenderer:
    def __init__(self, registration_date: RegistrationDate | None = None) -> None:
        self._registration_date = registration_date
        self.active_csp: CSP | None = None

    async def on_release(self, csp: CSP) -> None:
        """Remember the CSP; its earcon and speech are sent by the release path."""
        self.active_csp = csp

    async def speech_for(self, csp: Any, action: str) -> str | None:
        """The text to speak for a voice intent about ``csp``, or None when there is none."""
        if not isinstance(csp, CSP):
            return None
        if action == "EXPAND_WHY":
            parts = [p for p in (verbal_causal_summary(csp), verbal_matrix_summary(csp)) if p]
            return " ".join(parts) if parts else None
        if action == "READ_SOURCE":
            return source_speech(csp, self._registration_date)
        return None
