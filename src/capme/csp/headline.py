"""Headline word ceiling (design component 1, "Headline ceiling"; Req 10.2, 10.3)."""

from __future__ import annotations

from math import floor

from capme.csp.models import AffectEstimate

MAX_HEADLINE_WORDS = 32
AROUSAL_KNEE = 0.55


def headline_ceiling(affect: AffectEstimate | None) -> int:
    """32 words up to arousal 0.55, then a linear fall to 12 at 1.0, rounded half up."""
    if affect is None:
        return MAX_HEADLINE_WORDS
    excess = max(affect.arousal_phys, AROUSAL_KNEE) - AROUSAL_KNEE
    return floor(MAX_HEADLINE_WORDS - 20 * excess / 0.45 + 0.5)
