"""The engine's reasoning, applied to a notebook CSP.

This is the same sequence the engine's own ``CspEnricher`` runs after a CSP is validated:

1. ``validate_csp``: checks the structure and splices each span's cited words in as its ``text``.
2. ``enrich_conflicts``: pairs spans that share an (entity_key, claim_predicate) and classifies each
   pair with Allen's interval relations. A different value over overlapping time is
   CONFLICT_DETECTED. A different value over sequential time is TEMPORAL_EVOLUTION, which becomes a
   PRECEDES edge in the topology.
3. ``belnap.dominant``: joins the claim and node values (Belnap's four-valued logic) into the
   dominant derivation.
4. ``earcon_rule.verified_cue``: picks the earcon from the dominant derivation and the conflict flag.

``CspEnricher`` also runs ``derive`` between steps 2 and 3, which asks a classifier whether each
cited span entails the claim. The notebook has no such classifier yet, so that step is skipped and
claim confidence stays unset. See docs/engine-usage.md.
"""

from __future__ import annotations

from collections.abc import Mapping

from capme.csp.earcon_rule import verified_cue
from capme.csp.models import CSP
from capme.epistemic.belnap import dominant
from capme.epistemic.conflicts import enrich_conflicts

from .csp_validator import validate_and_splice


def finalize(
    csp: CSP,
    narration_text: str,
    run_number: int,
    earlier_narrations: Mapping[int, str] | None = None,
) -> CSP:
    """Validate, then enrich with the engine's conflict, Belnap and earcon rules.

    Raises ValueError with the engine's reason if the CSP does not validate.
    """
    validated = validate_and_splice(csp, narration_text, run_number, earlier_narrations)
    return enrich(validated)


def enrich(csp: CSP) -> CSP:
    """Allen conflicts, then the Belnap dominant derivation, then the verified earcon."""
    enriched = enrich_conflicts(csp)
    summary = enriched.epistemic_summary.model_copy(update={"dominant_derivation": dominant(enriched)})
    enriched = enriched.model_copy(update={"epistemic_summary": summary})
    summary = enriched.epistemic_summary.model_copy(update={"earcon_cue": verified_cue(enriched)})
    return enriched.model_copy(update={"epistemic_summary": summary})
