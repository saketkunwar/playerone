"""Bearer-token authentication (design component 20; Req 23.1, 23.2, 23.3).

``token_ok`` compares in constant time. ``BearerAuthMiddleware`` is a pure ASGI
middleware that runs before routing and rejects a missing or invalid token with
HTTP 401 before any handler sees the request.
"""

from __future__ import annotations

import hmac
import re

from pydantic import SecretStr
from starlette.types import ASGIApp, Message, Receive, Scope, Send

WS_SUBPROTOCOL_PREFIX = "capme.bearer."
_WS_DENIAL_EXTENSION = "websocket.http.response"


def token_ok(presented: str | None, expected: SecretStr) -> bool:
    """Constant-time token comparison (Req 23.3)."""
    if presented is None:
        return False
    return hmac.compare_digest(presented.encode(), expected.get_secret_value().encode())


def _header(scope: Scope, name: bytes) -> str | None:
    for key, value in scope.get("headers", ()):
        if key.lower() == name:
            return bytes(value).decode("latin-1")
    return None


def bearer_from_authorization(value: str | None) -> str | None:
    """Extract ``<token>`` from ``Bearer <token>``; None when absent or malformed."""
    if value is None:
        return None
    scheme, sep, rest = value.strip().partition(" ")
    token = rest.strip()
    if not sep or scheme.lower() != "bearer" or not token:
        return None
    return token


def bearer_from_subprotocols(value: str | None) -> str | None:
    """Extract ``<token>`` from a ``capme.bearer.<token>`` subprotocol entry."""
    if value is None:
        return None
    for item in value.split(","):
        entry = item.strip()
        if entry.startswith(WS_SUBPROTOCOL_PREFIX):
            token = entry[len(WS_SUBPROTOCOL_PREFIX):]
            if token:
                return token
    return None


def presented_token(scope: Scope) -> str | None:
    """The token a request presents. WebSocket may also use the subprotocol."""
    token = bearer_from_authorization(_header(scope, b"authorization"))
    if token is None and scope["type"] == "websocket":
        token = bearer_from_subprotocols(_header(scope, b"sec-websocket-protocol"))
    return token


class BearerAuthMiddleware:
    """Pure ASGI middleware. Only static Desktop_Client assets are exempt (Req 23.1)."""

    EXEMPT = (
        re.compile(r"^/$"),
        re.compile(r"^/index\.html$"),
        re.compile(r"^/assets/[\w.\-/]+$"),
        re.compile(r"^/favicon\.ico$"),
    )

    def __init__(self, app: ASGIApp, token: SecretStr) -> None:
        self.app = app
        self._token = token

    def _is_exempt(self, scope: Scope) -> bool:
        if scope["type"] != "http" or scope.get("method") not in ("GET", "HEAD"):
            return False
        path = str(scope.get("path", ""))
        # Reject traversal so an exempt prefix cannot reach other files.
        if ".." in path:
            return False
        return any(p.match(path) for p in self.EXEMPT)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        kind = scope["type"]
        if kind not in ("http", "websocket"):
            await self.app(scope, receive, send)  # lifespan
            return
        if self._is_exempt(scope) or token_ok(presented_token(scope), self._token):
            await self.app(scope, receive, send)
            return
        await self._deny(scope, send)

    @staticmethod
    async def _deny(scope: Scope, send: Send) -> None:
        body = b"unauthorized"
        headers = [
            (b"content-type", b"text/plain; charset=utf-8"),
            (b"content-length", str(len(body)).encode()),
            (b"www-authenticate", b"Bearer"),
        ]
        if scope["type"] == "http":
            start: Message = {"type": "http.response.start", "status": 401, "headers": headers}
            await send(start)
            await send({"type": "http.response.body", "body": body})
            return
        if _WS_DENIAL_EXTENSION in scope.get("extensions", {}):
            await send(
                {"type": "websocket.http.response.start", "status": 401, "headers": headers}
            )
            await send({"type": "websocket.http.response.body", "body": body})
            return
        # The server lacks the denial extension, so it can only answer 403 here.
        await send({"type": "websocket.close", "code": 1008})
