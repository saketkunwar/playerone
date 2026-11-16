"""Unit tests for Muse_Provider gaps (capme-agent-frontend 5.2): one default base URL, SDK URL
joining, Retry-After as seconds or HTTP-date, config env overrides, error mapping, usage."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx
import pytest
from pydantic import SecretStr

from capme.config import (
    DEFAULT_MUSE_BASE_URL,
    ConfigError,
    MuseSection,
    load_frontend_config,
)
from capme.llm import muse_provider
from capme.llm.muse_provider import (
    DEFAULT_BASE_URL,
    MuseProvider,
    load_muse_key,
    muse_base_url,
    parse_retry_after,
    sdk_base_url,
)
from capme.llm.provider import LLMProviderError, LLMRequest

NOW = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)


def test_one_default_base_url() -> None:
    assert DEFAULT_BASE_URL == DEFAULT_MUSE_BASE_URL == MuseSection().base_url == "https://api.meta.ai"
    assert muse_base_url({}) == "https://api.meta.ai"
    assert muse_base_url({}, "https://cfg.test") == "https://cfg.test"
    assert muse_base_url({"CAPME_MUSE_BASE_URL": "https://env.test"}, "https://cfg.test") == "https://env.test"
    assert muse_base_url({}, "https://cfg.test/v1/") == "https://cfg.test"


@pytest.mark.parametrize(
    ("configured", "expected"),
    [
        ("https://api.meta.ai", "https://api.meta.ai"),
        ("https://api.meta.ai/", "https://api.meta.ai"),
        ("https://api.meta.ai/v1", "https://api.meta.ai"),
        ("https://api.meta.ai/v1/", "https://api.meta.ai"),
        ("https://gw.test/prefix", "https://gw.test/prefix"),
    ],
)
def test_sdk_base_url_never_doubles_v1(configured: str, expected: str) -> None:
    assert sdk_base_url(configured) == expected


@pytest.mark.parametrize("configured", ["https://api.meta.ai", "https://api.meta.ai/v1", "https://api.meta.ai/v1/"])
def test_resolved_url_posts_to_single_v1_messages(configured: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CAPME_MUSE_BASE_URL", configured)
    provider = MuseProvider(SecretStr("k-single-v1-key"), "m")
    assert str(provider._client._prepare_url("/v1/messages")) == "https://api.meta.ai/v1/messages"


def test_default_provider_uses_default_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CAPME_MUSE_BASE_URL", raising=False)
    provider = MuseProvider(SecretStr("k-default-url-key"), "m")
    assert str(provider._client._prepare_url("/v1/messages")) == "https://api.meta.ai/v1/messages"


@pytest.mark.parametrize("url", ["http://api.meta.ai", "api.meta.ai", "https://", "ftp://x.test"])
def test_non_https_refused(url: str) -> None:
    with pytest.raises(ConfigError):
        MuseProvider(SecretStr("k-nonhttps-key"), "m", url, client=object())


def test_retry_after_seconds() -> None:
    assert parse_retry_after("7") == 7.0
    assert parse_retry_after("0") == 0.0
    assert parse_retry_after(" 2.5 ") == 2.5
    assert parse_retry_after("-3") is None
    assert parse_retry_after("nan") is None
    assert parse_retry_after("inf") is None


def test_retry_after_http_date() -> None:
    future = NOW + timedelta(seconds=90)
    assert parse_retry_after(format_datetime(future, usegmt=True), NOW) == 90.0
    assert parse_retry_after("Thu, 01 Jan 2026 12:00:30 GMT", NOW) == 30.0
    # A date in the past is treated like negative seconds.
    assert parse_retry_after(format_datetime(NOW - timedelta(seconds=5), usegmt=True), NOW) is None
    assert parse_retry_after(format_datetime(NOW, usegmt=True), NOW) == 0.0


def test_retry_after_http_date_uses_real_clock() -> None:
    soon = datetime.now(UTC) + timedelta(seconds=60)
    value = parse_retry_after(format_datetime(soon, usegmt=True))
    assert value is not None and 50 <= value <= 61


@pytest.mark.parametrize("raw", [None, "", "soon", "Someday, 99 Foo 2026", "12:00", "1,5"])
def test_retry_after_garbage_ignored(raw: str | None) -> None:
    assert parse_retry_after(raw, NOW) is None


def _status_error(status: int, headers: dict[str, str]) -> anthropic.APIStatusError:
    request = httpx.Request("POST", "https://api.meta.ai/v1/messages")
    response = httpx.Response(status, headers=headers, request=request, json={"error": {"message": "x"}})
    return anthropic.APIStatusError("boom", response=response, body=None)


class _FakeMessages:
    def __init__(self, error: Exception | None = None, message: Any = None, chunks: list[str] | None = None) -> None:
        self.error = error
        self.message = message
        self.chunks = chunks or []
        self.kwargs: dict[str, Any] = {}

    async def create(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        if self.error:
            raise self.error
        return self.message

    def stream(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        outer = self

        class _Ctx:
            async def __aenter__(self) -> Any:
                if outer.error:
                    raise outer.error

                async def texts() -> Any:
                    for c in outer.chunks:
                        yield c

                async def final() -> Any:
                    return outer.message

                return SimpleNamespace(text_stream=texts(), get_final_message=final)

            async def __aexit__(self, *exc: object) -> None:
                return None

        return _Ctx()


def _provider(messages: _FakeMessages) -> MuseProvider:
    return MuseProvider(SecretStr("k-fake-client-key"), "muse-x", "https://api.meta.ai", client=SimpleNamespace(messages=messages))


def _message(text: str = "hi") -> Any:
    return SimpleNamespace(
        content=[SimpleNamespace(text=text)], usage=SimpleNamespace(input_tokens=11, output_tokens=22)
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [401, 403])
async def test_auth_errors_not_retryable(status: int) -> None:
    provider = _provider(_FakeMessages(error=_status_error(status, {"retry-after": "5"})))
    with pytest.raises(LLMProviderError) as raised:
        await provider.complete_text("q")
    assert raised.value.retryable is False
    assert raised.value.code == "LLM_AUTH_FAILED"


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [429, 500, 503])
async def test_rate_and_server_errors_retryable_with_retry_after(status: int) -> None:
    provider = _provider(_FakeMessages(error=_status_error(status, {"retry-after": "4"})))
    with pytest.raises(LLMProviderError) as raised:
        await provider.complete_text("q")
    assert raised.value.retryable is True
    assert raised.value.retry_after == 4.0


@pytest.mark.asyncio
async def test_http_date_retry_after_reaches_error() -> None:
    when = format_datetime(datetime.now(UTC) + timedelta(seconds=120), usegmt=True)
    provider = _provider(_FakeMessages(error=_status_error(429, {"retry-after": when})))
    with pytest.raises(LLMProviderError) as raised:
        await provider.complete_text("q")
    assert raised.value.retry_after is not None and 100 <= raised.value.retry_after <= 121


@pytest.mark.asyncio
async def test_garbage_retry_after_gives_none() -> None:
    provider = _provider(_FakeMessages(error=_status_error(429, {"retry-after": "later"})))
    with pytest.raises(LLMProviderError) as raised:
        await provider.complete_text("q")
    assert raised.value.retry_after is None and raised.value.retryable is True


@pytest.mark.asyncio
async def test_complete_text_reports_usage_and_passes_request() -> None:
    fake = _FakeMessages(message=_message("answer"))
    provider = _provider(fake)
    out = await provider.complete_text(LLMRequest(request_id=uuid.uuid4(), system="sys", messages=[], max_tokens=50))
    assert out == "answer"
    assert (out.input_tokens, out.output_tokens) == (11, 22)  # type: ignore[attr-defined]
    assert provider.last_usage == (11, 22)
    assert fake.kwargs["model"] == "muse-x" and fake.kwargs["system"] == "sys"


@pytest.mark.asyncio
async def test_stream_yields_text_and_reports_usage() -> None:
    provider = _provider(_FakeMessages(message=_message(), chunks=["a", "b"]))
    assert [c async for c in provider.stream("q")] == ["a", "b"]
    assert provider.last_usage == (11, 22)


@pytest.mark.asyncio
async def test_stream_error_mapped() -> None:
    provider = _provider(_FakeMessages(error=_status_error(401, {})))
    with pytest.raises(LLMProviderError) as raised:
        _ = [c async for c in provider.stream("q")]
    assert raised.value.code == "LLM_AUTH_FAILED"


def test_error_message_hides_key() -> None:
    provider = _provider(_FakeMessages())
    assert provider is not None
    err = muse_provider._error(RuntimeError("bad k-fake-client-key here"))
    assert "k-fake-client-key" not in str(err)


def test_config_env_overrides(tmp_path: Path) -> None:
    toml = tmp_path / "capme.toml"
    toml.write_text('[muse]\nauth_file = "/cfg/auth.json"\nbase_url = "https://cfg.test"\n')
    cfg = load_frontend_config(toml, {})
    assert (cfg.muse.auth_file, cfg.muse.base_url) == ("/cfg/auth.json", "https://cfg.test")
    env = {"CAPME_MUSE_AUTH_FILE": "/env/auth.json", "CAPME_MUSE_BASE_URL": "https://env.test"}
    cfg = load_frontend_config(toml, env)
    assert (cfg.muse.auth_file, cfg.muse.base_url) == ("/env/auth.json", "https://env.test")
    assert load_frontend_config(tmp_path / "missing.toml", env).muse.base_url == "https://env.test"
    assert load_frontend_config(tmp_path / "missing.toml", {}).muse.base_url == DEFAULT_MUSE_BASE_URL
    assert load_frontend_config(toml, {"CAPME_MUSE_BASE_URL": ""}).muse.base_url == "https://cfg.test"


def test_config_value_feeds_key_loader(tmp_path: Path) -> None:
    path = tmp_path / "auth.json"
    path.write_text(json.dumps({"providers": {"meta": {"api_key": "cfg-file-key-1"}}}))
    path.chmod(0o600)
    assert load_muse_key({}, str(path)).get_secret_value() == "cfg-file-key-1"
    other = tmp_path / "missing.json"
    with pytest.raises(ConfigError):  # the env variable wins over the configured value
        load_muse_key({"CAPME_MUSE_AUTH_FILE": str(other)}, str(path))


def test_system_prompt_states_the_headline_minimum_the_validator_enforces() -> None:
    """Task 34.3: Muse wrote 10 and 11 word headlines because the prompt only gave the maximum."""
    from capme.csp.prompts import build_system_prompt
    from capme.csp.validator import MIN_HEADLINE_WORDS

    text = build_system_prompt(message_id=uuid.uuid4(), headline_ceiling=20)
    assert f"at least {MIN_HEADLINE_WORDS} and at most 20 words" in text
