"""Locked properties for task 5.2, Muse_Provider (A19).

Property IR
-----------
P1. Every configured endpoint accepted by MuseProvider uses HTTPS; all other
    schemes are rejected before a client can be created.
P2. A valid provider creates an Anthropic-compatible client with the selected
    model, base URL, API key, and retries disabled, and sends that model on
    every completion/stream request.
P3. Streaming exposes every text delta in order and completion results preserve
    the input/output usage reported by the final API message.
P4. Authentication and permission failures are non-retryable and carry the
    LLM_AUTH_FAILED code. Rate-limit and server failures are retryable and
    preserve a Retry-After value when supplied.
P5. The provider's public completion methods apply the same error mapping, so
    the CSP pipeline can stop on P4 authentication failures and count P4
    transient failures against its retry budget.

The SDK is replaced only at its network boundary. No model or provider logic
is mocked, and no live Muse request is made by the locked harness.
"""

from __future__ import annotations

import inspect
from collections.abc import AsyncIterator, Mapping
from types import SimpleNamespace
from typing import Any

import anthropic
import pytest
from hypothesis import given, settings, strategies as st
from pydantic import SecretStr

from capme.llm.muse_provider import MuseProvider


_SECRET = "muse-test-key"
_MODEL = "muse-spark-test"


class _FakeResponse:
    def __init__(self, text: str = "answer", input_tokens: int = 17, output_tokens: int = 9) -> None:
        self.content = [SimpleNamespace(text=text)]
        self.usage = SimpleNamespace(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )


class _FakeStream:
    def __init__(self, chunks: tuple[str, ...], response: _FakeResponse) -> None:
        self._chunks = chunks
        self._response = response
        self.text_stream = self._text_stream()

    async def _text_stream(self) -> AsyncIterator[str]:
        for chunk in self._chunks:
            yield chunk

    async def __aenter__(self) -> _FakeStream:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    async def __aiter__(self) -> AsyncIterator[object]:
        for chunk in self._chunks:
            yield SimpleNamespace(delta=SimpleNamespace(text=chunk))
        yield SimpleNamespace(type="message", message=self._response)

    async def get_final_message(self) -> _FakeResponse:
        return self._response


class _FakeMessages:
    def __init__(self) -> None:
        self.create_calls: list[dict[str, Any]] = []
        self.stream_calls: list[dict[str, Any]] = []
        self.response = _FakeResponse()
        self.chunks = ("an", "swer")
        self.error: BaseException | None = None

    async def create(self, **kwargs: Any) -> _FakeResponse:
        self.create_calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.response

    def stream(self, **kwargs: Any) -> _FakeStream:
        self.stream_calls.append(kwargs)
        if self.error is not None:
            return _RaisingStream(self.error)
        return _FakeStream(self.chunks, self.response)


class _RaisingStream:
    def __init__(self, error: BaseException) -> None:
        self.error = error

    async def __aenter__(self) -> _RaisingStream:
        raise self.error

    async def __aexit__(self, *_exc: object) -> None:
        return None


class _FakeClient:
    def __init__(self) -> None:
        self.messages = _FakeMessages()


def _provider(client: _FakeClient | None = None, *, base_url: str = "https://api.meta.test") -> MuseProvider:
    return MuseProvider(
        SecretStr(_SECRET),
        _MODEL,
        base_url,
        client=client,
    )


def _error(error_type: type[BaseException], status: int, retry_after: str | None = None) -> BaseException:
    """Build an anthropic error without making an HTTP request."""
    error = error_type.__new__(error_type)
    Exception.__init__(error, f"HTTP {status}")
    response = SimpleNamespace(
        status_code=status,
        headers={"retry-after": retry_after} if retry_after is not None else {},
    )
    error.response = response  # type: ignore[attr-defined]
    error.status_code = status  # type: ignore[attr-defined]
    return error


def _usage(value: object) -> tuple[int, int] | None:
    """Read the stable usage shape from a completion result or provider."""
    candidates: list[object] = [value]
    for name in ("usage", "last_usage", "last_completion"):
        candidates.append(getattr(value, name, None))
    for candidate in candidates:
        if candidate is None:
            continue
        if isinstance(candidate, Mapping):
            input_tokens = candidate.get("input_tokens")
            output_tokens = candidate.get("output_tokens")
        else:
            input_tokens = getattr(candidate, "input_tokens", None)
            output_tokens = getattr(candidate, "output_tokens", None)
        if isinstance(input_tokens, int) and isinstance(output_tokens, int):
            return input_tokens, output_tokens
    return None


async def _complete(provider: MuseProvider, prompt: str) -> object:
    """Call the required complete_text operation without assuming keyword names."""
    method = provider.complete_text
    signature = inspect.signature(method)
    positional = [p for p in signature.parameters.values() if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
    if positional:
        return await method(prompt)
    if "prompt" in signature.parameters:
        return await method(prompt=prompt)
    if "text" in signature.parameters:
        return await method(text=prompt)
    return await method(messages=prompt)


async def _stream(provider: MuseProvider, prompt: str) -> list[object]:
    """Collect either an async-generator stream or an awaitable stream result."""
    method = provider.stream
    signature = inspect.signature(method)
    positional = [p for p in signature.parameters.values() if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
    result = method(prompt) if positional else method(prompt=prompt)
    if inspect.isawaitable(result):
        result = await result
    if hasattr(result, "__aiter__"):
        return [item async for item in result]
    return list(result)


@settings(max_examples=200, deadline=None)
@given(st.sampled_from(["http", "http+unix", "ftp", "file", "ws", ""]))
def test_muse_provider_rejects_every_non_https_base_url(scheme: str) -> None:
    base_url = f"{scheme}://api.meta.test" if scheme else "api.meta.test"
    with pytest.raises(Exception, match="(?i)https"):
        _provider(base_url=base_url)


@settings(max_examples=200, deadline=None)
@given(st.sampled_from(["https://api.meta.test", "https://meta.example/v1", "https://127.0.0.1:9443"]))
def test_muse_provider_constructs_anthropic_compatible_client(base_url: str) -> None:
    # A per-example MonkeyPatch context, not the function-scoped `monkeypatch`
    # fixture: Hypothesis rejects function-scoped fixtures under @given
    # (HealthCheck.function_scoped_fixture), and each example needs a fresh patch.
    calls: list[dict[str, Any]] = []

    class ConstructedClient(_FakeClient):
        def __init__(self, **kwargs: Any) -> None:
            super().__init__()
            calls.append(kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("capme.llm.muse_provider.anthropic.AsyncAnthropic", ConstructedClient)
        provider = MuseProvider(SecretStr(_SECRET), _MODEL, base_url)

    assert calls == [{"api_key": _SECRET, "base_url": base_url, "max_retries": 0}]
    assert provider is not None


@pytest.mark.asyncio
async def test_complete_text_sends_model_and_reports_final_usage() -> None:
    client = _FakeClient()
    result = await _complete(_provider(client), "What is in the source?")

    assert client.messages.create_calls
    request = client.messages.create_calls[-1]
    assert request["model"] == _MODEL
    assert _usage(result) == (17, 9)


@pytest.mark.asyncio
async def test_stream_yields_all_deltas_in_order_and_sends_model() -> None:
    client = _FakeClient()
    chunks = await _stream(_provider(client), "stream this")

    assert client.messages.stream_calls
    assert client.messages.stream_calls[-1]["model"] == _MODEL
    text = "".join(
        item if isinstance(item, str) else getattr(getattr(item, "delta", None), "text", "")
        for item in chunks
    )
    assert text == "answer"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error_type,status",
    [
        (anthropic.AuthenticationError, 401),
        (anthropic.PermissionDeniedError, 403),
    ],
)
async def test_authentication_failures_are_non_retryable_and_redacted(error_type: type[BaseException], status: int) -> None:
    client = _FakeClient()
    client.messages.error = _error(error_type, status)

    with pytest.raises(Exception) as raised:
        await _complete(_provider(client), "secret prompt")

    error = raised.value
    assert getattr(error, "retryable") is False
    assert getattr(error, "code") == "LLM_AUTH_FAILED"
    assert _SECRET not in str(error)


@settings(max_examples=200, deadline=None)
@given(st.integers(min_value=0, max_value=3600).map(str))
@pytest.mark.asyncio
async def test_rate_limit_failures_are_retryable_and_preserve_retry_after(retry_after: str) -> None:
    client = _FakeClient()
    client.messages.error = _error(anthropic.RateLimitError, 429, retry_after)

    with pytest.raises(Exception) as raised:
        await _complete(_provider(client), "retry me")

    error = raised.value
    assert getattr(error, "retryable") is True
    assert getattr(error, "retry_after") == float(retry_after)


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [500, 502, 503, 504])
async def test_server_failures_are_retryable(status: int) -> None:
    client = _FakeClient()
    client.messages.error = _error(anthropic.APIStatusError, status)

    with pytest.raises(Exception) as raised:
        await _complete(_provider(client), "retry me")

    assert getattr(raised.value, "retryable") is True
