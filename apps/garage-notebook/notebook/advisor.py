"""The place a classifier can plug in later. Today nothing is plugged in.

An advisor looks at a run after the deterministic checks and the engine's reasoning are done, and may
raise flags: "this looks ambiguous", "the measurement seems unrelated to the change". It can only add.
A flag becomes a SPECULATIVE_EXTRAPOLATION claim, so it is shown as unverified. In the engine's
Belnap logic an unverified claim is "neither true nor false" (the bottom value), so it cannot change
the dominant derivation or the earcon: a verified run stays verified and a conflict stays a conflict.
It can never remove a claim, clear a conflict, or change what the engine decided.
``apply_advice`` enforces that and refuses advice that would break it.

A Jev advisor (tev1 on Ollama, at OLLAMA_HOST) would implement ``Advisor`` using the engine's
``capme.jev``. None exists yet.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from capme.csp.models import CSP, AuditClaim, EpistemicDerivation

from . import reasoning
from .profiles import Profile
from .state import RunState

MAX_FLAGS = 5
MAX_MESSAGE_CHARS = 300


class AdvisorError(ValueError):
    """The advice would break a rule (it cites a span that does not exist, or it clears a conflict)."""


@dataclass(frozen=True)
class Advice:
    """One flag from an advisor."""

    source: str  # who said it, for example "jev:tev1"
    message: str
    cited_span_ids: tuple[str, ...] = ()


class Advisor(Protocol):
    def advise(self, profile: Profile, text: str, csp: CSP, previous: RunState) -> list[Advice]: ...


class NullAdvisor:
    """The default: no advice."""

    def advise(self, profile: Profile, text: str, csp: CSP, previous: RunState) -> list[Advice]:
        return []


def apply_advice(csp: CSP, advice: list[Advice]) -> CSP:
    """Add the advice to ``csp`` as unverified claims and re-run the engine's enrichment.

    Raises AdvisorError if a flag cites a span the run does not have, or if (as a safety net) the
    result lost a claim or cleared a conflict the CSP had before.
    """
    if not advice:
        return csp
    known = {s.span_id for s in csp.provenance_ledger}
    added: list[AuditClaim] = []
    for flag in advice[:MAX_FLAGS]:
        unknown = [i for i in flag.cited_span_ids if i not in known]
        if unknown:
            raise AdvisorError(f"advice from {flag.source} cites unknown span(s): {', '.join(unknown)}")
        message = flag.message.strip()[:MAX_MESSAGE_CHARS]
        if not message:
            continue
        added.append(AuditClaim(
            statement=f"Advisor ({flag.source}): {message}",
            derivation=EpistemicDerivation.SPECULATIVE_EXTRAPOLATION,
            cited_span_ids=list(flag.cited_span_ids),
        ))
    if not added:
        return csp
    result = reasoning.enrich(csp.model_copy(update={"audit_claims": [*csp.audit_claims, *added]}))
    before = {(c.statement, c.derivation) for c in csp.audit_claims}
    after = {(c.statement, c.derivation) for c in result.audit_claims}
    if not before <= after:
        raise AdvisorError("advice removed or changed an existing claim")
    if csp.epistemic_summary.has_unresolved_conflict and not result.epistemic_summary.has_unresolved_conflict:
        raise AdvisorError("advice cleared a conflict")
    return result
