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
    """A provider request failed. The message never contains a secret value."""


class LLMProvider(Protocol):
    def stream(self, req: LLMRequest) -> AsyncIterator[str]:
        """Yield text deltas. Raises ``LLMProviderError`` on any provider failure."""
        ...

    async def complete_text(self, req: LLMRequest) -> str:
        """One plain completion, used when CSP generation is disabled (Req 2.14)."""
        ...


ANTHROPIC = "anthropic"


def get_provider(settings: Settings) -> LLMProvider:
    """``AnthropicProvider`` unless another provider is named (Req 2.2)."""
    name = (settings.llm_provider or ANTHROPIC).strip().lower()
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
