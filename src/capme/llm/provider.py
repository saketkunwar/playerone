"""LLM_Provider interface (design component 2; Req 2.1, 2.2, 2.14).

The CSP_Pipeline asks for every completion through ``LLMProvider``. ``get_provider`` picks the
implementation from settings; Anthropic is the default when ``CAPME_LLM_PROVIDER`` is unset.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Literal, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from capme.config import ConfigError, Settings


class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    role: Literal["user", "assistant"]
    content: str


class LLMRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    system: str
    messages: list[ChatMessage]
    max_tokens: int = Field(gt=0)
    request_id: UUID


class LLMProviderError(Exception):
    """A provider request failed. The message never contains a secret value.

    ``retryable`` is False for failures a retry cannot fix (authentication). ``retry_after`` is
    the minimum wait in seconds the service asked for. ``code`` is a Notice code, if any.
    """

    def __init__(
        self,
        message: str = "",
        *,
        retryable: bool = True,
        retry_after: float | None = None,
        code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.retry_after = retry_after
        self.code = code


class LLMProvider(Protocol):
    def stream(self, req: LLMRequest) -> AsyncIterator[str]:
        """Yield text deltas. Raises ``LLMProviderError`` on any provider failure."""
        ...

    async def complete_text(self, req: LLMRequest) -> str:
        """One plain completion, used when CSP generation is disabled (Req 2.14)."""
        ...


ANTHROPIC = "anthropic"
MUSE = "muse"


def get_provider(settings: Settings, muse_auth_file: str | None = None) -> LLMProvider:
    """``AnthropicProvider`` unless another provider is named (Req 2.2).

    ``muse_auth_file`` is the ``[muse].auth_file`` value; ``CAPME_MUSE_AUTH_FILE`` wins (Req 5.4).
    """
    name = (settings.llm_provider or ANTHROPIC).strip().lower()
    if name == MUSE:
        from capme.llm.muse_provider import MuseProvider, load_muse_key

        if not settings.llm_model:
            raise ConfigError("CAPME_LLM_MODEL is not set")
        return MuseProvider(
            load_muse_key(auth_file=muse_auth_file), settings.llm_model, max_tokens=settings.llm_max_tokens
        )
    if name != ANTHROPIC:
        raise ConfigError(f"unsupported CAPME_LLM_PROVIDER {settings.llm_provider!r}")
    if settings.anthropic_api_key is None:
        raise ConfigError("ANTHROPIC_API_KEY is not set")
    if not settings.llm_model:
        raise ConfigError("CAPME_LLM_MODEL is not set")
    from capme.llm.anthropic_provider import AnthropicProvider

    return AnthropicProvider(
        settings.anthropic_api_key, settings.llm_model, max_tokens=settings.llm_max_tokens
    )
