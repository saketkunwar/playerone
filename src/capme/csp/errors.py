"""CSP validation failures (design component 1; Req 1.3, 1.18, 1.19, 1.20, 2.10)."""

from __future__ import annotations

from enum import IntEnum, auto

from pydantic import BaseModel, ConfigDict

from capme.csp.models import SystemErrorKind
from capme.security.redact import redact

MAX_REASON_LENGTH = 500

PARSE_HEADLINE = "I couldn't read that response. Please retry."
MALFORMED_HEADLINE = "That response was malformed. Please retry."

# Headline per SYSTEM_ERROR kind (Req 1.3, 1.18, 1.19).
HEADLINES: dict[SystemErrorKind, str] = {
    SystemErrorKind.PARSE_FAILURE: PARSE_HEADLINE,
    SystemErrorKind.SCHEMA_FAILURE: MALFORMED_HEADLINE,
    SystemErrorKind.VERSION_MISMATCH: MALFORMED_HEADLINE,
}


class Step(IntEnum):
    """Validation steps, numbered as in the design's validation-order table."""

    PARSE = 1
    VERSION = auto()
    STRUCTURE = auto()
    REFERENCES = auto()
    INTERVALS = auto()
    HEADLINE = auto()
    PROVENANCE = auto()


def clean_reason(reason: str) -> str:
    """Redact secrets, then cap the length so the reason fits ``SystemError.reason``."""
    return redact(reason)[:MAX_REASON_LENGTH]


class ValidationFailure(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: SystemErrorKind
    reason: str  # redacted, at most 500 characters
    step: int


class CspRejection(Exception):
    """Raised inside the validator; carries the failure that ``validate_csp`` returns."""

    def __init__(self, kind: SystemErrorKind, step: Step, reason: str) -> None:
        super().__init__(reason)
        self.failure = ValidationFailure(kind=kind, reason=clean_reason(reason), step=step)
