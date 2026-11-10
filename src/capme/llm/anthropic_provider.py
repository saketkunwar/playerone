"""AnthropicProvider: the default LLM_Provider (design component 2; Req 2.2)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import anthropic
from anthropic.types import AssistantMessageParam, MessageParam, UserMessageParam
from pydantic import SecretStr

from capme.llm.provider import LLMProviderError, LLMRequest
from capme.security.redact import redact


def _messages(req: LLMRequest) -> list[MessageParam]:
    return [
        UserMessageParam(role="user", content=m.content)
        if m.role == "user"
        else AssistantMessageParam(role="assistant", content=m.content)
        for m in req.messages
    ]


def _error(exc: BaseException) -> LLMProviderError:
    """Only the exception type and a redacted message leave this module."""
    return LLMProviderError(f"{type(exc).__name__}: {redact(str(exc))}"[:500])


class AnthropicProvider:
    """Streams text deltas from the Anthropic Messages API.

    ``client`` is for tests; production code leaves it unset and the SDK client is built from
    ``api_key``.
    """

    def __init__(
        self,
        api_key: SecretStr,
        model: str,
        max_tokens: int = 4096,
        *,
        client: Any = None,
    ) -> None:
        self._model = model
        self._max_tokens = max_tokens
        self._client: Any = client or anthropic.AsyncAnthropic(
            api_key=api_key.get_secret_value(), max_retries=0
        )

    def _limit(self, req: LLMRequest) -> int:
        return min(req.max_tokens, self._max_tokens)

    async def stream(self, req: LLMRequest) -> AsyncIterator[str]:
        try:
            async with self._client.messages.stream(
                model=self._model,
                max_tokens=self._limit(req),
                system=req.system,
                messages=_messages(req),
            ) as stream:
                async for text in stream.text_stream:
                    yield text
        except anthropic.APIError as exc:
            raise _error(exc) from None
        except (OSError, ValueError) as exc:
            raise _error(exc) from None

    async def complete_text(self, req: LLMRequest) -> str:
        try:
            message = await self._client.messages.create(
                model=self._model,
                max_tokens=self._limit(req),
                system=req.system,
                messages=_messages(req),
            )
        except anthropic.APIError as exc:
            raise _error(exc) from None
        except (OSError, ValueError) as exc:
            raise _error(exc) from None
        return "".join(
            block.text for block in message.content if getattr(block, "type", "") == "text"
        )
