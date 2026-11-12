"""Vanilla tests for the Muse_Provider (capme-agent-frontend task 5.2, vanilla task 5.3).

Requirement 5 criteria 2 to 11. The HTTP layer is mocked with ``httpx2.MockTransport`` under
the real ``anthropic`` SDK client, so no network and no live Muse API are used. All key
values are random per run and never written to disk outside ``tmp_path``.

Run (from the repository root, one heavy job at a time):
    systemd-run --user --scope -q -p MemoryMax=4G -p MemorySwapMax=0 \
        .venv/bin/python -m pytest verification/vanilla/capme-agent-frontend/5.2 -q --tb=short
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import time
from collections.abc import Callable, Iterator
from email.utils import formatdate
from pathlib import Path
from typing import Any
from uuid import uuid4

import anthropic
import httpx2 as httpx
import pytest
from pydantic import SecretStr

from capme.config import ConfigError, Settings
from capme.csp import pipeline as pipeline_mod
from capme.csp.pipeline import CspPipeline
from capme.llm import muse_provider as mp
from capme.llm.muse_provider import MuseProvider, load_muse_key, muse_base_url
from capme.llm.provider import ChatMessage, LLMProviderError, LLMRequest, get_provider
from capme.security.redact import configure_secrets, redact, secret_values_in_use

KEY = "key-" + secrets.token_hex(12)
OTHER_KEY = "other-" + secrets.token_hex(12)
ACCESS_TOKEN = "tok-" + secrets.token_hex(12)
BASE = "https://muse.test.invalid/api"
MODEL = "muse-test-model"

REAL_ASYNC_ANTHROPIC = anthropic.AsyncAnthropic

# ---------------------------------------------------------------------------------------
# fixtures and helpers
# ---------------------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    for name in ("MODEL_API_KEY", "CAPME_MUSE_AUTH_FILE", "CAPME_MUSE_BASE_URL", "CAPME_LLM_PROVIDER"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    saved = secret_values_in_use()
    configure_secrets([])
    try:
        yield
    finally:
        configure_secrets(saved)


def write_auth(path: Path, data: Any, mode: int = 0o600) -> Path:
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    os.chmod(path, mode)
    return path


def good_auth(path: Path, key: str = KEY, mode: int = 0o600) -> Path:
    return write_auth(path, {"providers": {"meta": {"api_key": key}}, "access_token": ACCESS_TOKEN}, mode)


def message_json(text: str | list[str], input_tokens: int = 11, output_tokens: int = 7) -> dict[str, Any]:
    blocks = [text] if isinstance(text, str) else text
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": MODEL,
        "content": [{"type": "text", "text": t} for t in blocks],
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens},
    }


def sse_body(chunks: list[str], input_tokens: int = 11, output_tokens: int = 7) -> bytes:
    def ev(name: str, data: dict[str, Any]) -> str:
        return f"event: {name}\ndata: {json.dumps(data)}\n\n"

    parts = [
        ev(
            "message_start",
            {
                "type": "message_start",
                "message": {
                    "id": "msg_1",
                    "type": "message",
                    "role": "assistant",
                    "model": MODEL,
                    "content": [],
                    "stop_reason": None,
                    "stop_sequence": None,
                    "usage": {"input_tokens": input_tokens, "output_tokens": 1},
                },
            },
        ),
        ev(
            "content_block_start",
            {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        ),
    ]
    for c in chunks:
        parts.append(
            ev(
                "content_block_delta",
                {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": c}},
            )
        )
    parts += [
        ev("content_block_stop", {"type": "content_block_stop", "index": 0}),
        ev(
            "message_delta",
            {
                "type": "message_delta",
                "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                "usage": {"output_tokens": output_tokens},
            },
        ),
        ev("message_stop", {"type": "message_stop"}),
    ]
    return "".join(parts).encode()


def error_response(status: int, message: str = "nope", headers: dict[str, str] | None = None) -> httpx.Response:
    body = {"type": "error", "error": {"type": "api_error", "message": message}}
    return httpx.Response(status, json=body, headers=headers or {})


class FakeService:
    """A mocked Model API. ``responder`` gets the request body and returns a response."""

    def __init__(self, responder: Callable[[dict[str, Any]], httpx.Response] | None = None) -> None:
        self.requests: list[httpx.Request] = []
        self.bodies: list[dict[str, Any]] = []
        self.client_kwargs: list[dict[str, Any]] = []
        self.at_request: Callable[[httpx.Request], None] | None = None
        self.responder = responder or self._default

    @staticmethod
    def _default(body: dict[str, Any]) -> httpx.Response:
        if body.get("stream"):
            return httpx.Response(
                200, content=sse_body(["Hel", "lo"]), headers={"content-type": "text/event-stream"}
            )
        return httpx.Response(200, json=message_json("Hello"))

    def handler(self, request: httpx.Request) -> httpx.Response:
        if self.at_request is not None:
            self.at_request(request)
        self.requests.append(request)
        body = json.loads(request.content) if request.content else {}
        self.bodies.append(body)
        return self.responder(body)

    def factory(self, **kwargs: Any) -> Any:
        self.client_kwargs.append(dict(kwargs))
        http = httpx.AsyncClient(transport=httpx.MockTransport(self.handler))
        return REAL_ASYNC_ANTHROPIC(http_client=http, **kwargs)


@pytest.fixture
def service(monkeypatch: pytest.MonkeyPatch) -> FakeService:
    svc = FakeService()
    monkeypatch.setattr(anthropic, "AsyncAnthropic", svc.factory)
    return svc


def provider(**kw: Any) -> MuseProvider:
    kw.setdefault("base_url", BASE)
    return MuseProvider(SecretStr(KEY), MODEL, **kw)


def request(text: str = "hi", *, system: str = "be brief", max_tokens: int = 256) -> LLMRequest:
    return LLMRequest(
        system=system,
        messages=[ChatMessage(role="user", content=text)],
        max_tokens=max_tokens,
        request_id=uuid4(),
    )


def collect(p: MuseProvider, req: LLMRequest | str) -> list[str]:
    async def go() -> list[str]:
        return [d async for d in p.stream(req)]

    return asyncio.run(go())


def complete(p: MuseProvider, req: LLMRequest | str) -> str:
    return asyncio.run(p.complete_text(req))


def raised_by_stream(p: MuseProvider) -> LLMProviderError:
    with pytest.raises(LLMProviderError) as info:
        collect(p, request())
    return info.value


def raised_by_complete(p: MuseProvider) -> LLMProviderError:
    with pytest.raises(LLMProviderError) as info:
        complete(p, request())
    return info.value


# ---------------------------------------------------------------------------------------
# Req 5.2: LLM_Provider interface, including streaming
# ---------------------------------------------------------------------------------------


def test_5_2_stream_yields_text_deltas_in_order(service: FakeService) -> None:
    service.responder = lambda body: httpx.Response(
        200, content=sse_body(["a", "b", "c"]), headers={"content-type": "text/event-stream"}
    )
    assert collect(provider(), request()) == ["a", "b", "c"]


def test_5_2_stream_request_asks_for_streaming(service: FakeService) -> None:
    collect(provider(), request())
    assert service.bodies[0]["stream"] is True


def test_5_2_complete_text_returns_text(service: FakeService) -> None:
    assert complete(provider(), request()) == "Hello"
    assert not service.bodies[0].get("stream")


def test_5_2_complete_text_joins_text_blocks(service: FakeService) -> None:
    service.responder = lambda body: httpx.Response(200, json=message_json(["foo", "bar"]))
    assert complete(provider(), request()) == "foobar"


def test_5_2_request_carries_model_messages_and_system(service: FakeService) -> None:
    req = LLMRequest(
        system="sys prompt",
        messages=[
            ChatMessage(role="user", content="q1"),
            ChatMessage(role="assistant", content="a1"),
            ChatMessage(role="user", content="q2"),
        ],
        max_tokens=64,
        request_id=uuid4(),
    )
    complete(provider(), req)
    body = service.bodies[0]
    assert body["model"] == MODEL
    assert body["system"] == "sys prompt"
    assert [(m["role"], m["content"]) for m in body["messages"]] == [
        ("user", "q1"),
        ("assistant", "a1"),
        ("user", "q2"),
    ]


def test_5_2_empty_system_is_omitted(service: FakeService) -> None:
    complete(provider(), request(system=""))
    assert not service.bodies[0].get("system")


def test_5_2_plain_string_request_is_a_user_message(service: FakeService) -> None:
    complete(provider(), "just a string")
    assert service.bodies[0]["messages"] == [{"role": "user", "content": "just a string"}]


def test_5_2_request_max_tokens_is_used_when_below_the_provider_limit(service: FakeService) -> None:
    complete(provider(max_tokens=1000), request(max_tokens=50))
    assert service.bodies[0]["max_tokens"] == 50


def test_5_2_provider_max_tokens_caps_the_request(service: FakeService) -> None:
    complete(provider(max_tokens=100), request(max_tokens=5000))
    assert service.bodies[0]["max_tokens"] == 100


def test_5_2_api_key_is_sent_to_the_service(service: FakeService) -> None:
    complete(provider(), request())
    sent = service.requests[0].headers
    assert any(KEY in v for v in sent.values())


def test_5_2_sdk_retries_are_disabled(service: FakeService) -> None:
    """The CSP_Pipeline owns retries (engine Req 2.9); one call must be one HTTP request."""
    service.responder = lambda body: error_response(503)
    raised_by_complete(provider())
    assert len(service.requests) == 1


# ---------------------------------------------------------------------------------------
# Req 5.3: selection through get_provider
# ---------------------------------------------------------------------------------------


def make_settings(**kw: Any) -> Settings:
    kw.setdefault("bearer_token", SecretStr("bearer-" + secrets.token_hex(8)))
    kw.setdefault("llm_provider", "muse")
    kw.setdefault("llm_model", MODEL)
    return Settings(**kw)


def test_5_3_get_provider_returns_a_muse_provider(monkeypatch: pytest.MonkeyPatch, service: FakeService) -> None:
    monkeypatch.setenv("MODEL_API_KEY", KEY)
    assert isinstance(get_provider(make_settings()), MuseProvider)


def test_5_3_provider_name_is_case_insensitive(monkeypatch: pytest.MonkeyPatch, service: FakeService) -> None:
    monkeypatch.setenv("MODEL_API_KEY", KEY)
    assert isinstance(get_provider(make_settings(llm_provider="Muse")), MuseProvider)


def test_5_3_get_provider_uses_the_configured_model(monkeypatch: pytest.MonkeyPatch, service: FakeService) -> None:
    monkeypatch.setenv("MODEL_API_KEY", KEY)
    p = get_provider(make_settings(llm_model="muse-other-9"))
    asyncio.run(p.complete_text(request()))  # type: ignore[arg-type]
    assert service.bodies[0]["model"] == "muse-other-9"


def test_5_3_get_provider_applies_the_settings_max_tokens(
    monkeypatch: pytest.MonkeyPatch, service: FakeService
) -> None:
    monkeypatch.setenv("MODEL_API_KEY", KEY)
    p = get_provider(make_settings(llm_max_tokens=77))
    asyncio.run(p.complete_text(request(max_tokens=5000)))  # type: ignore[arg-type]
    assert service.bodies[0]["max_tokens"] == 77


def test_5_3_missing_model_refuses(monkeypatch: pytest.MonkeyPatch, service: FakeService) -> None:
    monkeypatch.setenv("MODEL_API_KEY", KEY)
    with pytest.raises(ConfigError):
        get_provider(make_settings(llm_model=None))


def test_5_3_anthropic_stays_the_default_provider() -> None:
    from capme.llm.anthropic_provider import AnthropicProvider

    s = Settings(
        bearer_token=SecretStr("bearer-" + secrets.token_hex(8)),
        anthropic_api_key=SecretStr("sk-ant-" + secrets.token_hex(12)),
        llm_model=MODEL,
    )
    assert isinstance(get_provider(s), AnthropicProvider)


# ---------------------------------------------------------------------------------------
# Req 5.4: where the key comes from
# ---------------------------------------------------------------------------------------


def test_5_4_env_key_is_used() -> None:
    assert load_muse_key({"MODEL_API_KEY": KEY}).get_secret_value() == KEY


def test_5_4_env_key_wins_over_the_auth_file(tmp_path: Path) -> None:
    f = good_auth(tmp_path / "auth.json", key=OTHER_KEY)
    key = load_muse_key({"MODEL_API_KEY": KEY, "CAPME_MUSE_AUTH_FILE": str(f)})
    assert key.get_secret_value() == KEY


def test_5_4_auth_file_named_by_env_is_used(tmp_path: Path) -> None:
    f = good_auth(tmp_path / "auth.json")
    assert load_muse_key({"CAPME_MUSE_AUTH_FILE": str(f)}).get_secret_value() == KEY


def test_5_4_default_auth_file_is_under_home(tmp_path: Path) -> None:
    home_file = tmp_path / "home" / ".config" / "muse" / "auth.json"
    home_file.parent.mkdir(parents=True)
    good_auth(home_file)
    assert load_muse_key({}).get_secret_value() == KEY


def test_5_4_default_auth_file_is_used_when_env_value_is_absent(tmp_path: Path) -> None:
    home_file = tmp_path / "home" / ".config" / "muse" / "auth.json"
    home_file.parent.mkdir(parents=True)
    good_auth(home_file, key=OTHER_KEY)
    assert load_muse_key({"UNRELATED": "x"}).get_secret_value() == OTHER_KEY


def test_5_4_reads_the_process_environment_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MODEL_API_KEY", KEY)
    assert load_muse_key().get_secret_value() == KEY


def test_5_4_key_is_a_secret_str_that_does_not_print() -> None:
    key = load_muse_key({"MODEL_API_KEY": KEY})
    assert isinstance(key, SecretStr)
    assert KEY not in repr(key) and KEY not in str(key)


def test_5_4_file_with_extra_fields_still_yields_the_api_key(tmp_path: Path) -> None:
    f = write_auth(
        tmp_path / "auth.json",
        {"version": 2, "providers": {"other": {"api_key": OTHER_KEY}, "meta": {"api_key": KEY, "x": 1}}},
    )
    assert load_muse_key({"CAPME_MUSE_AUTH_FILE": str(f)}).get_secret_value() == KEY


def test_5_4_owner_read_only_mode_is_accepted(tmp_path: Path) -> None:
    f = good_auth(tmp_path / "auth.json", mode=0o400)
    assert load_muse_key({"CAPME_MUSE_AUTH_FILE": str(f)}).get_secret_value() == KEY


# ---------------------------------------------------------------------------------------
# Req 5.5: the access_token field is never used
# ---------------------------------------------------------------------------------------


def test_5_5_access_token_is_never_returned(tmp_path: Path) -> None:
    f = good_auth(tmp_path / "auth.json")
    key = load_muse_key({"CAPME_MUSE_AUTH_FILE": str(f)}).get_secret_value()
    assert key != ACCESS_TOKEN


def test_5_5_a_file_with_only_an_access_token_is_not_a_key(tmp_path: Path) -> None:
    f = write_auth(tmp_path / "auth.json", {"access_token": ACCESS_TOKEN})
    with pytest.raises(ConfigError):
        load_muse_key({"CAPME_MUSE_AUTH_FILE": str(f)})


def test_5_5_top_level_api_key_is_not_a_substitute(tmp_path: Path) -> None:
    f = write_auth(tmp_path / "auth.json", {"api_key": OTHER_KEY, "access_token": ACCESS_TOKEN})
    with pytest.raises(ConfigError):
        load_muse_key({"CAPME_MUSE_AUTH_FILE": str(f)})


def test_5_5_access_token_inside_the_meta_provider_is_not_a_key(tmp_path: Path) -> None:
    f = write_auth(tmp_path / "auth.json", {"providers": {"meta": {"access_token": ACCESS_TOKEN}}})
    with pytest.raises(ConfigError):
        load_muse_key({"CAPME_MUSE_AUTH_FILE": str(f)})


def test_5_5_requests_never_carry_the_access_token(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, service: FakeService
) -> None:
    monkeypatch.setenv("CAPME_MUSE_AUTH_FILE", str(good_auth(tmp_path / "auth.json")))
    p = get_provider(make_settings())
    asyncio.run(p.complete_text(request()))  # type: ignore[arg-type]
    req = service.requests[0]
    assert ACCESS_TOKEN not in str(dict(req.headers)) and ACCESS_TOKEN not in req.content.decode()
    assert any(KEY in v for v in req.headers.values())


# ---------------------------------------------------------------------------------------
# Req 5.6: refuse to start, report condition and path, never the secret
# ---------------------------------------------------------------------------------------


def refusal(env: dict[str, str]) -> str:
    with pytest.raises(ConfigError) as info:
        load_muse_key(env)
    return str(info.value)


def test_5_6_no_key_and_no_file_refuses_and_names_the_path(tmp_path: Path) -> None:
    missing = tmp_path / "absent.json"
    assert str(missing) in refusal({"CAPME_MUSE_AUTH_FILE": str(missing)})


def test_5_6_no_key_and_no_default_file_refuses_and_names_the_default_path(tmp_path: Path) -> None:
    message = refusal({})
    assert str(tmp_path / "home" / ".config" / "muse" / "auth.json") in message


def test_5_6_unparseable_file_refuses_and_names_the_path(tmp_path: Path) -> None:
    f = write_auth(tmp_path / "auth.json", "{ this is : not json " + KEY)
    message = refusal({"CAPME_MUSE_AUTH_FILE": str(f)})
    assert str(f) in message and KEY not in message


@pytest.mark.parametrize("content", ["", "[]", "null", '"text"', "42", "{}", '{"providers": []}'])
def test_5_6_file_without_a_usable_structure_refuses(tmp_path: Path, content: str) -> None:
    f = write_auth(tmp_path / "auth.json", content)
    assert str(f) in refusal({"CAPME_MUSE_AUTH_FILE": str(f)})


@pytest.mark.parametrize(
    "data",
    [
        {"providers": {}},
        {"providers": {"meta": {}}},
        {"providers": {"meta": {"api_key": ""}}},
        {"providers": {"meta": {"api_key": None}}},
        {"providers": {"meta": {"api_key": 12345}}},
        {"providers": {"meta": "a-string"}},
        {"providers": {"other": {"api_key": "x" * 20}}},
    ],
)
def test_5_6_file_without_a_meta_api_key_refuses(tmp_path: Path, data: dict[str, Any]) -> None:
    f = write_auth(tmp_path / "auth.json", data)
    assert str(f) in refusal({"CAPME_MUSE_AUTH_FILE": str(f)})


@pytest.mark.parametrize("mode", [0o640, 0o604, 0o644, 0o660, 0o664, 0o666, 0o740, 0o750])
def test_5_6_file_readable_by_group_or_others_refuses(tmp_path: Path, mode: int) -> None:
    f = good_auth(tmp_path / "auth.json", mode=mode)
    message = refusal({"CAPME_MUSE_AUTH_FILE": str(f)})
    assert str(f) in message


@pytest.mark.parametrize("mode", [0o640, 0o644, 0o666])
def test_5_6_open_mode_refusal_does_not_print_secret_values(tmp_path: Path, mode: int) -> None:
    f = good_auth(tmp_path / "auth.json", mode=mode)
    message = refusal({"CAPME_MUSE_AUTH_FILE": str(f)})
    assert KEY not in message and ACCESS_TOKEN not in message


def test_5_6_missing_key_message_does_not_print_secret_values(tmp_path: Path) -> None:
    f = write_auth(tmp_path / "auth.json", {"access_token": ACCESS_TOKEN, "providers": {"meta": {}}})
    message = refusal({"CAPME_MUSE_AUTH_FILE": str(f)})
    assert ACCESS_TOKEN not in message


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file permissions")
def test_5_6_unreadable_file_refuses_and_names_the_path(tmp_path: Path) -> None:
    f = good_auth(tmp_path / "auth.json", mode=0o000)
    assert str(f) in refusal({"CAPME_MUSE_AUTH_FILE": str(f)})


def test_5_6_a_directory_in_place_of_the_file_refuses(tmp_path: Path) -> None:
    d = tmp_path / "auth.json"
    d.mkdir(mode=0o700)
    assert str(d) in refusal({"CAPME_MUSE_AUTH_FILE": str(d)})


def test_5_6_get_provider_refuses_to_start_without_a_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    missing = tmp_path / "absent.json"
    monkeypatch.setenv("CAPME_MUSE_AUTH_FILE", str(missing))
    with pytest.raises(ConfigError) as info:
        get_provider(make_settings())
    assert str(missing) in str(info.value)


def test_5_6_get_provider_refuses_to_start_with_an_open_auth_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    f = good_auth(tmp_path / "auth.json", mode=0o644)
    monkeypatch.setenv("CAPME_MUSE_AUTH_FILE", str(f))
    with pytest.raises(ConfigError) as info:
        get_provider(make_settings())
    assert str(f) in str(info.value) and KEY not in str(info.value)


def test_5_6_get_provider_refuses_to_start_with_an_unparseable_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    f = write_auth(tmp_path / "auth.json", "not json")
    monkeypatch.setenv("CAPME_MUSE_AUTH_FILE", str(f))
    with pytest.raises(ConfigError):
        get_provider(make_settings())


def test_5_6_the_anthropic_provider_does_not_need_a_muse_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A missing Muse file only matters when the provider is muse."""
    monkeypatch.setenv("CAPME_MUSE_AUTH_FILE", str(tmp_path / "absent.json"))
    s = Settings(
        bearer_token=SecretStr("bearer-" + secrets.token_hex(8)),
        anthropic_api_key=SecretStr("sk-ant-" + secrets.token_hex(12)),
        llm_provider="anthropic",
        llm_model=MODEL,
    )
    get_provider(s)


# ---------------------------------------------------------------------------------------
# Req 5.7: HTTPS base URL only
# ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    ["http://muse.test.invalid", "ftp://muse.test.invalid", "muse.test.invalid", "//muse.test.invalid", "", "ws://x.invalid"],
)
def test_5_7_non_https_base_url_is_refused(url: str) -> None:
    with pytest.raises(ConfigError):
        MuseProvider(SecretStr(KEY), MODEL, base_url=url)


def test_5_7_https_base_url_is_accepted(service: FakeService) -> None:
    provider(base_url="https://muse.test.invalid/v9")


def test_5_7_env_base_url_is_used_when_no_argument_is_given(
    monkeypatch: pytest.MonkeyPatch, service: FakeService
) -> None:
    monkeypatch.setenv("CAPME_MUSE_BASE_URL", "https://from-env.test.invalid/base")
    complete(MuseProvider(SecretStr(KEY), MODEL), request())
    assert service.requests[0].url.host == "from-env.test.invalid"
    assert service.requests[0].url.scheme == "https"


def test_5_7_http_env_base_url_refuses_to_start(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CAPME_MUSE_BASE_URL", "http://insecure.test.invalid")
    with pytest.raises(ConfigError):
        MuseProvider(SecretStr(KEY), MODEL)


def test_5_7_get_provider_refuses_an_http_base_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MODEL_API_KEY", KEY)
    monkeypatch.setenv("CAPME_MUSE_BASE_URL", "http://insecure.test.invalid")
    with pytest.raises(ConfigError):
        get_provider(make_settings())


def test_5_7_all_requests_go_to_the_configured_host(service: FakeService) -> None:
    p = provider(base_url="https://only-here.test.invalid/api")
    complete(p, request())
    collect(p, request())
    assert {r.url.host for r in service.requests} == {"only-here.test.invalid"}
    assert all(r.url.scheme == "https" for r in service.requests)


def test_5_7_sdk_client_is_built_with_the_configured_base_url(service: FakeService) -> None:
    provider(base_url="https://only-here.test.invalid/api")
    assert service.client_kwargs[0]["base_url"] == "https://only-here.test.invalid/api"


def test_5_7_the_default_base_url_is_https() -> None:
    assert muse_base_url({}).startswith("https://")


def test_5_7_empty_env_base_url_falls_back_to_the_https_default() -> None:
    assert muse_base_url({"CAPME_MUSE_BASE_URL": ""}).startswith("https://")


def test_5_7_the_default_base_url_is_the_one_in_the_design() -> None:
    """design.md A19: 'Default CAPME_MUSE_BASE_URL = https://api.meta.ai'."""
    assert muse_base_url({}) == "https://api.meta.ai"


def test_5_7_the_default_base_url_matches_the_configuration_default() -> None:
    from capme.config import MuseSection

    assert muse_base_url({}) == MuseSection().base_url


# ---------------------------------------------------------------------------------------
# Req 5.8: 401 and 403 are not retried; LLM_AUTH_FAILED
# ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("status", [401, 403])
def test_5_8_complete_text_raises_a_non_retryable_auth_error(service: FakeService, status: int) -> None:
    service.responder = lambda body: error_response(status)
    err = raised_by_complete(provider())
    assert err.retryable is False
    assert err.code == "LLM_AUTH_FAILED"


@pytest.mark.parametrize("status", [401, 403])
def test_5_8_stream_raises_a_non_retryable_auth_error(service: FakeService, status: int) -> None:
    service.responder = lambda body: error_response(status)
    err = raised_by_stream(provider())
    assert err.retryable is False
    assert err.code == "LLM_AUTH_FAILED"


@pytest.mark.parametrize("status", [401, 403])
def test_5_8_auth_failure_is_a_single_http_request(service: FakeService, status: int) -> None:
    service.responder = lambda body: error_response(status)
    raised_by_complete(provider())
    assert len(service.requests) == 1


def test_5_8_auth_error_message_does_not_contain_the_key(service: FakeService) -> None:
    service.responder = lambda body: error_response(401, message=f"invalid key {KEY}")
    for err in (raised_by_complete(provider()), raised_by_stream(provider())):
        assert KEY not in str(err)


@pytest.mark.parametrize("status", [401, 403])
def test_5_8_pipeline_does_not_retry_and_sends_llm_auth_failed(service: FakeService, status: int) -> None:
    service.responder = lambda body: error_response(status)
    bridge = run_pipeline(provider())
    assert len(service.requests) == 1
    assert bridge.notice_codes() == ["LLM_AUTH_FAILED"]


def test_5_8_pipeline_does_not_retry_a_stub_provider_error_marked_non_retryable() -> None:
    stub = StubProvider(LLMProviderError("auth", retryable=False, code="LLM_AUTH_FAILED"))
    bridge = run_pipeline(stub)
    assert stub.calls == 1
    assert bridge.notice_codes() == ["LLM_AUTH_FAILED"]


def test_5_8_pipeline_sends_no_other_notice_after_an_auth_failure() -> None:
    bridge = run_pipeline(StubProvider(LLMProviderError("auth", retryable=False, code="LLM_AUTH_FAILED")))
    assert "LLM_UNAVAILABLE" not in bridge.notice_codes()


# ---------------------------------------------------------------------------------------
# Req 5.9: 429 and 5xx count against the retry limit; Retry-After is honoured
# ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504, 529])
def test_5_9_complete_text_raises_a_retryable_error(service: FakeService, status: int) -> None:
    service.responder = lambda body: error_response(status)
    err = raised_by_complete(provider())
    assert err.retryable is True
    assert err.code != "LLM_AUTH_FAILED"


@pytest.mark.parametrize("status", [429, 500, 503])
def test_5_9_stream_raises_a_retryable_error(service: FakeService, status: int) -> None:
    service.responder = lambda body: error_response(status)
    err = raised_by_stream(provider())
    assert err.retryable is True


@pytest.mark.parametrize("status", [429, 503])
def test_5_9_retry_after_seconds_is_carried(service: FakeService, status: int) -> None:
    service.responder = lambda body: error_response(status, headers={"Retry-After": "7"})
    for err in (raised_by_complete(provider()), raised_by_stream(provider())):
        assert err.retry_after is not None and err.retry_after >= 7


def test_5_9_fractional_retry_after_is_carried(service: FakeService) -> None:
    service.responder = lambda body: error_response(429, headers={"Retry-After": "2.5"})
    err = raised_by_complete(provider())
    assert err.retry_after is not None and err.retry_after >= 2.5


def test_5_9_no_retry_after_header_means_no_wait(service: FakeService) -> None:
    service.responder = lambda body: error_response(503)
    assert not raised_by_complete(provider()).retry_after


def test_5_9_garbage_retry_after_does_not_break_the_error_mapping(service: FakeService) -> None:
    service.responder = lambda body: error_response(429, headers={"Retry-After": "soon"})
    err = raised_by_complete(provider())
    assert err.retryable is True and not err.retry_after


def test_5_9_retry_after_as_http_date_is_honoured(service: FakeService) -> None:
    """RFC 9110 allows Retry-After as an HTTP-date; 'the Retry-After value' includes it."""
    when = formatdate(time.time() + 60, usegmt=True)
    service.responder = lambda body: error_response(429, headers={"Retry-After": when})
    err = raised_by_complete(provider())
    assert err.retry_after is not None and 0 < err.retry_after <= 61


def test_5_9_connection_failure_is_a_provider_error(service: FakeService) -> None:
    def boom(body: dict[str, Any]) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    service.responder = boom
    err = raised_by_complete(provider())
    assert err.retryable is True


def test_5_9_error_message_does_not_contain_the_key(service: FakeService) -> None:
    service.responder = lambda body: error_response(500, message=f"upstream echoed {KEY}")
    for err in (raised_by_complete(provider()), raised_by_stream(provider())):
        assert KEY not in str(err)


def test_5_9_pipeline_counts_each_failure_against_the_retry_limit(
    service: FakeService, sleeps: list[float]
) -> None:
    service.responder = lambda body: error_response(503)
    bridge = run_pipeline(provider())
    assert len(service.requests) == pipeline_mod.MAX_RETRIES + 1 == 3
    assert bridge.notice_codes() == ["LLM_UNAVAILABLE"]


def test_5_9_pipeline_retries_a_rate_limit_then_gives_up(service: FakeService, sleeps: list[float]) -> None:
    service.responder = lambda body: error_response(429, headers={"Retry-After": "3"})
    bridge = run_pipeline(provider())
    assert len(service.requests) == 3
    assert bridge.notice_codes() == ["LLM_UNAVAILABLE"]


def test_5_9_pipeline_waits_at_least_retry_after_before_each_retry(
    service: FakeService, sleeps: list[float]
) -> None:
    service.responder = lambda body: error_response(429, headers={"Retry-After": "3"})
    run_pipeline(provider())
    assert len(sleeps) >= 2
    assert all(s >= 3 for s in sleeps)


def test_5_9_pipeline_stub_error_with_retry_after_waits_before_retrying(sleeps: list[float]) -> None:
    stub = StubProvider(LLMProviderError("slow down", retryable=True, retry_after=4.0))
    run_pipeline(stub)
    assert stub.calls == 3
    assert sleeps and all(s >= 4.0 for s in sleeps)


def test_5_9_pipeline_does_not_wait_without_retry_after(sleeps: list[float]) -> None:
    stub = StubProvider(LLMProviderError("boom", retryable=True))
    run_pipeline(stub)
    assert stub.calls == 3
    assert sleeps == []


def test_5_9_pipeline_recovers_when_a_retry_succeeds(service: FakeService, sleeps: list[float]) -> None:
    """After one 503 the next attempt is made (it then fails CSP validation, which is a
    different failure path), so the service sees at least two requests."""
    calls = {"n": 0}

    def responder(body: dict[str, Any]) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return error_response(503)
        return httpx.Response(
            200, content=sse_body(["not a csp"]), headers={"content-type": "text/event-stream"}
        )

    service.responder = responder
    run_pipeline(provider())
    assert len(service.requests) >= 2


# ---------------------------------------------------------------------------------------
# Req 5.10: the key is registered for redaction before any request
# ---------------------------------------------------------------------------------------


def test_5_10_key_is_redacted_after_construction(service: FakeService) -> None:
    provider()
    assert KEY in secret_values_in_use()
    assert KEY not in redact(f"failure talking to host with {KEY}")


def test_5_10_key_is_registered_before_the_first_request(service: FakeService) -> None:
    seen: list[bool] = []
    service.at_request = lambda req: seen.append(KEY in secret_values_in_use())
    p = provider()
    complete(p, request())
    collect(p, request())
    assert seen == [True, True]


def test_5_10_key_is_registered_when_built_through_get_provider(
    monkeypatch: pytest.MonkeyPatch, service: FakeService
) -> None:
    monkeypatch.setenv("MODEL_API_KEY", KEY)
    get_provider(make_settings())
    assert KEY in secret_values_in_use()


def test_5_10_existing_secret_values_are_kept(service: FakeService) -> None:
    existing = "existing-" + secrets.token_hex(8)
    configure_secrets([existing])
    provider()
    assert existing in secret_values_in_use() and KEY in secret_values_in_use()


def test_5_10_building_twice_does_not_duplicate_or_drop_the_key(service: FakeService) -> None:
    provider()
    provider()
    assert secret_values_in_use().count(KEY) == 1


def test_5_10_a_key_from_the_auth_file_is_also_registered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, service: FakeService
) -> None:
    monkeypatch.setenv("CAPME_MUSE_AUTH_FILE", str(good_auth(tmp_path / "auth.json")))
    get_provider(make_settings())
    assert KEY in secret_values_in_use()


# ---------------------------------------------------------------------------------------
# Req 5.11: token counts reported as USAGE
# ---------------------------------------------------------------------------------------


def test_5_11_complete_text_reports_usage(service: FakeService) -> None:
    service.responder = lambda body: httpx.Response(200, json=message_json("ok", 123, 45))
    p = provider()
    complete(p, request())
    assert p.last_usage == (123, 45)


def test_5_11_complete_text_result_carries_the_counts(service: FakeService) -> None:
    service.responder = lambda body: httpx.Response(200, json=message_json("ok", 123, 45))
    result = complete(provider(), request())
    assert result == "ok"
    assert (result.input_tokens, result.output_tokens) == (123, 45)  # type: ignore[attr-defined]


def test_5_11_stream_reports_usage_after_the_last_delta(service: FakeService) -> None:
    service.responder = lambda body: httpx.Response(
        200, content=sse_body(["x", "y"], 321, 54), headers={"content-type": "text/event-stream"}
    )
    p = provider()
    assert collect(p, request()) == ["x", "y"]
    assert p.last_usage == (321, 54)


def test_5_11_usage_is_per_completion(service: FakeService) -> None:
    counts = iter([(10, 1), (20, 2)])

    def responder(body: dict[str, Any]) -> httpx.Response:
        i, o = next(counts)
        return httpx.Response(200, json=message_json("ok", i, o))

    service.responder = responder
    p = provider()
    complete(p, request())
    assert p.last_usage == (10, 1)
    complete(p, request())
    assert p.last_usage == (20, 2)


def test_5_11_usage_includes_output_tokens_for_undelivered_text(service: FakeService) -> None:
    """Design A19: output_tokens includes hidden reasoning tokens; they are still counted."""
    service.responder = lambda body: httpx.Response(200, json=message_json("", 5, 140))
    p = provider()
    complete(p, request())
    assert p.last_usage == (5, 140)


def test_5_11_usage_values_are_integers(service: FakeService) -> None:
    p = provider()
    complete(p, request())
    assert p.last_usage is not None and all(type(n) is int for n in p.last_usage)


# ---------------------------------------------------------------------------------------
# pipeline harness (fakes for the CspPipeline collaborators; no network)
# ---------------------------------------------------------------------------------------


class FakeBridge:
    def __init__(self) -> None:
        self.events: list[tuple[str, Any]] = []

    async def send_csp_ready(self, session_id: Any, csp: Any) -> bool:
        return True

    async def broadcast(self, session_id: Any, type: str, payload: Any) -> None:
        self.events.append((type, payload))

    def connection(self, client_id: Any) -> Any:
        return None

    def notice_codes(self) -> list[str]:
        return [p.code for t, p in self.events if t == "notice"]


class AlwaysCsp:
    def csp_enabled(self, session_id: Any) -> bool:
        return True


class StubProvider:
    """Raises ``error`` from every ``stream`` call and counts the calls."""

    def __init__(self, error: Exception) -> None:
        self.error = error
        self.calls = 0

    async def stream(self, req: Any) -> Any:
        self.calls += 1
        raise self.error
        yield ""  # pragma: no cover  (makes this an async generator)

    async def complete_text(self, req: Any) -> str:
        raise self.error


def run_pipeline(llm: Any) -> FakeBridge:
    bridge = FakeBridge()
    pipe = CspPipeline(
        provider=llm,
        bridge=bridge,
        sessions=AlwaysCsp(),
        sources=object(),  # type: ignore[arg-type]
        enricher=object(),  # type: ignore[arg-type]
        token_timeout_s=5.0,
    )
    asyncio.run(pipe.run_turn(uuid4(), uuid4(), "what is the plan?"))
    return bridge


@pytest.fixture
def sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Record pipeline waits instead of sleeping."""
    recorded: list[float] = []
    real_sleep = asyncio.sleep

    async def fake_sleep(delay: float, *a: Any, **k: Any) -> None:
        recorded.append(delay)
        await real_sleep(0)

    monkeypatch.setattr(pipeline_mod.asyncio, "sleep", fake_sleep)
    return recorded


@pytest.fixture(autouse=True)
def _no_real_sleep_in_pipeline(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> None:
    """Pipeline tests that do not ask for ``sleeps`` must still never really wait."""
    if "sleeps" in request.fixturenames:
        return
    real_sleep = asyncio.sleep

    async def fast_sleep(delay: float, *a: Any, **k: Any) -> None:
        await real_sleep(0)

    monkeypatch.setattr(pipeline_mod.asyncio, "sleep", fast_sleep)
