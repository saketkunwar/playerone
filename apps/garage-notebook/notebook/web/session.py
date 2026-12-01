"""Admin sessions without a session store.

A cookie holds an expiry and an HMAC of it, keyed by the admin token. The token itself is never in
the cookie. Changing the token ends every session. A CSRF value is derived from the cookie the same
way, so it needs no storage either.
"""

from __future__ import annotations

import hashlib
import hmac
import time

COOKIE = "notebook_admin"
SESSION_SECONDS = 8 * 3600
MAX_FAILURES = 5
LOCK_SECONDS = 120
WINDOW_SECONDS = 300


def _sign(token: str, message: str) -> str:
    return hmac.new(token.encode("utf-8"), message.encode("utf-8"), hashlib.sha256).hexdigest()


def make_session(token: str, now: float | None = None) -> str:
    expiry = int((now if now is not None else time.time()) + SESSION_SECONDS)
    return f"{expiry}.{_sign(token, f'session:{expiry}')}"


def valid_session(token: str, cookie: str | None, now: float | None = None) -> bool:
    if not cookie or "." not in cookie:
        return False
    expiry_text, _, signature = cookie.partition(".")
    if not expiry_text.isdigit():
        return False
    if int(expiry_text) < (now if now is not None else time.time()):
        return False
    return hmac.compare_digest(signature, _sign(token, f"session:{expiry_text}"))


def csrf_for(token: str, cookie: str) -> str:
    return _sign(token, f"csrf:{cookie}")


def valid_csrf(token: str, cookie: str | None, supplied: str | None) -> bool:
    if not cookie or not supplied:
        return False
    return hmac.compare_digest(supplied, csrf_for(token, cookie))


class LoginLimiter:
    """After too many wrong tokens from one address, refuse that address for a while."""

    def __init__(self) -> None:
        self._failures: dict[str, list[float]] = {}

    def locked(self, key: str, now: float | None = None) -> bool:
        current = now if now is not None else time.time()
        recent = [t for t in self._failures.get(key, []) if current - t < WINDOW_SECONDS]
        self._failures[key] = recent
        return len(recent) >= MAX_FAILURES and current - recent[-1] < LOCK_SECONDS

    def failed(self, key: str, now: float | None = None) -> None:
        self._failures.setdefault(key, []).append(now if now is not None else time.time())
        if len(self._failures) > 1000:  # keep memory bounded
            self._failures.pop(next(iter(self._failures)))

    def succeeded(self, key: str) -> None:
        self._failures.pop(key, None)
