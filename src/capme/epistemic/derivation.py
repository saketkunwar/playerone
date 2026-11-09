"""Claim derivation from span entailment (design component 10, D-6; Req 11.1 to 11.7, 21.20).

Jev answers one ``noul`` question per (proposition, cited span); this module holds every
threshold and all set logic. ``derive`` reads entailment through the small
``SpanEntailmentClient`` protocol. ``CallsiteEntailment`` is the production implementation:
it sends the batch through ``capme.jev.callsites.call`` (site ``span_entailment``) and checks
``is_safe_default`` before using a probability, so a safe default never counts as an answer.

Allen conflicts arrive as the ``allen_conflict`` flag. This module does not look for
conflicts itself.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Final, Protocol

from capme.csp.models import AuditClaim, EpistemicDerivation, ProvenanceSpan
from capme.epistemic.propositions import split_propositions
from capme.jev import callsites
from capme.jev.client import JevBoolResult, JevQuestion, is_safe_default

__all__ = [
    "ENTAILMENT_THRESHOLD",
    "CallsiteEntailment",
    "SpanEntailmentClient",
    "derive",
    "question_name",
]

#: A (proposition, span) pair entails at ``probability >= 0.50`` (design component 10).
ENTAILMENT_THRESHOLD: Final = 0.50

SPAN_ENTAILMENT_SITE: Final = "span_entailment"


class SpanEntailmentClient(Protocol):
    """Entailment source. ``state`` is ``{"propositions": [str], "spans": [{"span_id", "text"}]}``.

    Returns probabilities keyed ``e_<proposition index>_<span index>``; indices refer to the
    two lists in ``state``. A missing key means probability 0.0.
    """

    async def span_entails_claim(self, state: Mapping[str, object]) -> Mapping[str, float]: ...


def question_name(proposition: int, span: int) -> str:
    return f"e_{proposition}_{span}"


class CallsiteEntailment:
    """``SpanEntailmentClient`` backed by the configured Jev client via ``callsites.call``."""

    async def span_entails_claim(self, state: Mapping[str, object]) -> Mapping[str, float]:
        propositions = state["propositions"]
        spans = state["spans"]
        if not isinstance(propositions, list) or not isinstance(spans, list):
            raise TypeError("state needs propositions and spans lists")
        questions = {
            question_name(i, j): JevQuestion(
                type="noul",
                instructions=f"Does span {j} state or directly imply proposition {i}?",
            )
            for i in range(len(propositions))
            for j in range(len(spans))
        }
        results = await callsites.call(SPAN_ENTAILMENT_SITE, dict(state), questions)
        probabilities: dict[str, float] = {}
        for name, result in results.items():
            # Req 21.20: a safe default is not a classifier answer; it counts as 0.0.
            if is_safe_default(result) or not isinstance(result, JevBoolResult):
                probabilities[name] = 0.0
            else:
                probabilities[name] = result.probability_true
        return probabilities


def _probability(value: object) -> float:
    """A usable probability, else 0.0 (the safe default of Req 21.17)."""

    if isinstance(value, bool) or not isinstance(value, int | float):
        return 0.0
    number = float(value)
    return number if math.isfinite(number) and 0.0 <= number <= 1.0 else 0.0


async def derive(
    claim: AuditClaim,
    spans: Mapping[str, ProvenanceSpan],
    jev_client: SpanEntailmentClient,
    *,
    allen_conflict: bool = False,
) -> AuditClaim:
    """Return ``claim`` with its derivation, citations and confidence recomputed.

    A cited span that entails none of the claim's propositions is removed (Req 11.2, 11.7) and
    the derivation is judged on the remaining spans; SPECULATIVE_EXTRAPOLATION applies when
    none remain or when the remaining spans only partly cover the propositions. Cited ids with
    no span text (not in ``spans``, or ``text`` unset or empty) cannot be verified: they are
    removed too, and the claim stays SPECULATIVE_EXTRAPOLATION (the spec does not cover this
    case, so the earlier behaviour is kept). The classifier is called once,
    and only when at least one cited span has text. Any exception, or a non-mapping answer,
    is Jev unavailable (Req 11.5): every citation is removed and the derivation is
    SPECULATIVE_EXTRAPOLATION. ``allen_conflict`` has precedence over every outcome
    (Req 11.1); the incoming derivation is always replaced.
    """

    propositions = split_propositions(claim.statement)
    cited = list(claim.cited_span_ids)
    verifiable = [
        (span_id, span.text)
        for span_id in cited
        if (span := spans.get(span_id)) is not None and span.text
    ]
    skipped = len(verifiable) != len(cited)

    jev_ok = True
    answers: Mapping[str, object] = {}
    if verifiable:
        state: dict[str, object] = {
            "propositions": list(propositions),
            "spans": [{"span_id": span_id, "text": text} for span_id, text in verifiable],
        }
        try:
            raw = await jev_client.span_entails_claim(state)
            if not isinstance(raw, Mapping):
                raise TypeError("entailment answer is not a mapping")
            answers = raw
        except Exception:  # noqa: BLE001 - any classifier failure is the safe default
            jev_ok = False

    def prob(i: int, j: int) -> float:
        return _probability(answers.get(question_name(i, j))) if jev_ok else 0.0

    entailed = [
        {i for i in range(len(propositions)) if prob(i, j) >= ENTAILMENT_THRESHOLD}
        for j in range(len(verifiable))
    ]
    # Req 11.2 and 11.7: a span that entails nothing is removed, and criteria 3, 4 and 6 are
    # evaluated against the spans that remain. SPECULATIVE_EXTRAPOLATION follows from "no
    # span remains" (or from partial overlap, criterion 6), not from the removal itself.
    kept = [j for j, e in enumerate(entailed) if e]

    derivation = EpistemicDerivation.SPECULATIVE_EXTRAPOLATION
    # Req 11 is silent about a cited span with no text, which cannot be judged at all. That
    # case keeps its earlier behaviour: the claim cannot be fully verified, so it stays
    # SPECULATIVE_EXTRAPOLATION (the safe default of Req 21.17).
    if kept and not skipped:
        everything = set(range(len(propositions)))
        union = set().union(*(entailed[j] for j in kept))
        if any(entailed[j] == everything for j in kept):
            derivation = EpistemicDerivation.DIRECT_EXTRACTION
        elif union == everything:
            derivation = EpistemicDerivation.MULTI_HOP_INFERENCE
    if allen_conflict:
        derivation = EpistemicDerivation.CONFLICT_DETECTED

    confidence = 0.0
    if kept:
        confidence = math.fsum(
            max(prob(i, j) for j in kept) for i in range(len(propositions))
        ) / len(propositions)

    return AuditClaim(
        statement=claim.statement,
        derivation=derivation,
        cited_span_ids=[verifiable[j][0] for j in kept],
        confidence=min(1.0, confidence),
    )
