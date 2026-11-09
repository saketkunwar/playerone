"""errors.py: ValidationFailure, CspRejection, clean_reason (Req 1.3, 1.18-1.20, 2.10)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from capme.csp.errors import (
    HEADLINES,
    MALFORMED_HEADLINE,
    MAX_REASON_LENGTH,
    PARSE_HEADLINE,
    CspRejection,
    Step,
    ValidationFailure,
    clean_reason,
)
from capme.csp.models import SystemErrorKind

FAKE_KEY = "sk-ant-" + "Zz9Yy8Xx7Ww6Vv5Uu4"


def test_max_reason_length_is_500() -> None:
    assert MAX_REASON_LENGTH == 500


def test_clean_reason_passes_plain_text_through() -> None:
    assert clean_reason("claim cites unknown span") == "claim cites unknown span"


def test_clean_reason_truncates_to_500() -> None:
    assert len(clean_reason("a" * 501)) == 500
    assert len(clean_reason("a" * 500)) == 500
    assert len(clean_reason("a" * 10_000)) == 500


def test_clean_reason_redacts_secret_patterns() -> None:
    cleaned = clean_reason(f"request failed: key={FAKE_KEY}!")
    assert FAKE_KEY not in cleaned
    assert "[REDACTED]" in cleaned


def test_clean_reason_redacts_bearer_tokens() -> None:
    cleaned = clean_reason("Authorization: Bearer abcdef123456 rejected")
    assert "abcdef123456" not in cleaned


def test_clean_reason_redacts_before_truncating() -> None:
    # A secret that straddles the 500-char cut must not leave a partial prefix behind.
    text = "x" * 490 + FAKE_KEY
    cleaned = clean_reason(text)
    assert len(cleaned) <= 500
    assert "sk-ant-Zz9" not in cleaned


def test_clean_reason_handles_empty_text() -> None:
    assert clean_reason("") == ""


def test_headline_per_kind() -> None:
    assert HEADLINES == {
        SystemErrorKind.PARSE_FAILURE: PARSE_HEADLINE,
        SystemErrorKind.SCHEMA_FAILURE: MALFORMED_HEADLINE,
        SystemErrorKind.VERSION_MISMATCH: MALFORMED_HEADLINE,
    }


def test_every_kind_has_a_headline() -> None:
    assert set(HEADLINES) == set(SystemErrorKind)


def test_step_numbers() -> None:
    assert int(Step.PARSE) == 1
    assert int(Step.VERSION) == 2
    assert int(Step.STRUCTURE) == 3
    assert int(Step.REFERENCES) == 4
    assert int(Step.INTERVALS) == 5
    assert int(Step.HEADLINE) == 6
    assert int(Step.PROVENANCE) == 7


def test_rejection_carries_a_failure() -> None:
    rejection = CspRejection(SystemErrorKind.SCHEMA_FAILURE, Step.HEADLINE, "headline has 3 words")
    assert isinstance(rejection, Exception)
    assert rejection.failure.kind is SystemErrorKind.SCHEMA_FAILURE
    assert rejection.failure.step == 6
    assert rejection.failure.reason == "headline has 3 words"
    assert str(rejection) == "headline has 3 words"


def test_rejection_cleans_its_reason() -> None:
    rejection = CspRejection(SystemErrorKind.PARSE_FAILURE, Step.PARSE, f"{FAKE_KEY} " + "z" * 600)
    assert FAKE_KEY not in rejection.failure.reason
    assert len(rejection.failure.reason) <= 500


def test_rejection_can_be_raised_and_caught() -> None:
    with pytest.raises(CspRejection) as info:
        raise CspRejection(SystemErrorKind.VERSION_MISMATCH, Step.VERSION, "unsupported csp_version")
    assert info.value.failure.kind is SystemErrorKind.VERSION_MISMATCH


def test_validation_failure_is_frozen() -> None:
    failure = ValidationFailure(kind=SystemErrorKind.PARSE_FAILURE, reason="r", step=1)
    with pytest.raises(ValidationError):
        failure.reason = "other"  # type: ignore[misc]


def test_validation_failure_forbids_extra_fields() -> None:
    with pytest.raises(ValidationError):
        ValidationFailure(kind=SystemErrorKind.PARSE_FAILURE, reason="r", step=1, more=1)  # type: ignore[call-arg]


def test_validation_failure_requires_all_fields() -> None:
    with pytest.raises(ValidationError):
        ValidationFailure(kind=SystemErrorKind.PARSE_FAILURE, reason="r")  # type: ignore[call-arg]


def test_validation_failure_rejects_unknown_kind() -> None:
    with pytest.raises(ValidationError):
        ValidationFailure.model_validate({"kind": "NOPE", "reason": "r", "step": 1})
