"""Secret redaction (design component 20; Req 23.8, 23.9, 23.11).

``redact`` replaces every configured secret value and every match of the
configured secret patterns with ``[REDACTED]``.
"""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Iterable

MARKER = "[REDACTED]"
MIN_SECRET_LENGTH = 8

SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{10,}"),
    re.compile(r"pk-lf-[A-Za-z0-9\-]{10,}"),
    re.compile(r"sk-lf-[A-Za-z0-9\-]{10,}"),
    re.compile(r"Bearer\s+\S+"),
    re.compile(r"capme\.bearer\.\S+"),
)

_lock = threading.Lock()
_secret_values: tuple[str, ...] = ()


class RedactionConfigError(ValueError):
    """A configured secret cannot be redacted safely. Never carries the value."""


def validate_secret_values(values: Iterable[str]) -> tuple[str, ...]:
    """Return de-duplicated values, longest first; reject unsafe ones."""
    unique = {v for v in values if v != ""}
    for v in unique:
        if len(v) < MIN_SECRET_LENGTH:
            raise RedactionConfigError(
                f"a configured secret is shorter than {MIN_SECRET_LENGTH} characters"
            )
        if v in MARKER:
            raise RedactionConfigError("a configured secret is contained in the redaction marker")
    return tuple(sorted(unique, key=lambda s: (-len(s), s)))


def configure_secrets(values: Iterable[str]) -> None:
    """Replace the set of secret values that ``redact`` removes."""
    global _secret_values
    checked = validate_secret_values(values)
    with _lock:
        _secret_values = checked


def secret_values_in_use() -> tuple[str, ...]:
    """The secret values ``redact`` currently removes."""
    with _lock:
        return _secret_values


def redact_with(text: str, values: Iterable[str]) -> str:
    """Redact ``text`` using an explicit set of secret values plus the patterns."""
    ordered = sorted({v for v in values if v}, key=lambda s: (-len(s), s))
    out = text
    # Repeat until stable so overlapping or adjacent secrets cannot survive.
    # Each pass strictly shrinks the secret content; values are >= 8 chars and
    # never inside the marker, so the marker cannot recreate a secret.
    while True:
        prev = out
        for v in ordered:
            out = out.replace(v, MARKER)
        for p in SECRET_PATTERNS:
            out = p.sub(MARKER, out)
        if out == prev:
            return out


def redact(text: str) -> str:
    """Redact ``text`` using the configured secret values and patterns."""
    with _lock:
        values = _secret_values
    return redact_with(text, values)


class RedactingFilter(logging.Filter):
    """Logging filter that redacts the final message of every record."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = redact(record.getMessage())
        record.msg = message
        record.args = None
        if record.exc_info:
            record.exc_text = redact(logging.Formatter().formatException(record.exc_info))
            record.exc_info = None
        elif record.exc_text:
            record.exc_text = redact(record.exc_text)
        return True


def install_log_filter() -> RedactingFilter:
    """Install the filter on the root logger and its handlers; idempotent.

    A filter on the root logger only sees records logged on the root logger itself, so the
    filter must sit on the handlers. When the root has no handler, Python writes records
    through ``logging.lastResort``, which no filter reaches (Req 23.9). Then a stderr handler
    that carries the filter is added to the root, so that a ``capme`` log line is redacted.
    """
    root = logging.getLogger()
    for existing in root.filters:
        if isinstance(existing, RedactingFilter):
            flt = existing
            break
    else:
        flt = RedactingFilter()
        root.addFilter(flt)
    if not root.handlers:
        root.addHandler(logging.StreamHandler())  # stderr, as the last-resort handler would
    for handler in root.handlers:
        if not any(isinstance(f, RedactingFilter) for f in handler.filters):
            handler.addFilter(flt)
    return flt
