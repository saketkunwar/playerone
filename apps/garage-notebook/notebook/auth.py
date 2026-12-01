"""The admin token. Reads and writes that change how the notebook behaves need it.

The token comes from the environment variable NOTEBOOK_ADMIN_TOKEN and is never written to a file or
a log. If the variable is not set, admin features are off and say so. Comparison is constant-time.
"""

from __future__ import annotations

import hmac
import os

TOKEN_ENV = "NOTEBOOK_ADMIN_TOKEN"
MIN_TOKEN_CHARS = 16


class AdminDisabled(Exception):
    """No admin token is configured, so admin features are off."""


def configured_token() -> str | None:
    """The token, or None when unset or too short to be safe."""
    token = os.environ.get(TOKEN_ENV, "")
    return token if len(token) >= MIN_TOKEN_CHARS else None


def token_problem() -> str | None:
    """Why admin features are off, or None when they are on."""
    token = os.environ.get(TOKEN_ENV, "")
    if not token:
        return f"Set the environment variable {TOKEN_ENV} (at least {MIN_TOKEN_CHARS} characters) to turn on admin features."
    if len(token) < MIN_TOKEN_CHARS:
        return f"{TOKEN_ENV} is shorter than {MIN_TOKEN_CHARS} characters, so admin features stay off."
    return None


def check_token(supplied: str | None) -> bool:
    """True if ``supplied`` is the configured token. Raises AdminDisabled when none is configured."""
    token = configured_token()
    if token is None:
        raise AdminDisabled(token_problem())
    if not supplied:
        return False
    return hmac.compare_digest(supplied.encode("utf-8"), token.encode("utf-8"))


def bearer_token(header: str | None) -> str | None:
    """The token in an "Authorization: Bearer <token>" header."""
    if not header:
        return None
    scheme, _, value = header.partition(" ")
    return value.strip() if scheme.lower() == "bearer" and value.strip() else None
