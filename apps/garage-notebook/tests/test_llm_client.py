"""The model client: settings, cache, caps, timeout and retry. No test here touches the network."""

from __future__ import annotations

import asyncio
import json
import socket
from pathlib import Path
from typing import Any

import pytest
from capme.config import ConfigError
from capme.llm.muse_provider import Completion
from capme.llm.provider import LLMProviderError

from notebook.llm import client as c
from notebook.llm import prompt
from notebook.profiles import registry


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("a test tried to open a network connection")

    monkeypatch.setattr(socket.socket, "connect", refuse)


class FakeProvider:
    """Answers from a script. An exception in the script is raised, anything else is returned."""

    def __init__(self, *script: object) -> None:
        self.script = list(script)
        self.calls = 0

    async def complete_text(self, request: object) -> str:
        self.calls += 1
        step = self.script.pop(0) if self.script else Completion('{"items": []}', 10, 5)
        if isinstance(step, BaseException):
            raise step
        if step == "slow":
            await asyncio.sleep(5)
        assert isinstance(step, str)
        return step


def settings(tmp_path: Path, **changes: Any) -> c.Settings:
    return c.Settings(enabled=True, cache_dir=tmp_path / "cache", timeout_s=0.2, **changes)


def muse(tmp_path: Path, provider: FakeProvider, **changes: Any) -> tuple[c.MuseCompleter, c.CallBudget]:
    s = settings(tmp_path, **changes)
    budget = c.CallBudget(s.max_calls_per_run, s.max_calls_per_session)
    return c.MuseCompleter(s, budget, provider), budget


# ---- settings -------------------------------------------------------------------------------------


def test_the_model_is_off_unless_asked_for() -> None:
    s = c.Settings.from_env({})
    assert (s.enabled, s.replay, s.model) == (False, False, c.DEFAULT_MODEL)
    assert s.max_calls_per_run == 2 and s.cost(100, 100) is None


def test_settings_read_the_environment() -> None:
    s = c.Settings.from_env({
        "NOTEBOOK_LLM": "on", "NOTEBOOK_LLM_MODEL": "m-1", "NOTEBOOK_LLM_REPLAY": "1", "NOTEBOOK_LLM_MAX_CALLS_PER_SESSION": "7",
        "NOTEBOOK_LLM_TIMEOUT": "3.5", "NOTEBOOK_LLM_PRICE_IN": "2", "NOTEBOOK_LLM_PRICE_OUT": "10", "NOTEBOOK_LLM_CACHE_DIR": "/tmp/x",
    })
    assert (s.enabled, s.model, s.replay, s.max_calls_per_session, s.timeout_s) == (True, "m-1", True, 7, 3.5)
    assert s.cost(1_000_000, 500_000) == pytest.approx(7.0)
    assert c.Settings.from_env({"CAPME_LLM_MODEL": "other"}).model == "other"
    assert c.Settings.from_env({"NOTEBOOK_LLM_TIMEOUT": "abc", "NOTEBOOK_LLM_PRICE_IN": "x"}).timeout_s == 20.0


def test_run_sync_works_with_and_without_a_running_loop() -> None:
    async def answer() -> int:
        return 42

    assert c.run_sync(answer) == 42

    async def inside() -> int:
        return c.run_sync(answer)

    assert asyncio.run(inside()) == 42

    async def boom() -> int:
        raise ValueError("x")

    async def inside_boom() -> None:
        c.run_sync(boom)

    with pytest.raises(ValueError):
        asyncio.run(inside_boom())


# ---- the cache -------------------------------------------------------------------------------------


def cached(tmp_path: Path, provider: FakeProvider, version: str = "v1", **changes: Any) -> c.CachedCompleter:
    s = settings(tmp_path, **changes)
    return c.CachedCompleter(c.MuseCompleter(s, c.CallBudget(2, 100), provider), s, version)


def test_a_second_identical_request_is_answered_from_the_cache(tmp_path: Path) -> None:
    provider = FakeProvider(Completion('{"items": []}', 111, 22))
    completer = cached(tmp_path, provider)
    first = asyncio.run(completer.complete("sys", "user"))
    second = asyncio.run(completer.complete("sys", "user"))
    assert provider.calls == 1 and completer.live_calls == 1
    assert (first.cached, second.cached) == (False, True)
    assert (second.input_tokens, second.output_tokens, second.text) == (111, 22, '{"items": []}')
    assert len(list((tmp_path / "cache").glob("*.json"))) == 1


def test_a_changed_prompt_version_model_or_input_is_a_miss(tmp_path: Path) -> None:
    provider = FakeProvider()
    asyncio.run(cached(tmp_path, provider, "v1").complete("sys", "user"))
    asyncio.run(cached(tmp_path, provider, "v2").complete("sys", "user"))
    asyncio.run(cached(tmp_path, provider, "v1", model="other").complete("sys", "user"))
    asyncio.run(cached(tmp_path, provider, "v1").complete("sys", "user two"))
    assert provider.calls == 4


def test_replay_mode_never_calls_the_provider(tmp_path: Path) -> None:
    provider = FakeProvider()
    asyncio.run(cached(tmp_path, provider).complete("sys", "user"))
    replay = c.CachedCompleter(None, settings(tmp_path, replay=True), "v1")
    assert asyncio.run(replay.complete("sys", "user")).cached
    with pytest.raises(c.LLMUnavailable) as raised:
        asyncio.run(replay.complete("sys", "never asked before"))
    assert raised.value.code == "cache_miss" and provider.calls == 1


def test_a_damaged_cache_entry_is_a_miss(tmp_path: Path) -> None:
    provider = FakeProvider()
    completer = cached(tmp_path, provider)
    asyncio.run(completer.complete("sys", "user"))
    (entry,) = (tmp_path / "cache").glob("*.json")
    entry.write_text("{not json", encoding="utf-8")
    assert not asyncio.run(completer.complete("sys", "user")).cached
    assert provider.calls == 2 and json.loads(entry.read_text(encoding="utf-8"))["text"]


def test_the_cache_file_holds_no_system_prompt_and_no_key(tmp_path: Path) -> None:
    asyncio.run(cached(tmp_path, FakeProvider()).complete("SYSTEM-TEXT", "the narration"))
    (entry,) = (tmp_path / "cache").glob("*.json")
    body = entry.read_text(encoding="utf-8")
    assert "SYSTEM-TEXT" not in body and "the narration" in body and "key" not in body.lower()


# ---- Muse: timeout, retry, caps -------------------------------------------------------------------------


def test_a_live_call_returns_text_tokens_and_latency(tmp_path: Path) -> None:
    completer, _ = muse(tmp_path, FakeProvider(Completion("hello", 30, 7)))
    reply = asyncio.run(completer.complete("s", "u"))
    assert (reply.text, reply.input_tokens, reply.output_tokens, reply.cached) == ("hello", 30, 7, False)
    assert reply.latency_s >= 0 and reply.model == c.DEFAULT_MODEL


def test_an_answer_that_used_the_whole_budget_is_refused_and_not_cached(tmp_path: Path) -> None:
    provider = FakeProvider(Completion('{"items": [', 80, 1500))
    s = settings(tmp_path, max_tokens=1500)
    completer = c.CachedCompleter(c.MuseCompleter(s, c.CallBudget(2, 100), provider), s, "v1")
    with pytest.raises(c.LLMUnavailable) as raised:
        asyncio.run(completer.complete("s", "u"))
    assert raised.value.code == "truncated" and provider.calls == 1
    assert not list((tmp_path / "cache").glob("*.json"))


def test_a_timeout_is_retried_once(tmp_path: Path) -> None:
    provider = FakeProvider("slow", Completion("ok", 1, 1))
    completer, _ = muse(tmp_path, provider)
    assert asyncio.run(completer.complete("s", "u")).text == "ok" and provider.calls == 2


def test_two_timeouts_give_up(tmp_path: Path) -> None:
    completer, _ = muse(tmp_path, FakeProvider("slow", "slow"))
    with pytest.raises(c.LLMUnavailable) as raised:
        asyncio.run(completer.complete("s", "u"))
    assert raised.value.code == "timeout"


def test_a_refused_key_is_not_retried(tmp_path: Path) -> None:
    provider = FakeProvider(LLMProviderError("auth", retryable=False))
    completer, _ = muse(tmp_path, provider)
    with pytest.raises(c.LLMUnavailable) as raised:
        asyncio.run(completer.complete("s", "u"))
    assert raised.value.code == "provider_refused" and provider.calls == 1


def test_a_retryable_error_is_retried_once_then_given_up(tmp_path: Path) -> None:
    provider = FakeProvider(LLMProviderError("busy"), LLMProviderError("busy"))
    completer, _ = muse(tmp_path, provider)
    with pytest.raises(c.LLMUnavailable) as raised:
        asyncio.run(completer.complete("s", "u"))
    assert raised.value.code == "provider_error" and provider.calls == 2


def test_the_per_run_cap_stops_the_retry(tmp_path: Path) -> None:
    provider = FakeProvider(LLMProviderError("busy"), Completion("ok", 1, 1))
    completer, _ = muse(tmp_path, provider, max_calls_per_run=1)
    with pytest.raises(c.LLMUnavailable) as raised:
        asyncio.run(completer.complete("s", "u"))
    assert raised.value.code == "run_cap" and provider.calls == 1


def test_the_session_cap_stops_live_calls_but_not_cached_ones(tmp_path: Path) -> None:
    provider = FakeProvider()
    s = settings(tmp_path, max_calls_per_session=1)
    completer = c.CachedCompleter(c.MuseCompleter(s, c.CallBudget(2, 1), provider), s, "v1")
    asyncio.run(completer.complete("s", "first"))
    with pytest.raises(c.LLMUnavailable) as raised:
        asyncio.run(completer.complete("s", "second"))
    assert raised.value.code == "session_cap"
    assert asyncio.run(completer.complete("s", "first")).cached  # a cached answer costs nothing
    assert provider.calls == 1


def test_a_missing_key_is_reported_without_a_network_call(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import capme.llm.muse_provider as mp

    def no_key(*args: Any, **kwargs: Any) -> None:
        raise ConfigError("no Muse API key: MODEL_API_KEY is unset and /nowhere cannot be read")

    monkeypatch.setattr(mp, "load_muse_key", no_key)
    s = settings(tmp_path)
    completer = c.MuseCompleter(s, c.CallBudget(2, 100))
    with pytest.raises(c.LLMUnavailable) as raised:
        asyncio.run(completer.complete("s", "u"))
    assert raised.value.code == "no_key"


def test_make_completer_in_replay_mode_has_no_live_path(tmp_path: Path) -> None:
    completer = c.make_completer(settings(tmp_path, replay=True), "v1")
    with pytest.raises(c.LLMUnavailable):
        asyncio.run(completer.complete("s", "u"))


# ---- the prompt ----------------------------------------------------------------------------------------------


def test_the_system_prompt_lists_every_variable_and_allowed_word() -> None:
    profile = registry.get("joinery")
    text = prompt.system_prompt(profile)
    for variable in profile.variables:
        assert f"- {variable.id} (" in text
        for word in variable.allowed:
            assert word in text
    assert "answer {\"items\": []}" in text and "Do not convert units" in text


def test_the_user_prompt_holds_only_the_given_text() -> None:
    assert prompt.user_prompt(["it came out at 640 grams", "put in a wedged tenon"]) == "Text:\nit came out at 640 grams\nput in a wedged tenon"


@pytest.mark.parametrize("reply", [
    '{"items": [{"kind": "change", "variable": "grit", "new": 120, "quote": "120 grit"}]}',
    '```json\n{"items": [{"kind": "change", "variable": "grit", "new": 120, "quote": "120 grit"}]}\n```',
    'Here you go: {"items": [{"kind": "change", "variable": "grit", "new": 120, "quote": "120 grit"}]} thanks',
])
def test_a_reply_with_the_requested_json_is_read(reply: str) -> None:
    proposal = prompt.parse_reply(reply)
    assert proposal is not None and [i.variable for i in proposal.items] == ["grit"]


@pytest.mark.parametrize("reply", ["", "I cannot help", "{not json}", '{"items": "no"}', '{"items": [{"kind": "x"}]}',
                                   '{"items": [], "extra": 1}', '{"items": [{"kind": "change", "variable": "grit", "new": true, "quote": "q"}]}'])
def test_anything_else_is_not_a_proposal(reply: str) -> None:
    assert prompt.parse_reply(reply) is None


def test_the_prompt_version_is_part_of_the_cache_key() -> None:
    assert c.cache_key("m", "v1", "s", "u") != c.cache_key("m", "v2", "s", "u")
