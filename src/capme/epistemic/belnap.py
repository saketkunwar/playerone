"""Belnap_Verifier: four-valued knowledge-order algebra and CSP aggregation
(design component 10; Req 11.8 to 11.15).

Values: ``T`` true, ``F`` false (never produced by the Req 11.8 mapping, present so the
tables are total), ``N`` neither (bottom, speculative) and ``B`` both (top, conflict).
``dominant`` returns CONFLICT_DETECTED only for ``B`` (Req 11.11). It computes a value
from the claims and nodes it is given; it never reads a conflict from anywhere else.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from enum import StrEnum
from functools import reduce
from types import MappingProxyType
from typing import Final

from capme.csp.models import CSP, AuditClaim, EpistemicDerivation, TopologyNode

__all__ = ["JOIN", "MEET", "Belnap", "claim_value", "dominant", "node_value"]


class Belnap(StrEnum):
    T = "T"
    F = "F"
    N = "N"
    B = "B"


_ORDER: Final = (Belnap.N, Belnap.T, Belnap.F, Belnap.B)


def _table(rows: tuple[tuple[Belnap, Belnap, Belnap, Belnap], ...]) -> Mapping[tuple[Belnap, Belnap], Belnap]:
    return MappingProxyType(
        {(a, b): rows[i][j] for i, a in enumerate(_ORDER) for j, b in enumerate(_ORDER)}
    )


_N, _T, _F, _B = Belnap.N, Belnap.T, Belnap.F, Belnap.B

#: Knowledge-order join ⊕_k; rows and columns in the order N, T, F, B.
JOIN: Final[Mapping[tuple[Belnap, Belnap], Belnap]] = _table(
    (
        (_N, _T, _F, _B),
        (_T, _T, _B, _B),
        (_F, _B, _F, _B),
        (_B, _B, _B, _B),
    )
)

#: Knowledge-order meet ⊗_k; rows and columns in the order N, T, F, B.
MEET: Final[Mapping[tuple[Belnap, Belnap], Belnap]] = _table(
    (
        (_N, _N, _N, _N),
        (_N, _T, _N, _T),
        (_N, _N, _F, _F),
        (_N, _T, _F, _B),
    )
)

_DIRECT = EpistemicDerivation.DIRECT_EXTRACTION
_MULTI = EpistemicDerivation.MULTI_HOP_INFERENCE
_SPECULATIVE = EpistemicDerivation.SPECULATIVE_EXTRAPOLATION
_CONFLICT = EpistemicDerivation.CONFLICT_DETECTED


def _value(kind: EpistemicDerivation) -> Belnap:
    """Req 11.8 for a node type; for a claim the MULTI_HOP case is handled separately."""

    if kind is _CONFLICT:
        return Belnap.B
    if kind is _SPECULATIVE:
        return Belnap.N
    return Belnap.T


def node_value(node: TopologyNode) -> Belnap:
    """Req 11.8: DIRECT and MULTI_HOP → T, SPECULATIVE → N, CONFLICT → B."""

    return _value(node.epistemic_type)


def _nodes(csp: CSP) -> list[TopologyNode]:
    return list(csp.visual_topology.nodes) if csp.visual_topology is not None else []


def claim_value(claim: AuditClaim, csp: CSP) -> Belnap:
    """Req 11.8 and 11.9.

    A MULTI_HOP claim takes the meet of the values of its inference path: the claims that
    are not MULTI_HOP and the topology nodes sharing at least one span id with the claim's
    ``cited_span_ids``. An empty path gives N.
    """

    if claim.derivation is not _MULTI:
        return _value(claim.derivation)
    cited = set(claim.cited_span_ids)
    values = [
        _value(other.derivation)
        for other in csp.audit_claims
        if other.derivation is not _MULTI and cited.intersection(other.cited_span_ids)
    ]
    values.extend(node_value(node) for node in _nodes(csp) if cited.intersection(node.provenance_span_ids))
    if not values:
        return Belnap.N
    return reduce(lambda a, b: MEET[a, b], values)


def _join(values: Iterable[Belnap]) -> Belnap:
    return reduce(lambda a, b: JOIN[a, b], values, Belnap.N)


def dominant(csp: CSP) -> EpistemicDerivation:
    """Req 11.10 and 11.12: the join of all claim and node values, converted back."""

    contributors: list[tuple[Belnap, EpistemicDerivation]] = [
        (claim_value(claim, csp), claim.derivation) for claim in csp.audit_claims
    ]
    contributors.extend((node_value(node), node.epistemic_type) for node in _nodes(csp))
    if not contributors:
        return _SPECULATIVE
    joined = _join(value for value, _ in contributors)
    if joined is Belnap.B:
        return _CONFLICT
    if joined is Belnap.T:
        if all(kind is _DIRECT for value, kind in contributors if value is Belnap.T):
            return _DIRECT
        return _MULTI
    # N is the only other value reachable from {T, N, B} (F is never produced).
    return _SPECULATIVE
