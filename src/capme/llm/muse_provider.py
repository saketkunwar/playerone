"""MuseProvider: LLM_Provider for Meta's Model API (capme-agent-frontend A19; Req 5.2 to 5.11).

The API is Anthropic-compatible, so the ``anthropic`` SDK is pointed at ``CAPME_MUSE_BASE_URL``.
The key comes from ``MODEL_API_KEY`` or ``providers.meta.api_key`` in the Muse auth file; the
``access_token`` field is never read.
"""

from __future__ import annotations

import json
import math
import os
import stat
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from collections.abc import AsyncIterator, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import anthropic
from pydantic import SecretStr

from capme.config import DEFAULT_MUSE_AUTH_FILE, DEFAULT_MUSE_BASE_URL, ConfigError
from capme.llm.provider import ChatMessage, LLMProviderError, LLMRequest
from capme.security.redact import configure_secrets, redact, secret_values_in_use

DEFAULT_BASE_URL = DEFAULT_MUSE_BASE_URL  # one default, fixed in config.py (Req 5.7)
DEFAULT_AUTH_FILE = DEFAULT_MUSE_AUTH_FILE
LLM_AUTH_FAILED = "LLM_AUTH_FAILED"


def muse_auth_path(env: Mapping[str, str] | None = None, auth_file: str | None = None) -> Path:
    """The auth file ``load_muse_key`` reads: ``CAPME_MUSE_AUTH_FILE``, else ``auth_file``, else the default."""
    env = os.environ if env is None else env
    return Path(env.get("CAPME_MUSE_AUTH_FILE") or auth_file or DEFAULT_AUTH_FILE).expanduser()


def load_muse_key(env: Mapping[str, str] | None = None, auth_file: str | None = None) -> SecretStr:
    """Req 5.4 to 5.6. Errors name the condition and path, never a secret value.

    ``auth_file`` is the ``[muse].auth_file`` configuration value; ``CAPME_MUSE_AUTH_FILE`` wins.
    """
    env = os.environ if env is None else env
    key = env.get("MODEL_API_KEY")
    if key:
        return SecretStr(key)
    path = muse_auth_path(env, auth_file)
    try:
        mode = path.stat().st_mode
    except OSError:
        raise ConfigError(f"no Muse API key: MODEL_API_KEY is unset and {path} cannot be read") from None
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise ConfigError(f"Muse auth file {path} is accessible by group or others; chmod 600")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        key = data["providers"]["meta"]["api_key"]
    except (OSError, ValueError, KeyError, TypeError):
        raise ConfigError(f"Muse auth file {path} cannot be parsed or has no providers.meta.api_key") from None
    if not isinstance(key, str) or not key:
        raise ConfigError(f"Muse auth file {path} has no providers.meta.api_key")
    return SecretStr(key)


def muse_base_url(env: Mapping[str, str] | None = None, configured: str | None = None) -> str:
    """``CAPME_MUSE_BASE_URL``, else the ``[muse].base_url`` value, else the one default.

    The result is ready for the SDK (see ``sdk_base_url``). A URL passed directly to
    ``MuseProvider`` is used as given.
    """
    env = os.environ if env is None else env
    return sdk_base_url(env.get("CAPME_MUSE_BASE_URL") or configured or DEFAULT_BASE_URL)


def sdk_base_url(url: str) -> str:
    """The base URL for the Anthropic SDK, which appends ``/v1/messages`` itself.

    A trailing slash and a trailing ``/v1`` are removed so the SDK never posts to ``/v1/v1/messages``.
    """
    base = url.rstrip("/")
    if base.endswith("/v1"):
        base = base[: -len("/v1")].rstrip("/")
    return base


class Completion(str):
    """The completion text, carrying the token counts as USAGE (Req 5.11)."""

    input_tokens: int
    output_tokens: int

    def __new__(cls, text: str, input_tokens: int, output_tokens: int) -> Completion:
        obj = super().__new__(cls, text)
        obj.input_tokens = input_tokens
        obj.output_tokens = output_tokens
        return obj


def parse_retry_after(raw: str | None, now: datetime | None = None) -> float | None:
    """Seconds to wait from a ``Retry-After`` value: delta-seconds or an HTTP-date (RFC 9110).

    Garbage, negative seconds and dates in the past give ``None``.
    """
    if raw is None:
        return None
    text = raw.strip()
    try:
        seconds = float(text)
    except ValueError:
        pass
    else:
        return seconds if math.isfinite(seconds) and seconds >= 0 else None
    try:
        when = parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    delta = (when - (now or datetime.now(UTC))).total_seconds()
    return delta if delta >= 0 else None


def _retry_after(exc: BaseException) -> float | None:
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    raw = headers.get("retry-after") if headers is not None else None
    return parse_retry_after(raw if isinstance(raw, str) else None if raw is None else str(raw))


def _error(exc: BaseException) -> LLMProviderError:
    """Map an SDK failure. Only the type and a redacted message leave this module."""
    message = f"{type(exc).__name__}: {redact(str(exc))}"[:500]
    status = getattr(exc, "status_code", None)
    if isinstance(exc, (anthropic.AuthenticationError, anthropic.PermissionDeniedError)) or status in (401, 403):
        return LLMProviderError(message, retryable=False, code=LLM_AUTH_FAILED)
    return LLMProviderError(message, retryable=True, retry_after=_retry_after(exc))


class MuseProvider:
    """Streams and completes through Meta's Model API.

    ``client`` is for tests; otherwise an SDK client is built from ``base_url`` and the key.
    """

    def __init__(
        self,
        api_key: SecretStr,
        model: str,
        base_url: str | None = None,
        max_tokens: int = 4096,
        *,
        client: Any = None,
    ) -> None:
        url = base_url if base_url is not None else muse_base_url()
        parsed = urlparse(url)
        if parsed.scheme != "https" or not parsed.hostname:
            raise ConfigError("CAPME_MUSE_BASE_URL must be an https URL")
        self._model = model
        self._max_tokens = max_tokens
        # Req 5.10: redact the key before any request.
        key = api_key.get_secret_value()
        current = secret_values_in_use()
        if key not in current:
            configure_secrets([*current, key])
        self._client: Any = client or anthropic.AsyncAnthropic(
            api_key=key, base_url=url, max_retries=0
        )
        self.last_usage: tuple[int, int] | None = None

    @staticmethod
    def _request(req: LLMRequest | str) -> tuple[str, list[ChatMessage], int | None]:
        if isinstance(req, str):
            return "", [ChatMessage(role="user", content=req)], None
        return req.system, req.messages, req.max_tokens

    def _kwargs(self, req: LLMRequest | str) -> dict[str, Any]:
        system, messages, limit = self._request(req)
        kwargs: dict[str, Any] = {
            "model": self._model,
            "max_tokens": min(limit, self._max_tokens) if limit else self._max_tokens,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
        }
        if system:
            kwargs["system"] = system
        return kwargs

    def _record(self, message: Any) -> tuple[int, int]:
        usage = getattr(message, "usage", None)
        counts = (int(getattr(usage, "input_tokens", 0)), int(getattr(usage, "output_tokens", 0)))
        self.last_usage = counts
        return counts

    async def stream(self, req: LLMRequest | str) -> AsyncIterator[str]:
        try:
            async with self._client.messages.stream(**self._kwargs(req)) as stream:
                async for text in stream.text_stream:
                    yield text
                self._record(await stream.get_final_message())
        except anthropic.APIError as exc:
            raise _error(exc) from None
        except (OSError, ValueError) as exc:
            raise _error(exc) from None

    async def complete_text(self, req: LLMRequest | str) -> str:
        try:
            message = await self._client.messages.create(**self._kwargs(req))
        except anthropic.APIError as exc:
            raise _error(exc) from None
        except (OSError, ValueError) as exc:
            raise _error(exc) from None
        input_tokens, output_tokens = self._record(message)
        text = "".join(getattr(b, "text", "") for b in message.content)
        return Completion(text, input_tokens, output_tokens)
