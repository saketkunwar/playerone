"""Unit tests for OllamaJevClient (task 10.4): requests, warm-up, readiness, digest,
error mapping and the off-hot-path L4 decision log. No Ollama and no sleeps: HTTP goes
through ``httpx.MockTransport`` and the retry delay is an injected fake.

Requirements: 21.7, 21.8, 21.9, 21.11, 21.12, 21.14, 21.18, 21.19 (and 21.13, 21.6).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections.abc import Awaitable, Callable, Iterable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from capme.config import ConfigError, Settings, load_settings
from capme.jev import callsites
from capme.jev.client import (
    SAFE_DEFAULT_MODEL_VERSION,
    JevBoolResult,
    JevChoiceResult,
    JevMalformedResponse,
    JevQuestion,
    JevScoreResult,
    NotReady,
    is_safe_default,
)
from capme.jev.decisionlog import (
    INSERT_DECISION_SQL,
    JevDecisionLog,
    build_decision_record,
    inputs_sha256,
)
from capme.jev.ollama import (
    JevCallError,
    JevWarmUpError,
    OllamaJevClient,
    client_from_settings,
    map_wire_answer,
    parse_keep_alive,
)
from capme.memory.l4 import L4Store
from capme.memory.sqlite import SqlParams

HOST = "http://ollama.test:11434"
DIGEST = "9b5bb969e46c4b776826d6f2d401e22893205693f172653af6254897255025b8"
VERSION = f"tev1@sha256:{DIGEST}"

NOUL = {"type": "noul", "noul": 0.98}
CHOICE = {
    "type": "choice",
    "choice": "STOP",
    "probabilities": {"STOP": 0.97, "OTHER": 0.03},
    "confidence": 0.8,
}
# Shape observed from a real Ollama: fractional score, legend and probabilities as objects.
SCORE = {
    "type": "score",
    "score": 0.9,
    "legend": {"0": "low", "1": "medium", "2": "high"},
    "probabilities": {"0": 0.4, "1": 0.3, "2": 0.3},
    "confidence": 0.005,
}


@pytest.fixture(autouse=True)
def _reset_callsites() -> Iterator[None]:
    callsites.configure(None, "test", environ={})
    yield
    callsites.configure(None, "test", environ={})


class FakeOllama:
    """Scriptable Ollama. ``answers`` maps question name to a wire answer."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.tags: Any = {"models": [{"name": "tev1:latest", "model": "tev1:latest", "digest": DIGEST}]}
        self.tags_status = 200
        self.generate_status = 200
        self.systemone_status = 200
        self.systemone_body: Any = None  # None: build from ``answers``
        self.answers: dict[str, Any] = {}
        self.error: Exception | None = None  # raised for every request
        self.hang: asyncio.Event | None = None  # systemone waits on it

    def paths(self) -> list[str]:
        return [f"{r.method} {r.url.path}" for r in self.requests]

    def json_bodies(self, path: str) -> list[dict[str, Any]]:
        return [json.loads(r.content) for r in self.requests if r.url.path == path]

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        path = request.url.path
        if path == "/api/tags":
            return httpx.Response(self.tags_status, json=self.tags)
        if path == "/api/generate":
            if self.generate_status != 200:
                return httpx.Response(self.generate_status, json={"error": "model not found"})
            return httpx.Response(200, json={"model": "tev1", "done": True, "done_reason": "load"})
        if path == "/v1/systemone":
            if self.hang is not None:
                await self.hang.wait()
            if self.systemone_status != 200:
                return httpx.Response(self.systemone_status, json={"error": "boom"})
            if self.systemone_body is not None:
                body = self.systemone_body
                if isinstance(body, bytes):
                    return httpx.Response(200, content=body)
                return httpx.Response(200, json=body)
            asked = json.loads(request.content)["questions"]
            answers = {
                name: self.answers.get(name, NOUL if q["type"] == "noul" else None)
                for name, q in asked.items()
            }
            return httpx.Response(200, json={"model": "tev1", "answers": answers, "usage": {}})
        return httpx.Response(404, json={"error": "unknown path"})


def make_client(
    fake: FakeOllama,
    *,
    sleep: Callable[[float], Awaitable[None]] | None = None,
    log: JevDecisionLog | None = None,
    keep_alive: str = "30m",
) -> OllamaJevClient:
    http = httpx.AsyncClient(transport=httpx.MockTransport(fake))
    kwargs: dict[str, Any] = {"http_client": http, "decision_log": log}
    if sleep is not None:
        kwargs["sleep"] = sleep
    return OllamaJevClient(HOST, "tev1", keep_alive, **kwargs)


def run(coro: Awaitable[Any]) -> Any:
    async def wrapper() -> Any:
        return await coro

    return asyncio.run(wrapper())


def q_noul(text: str = "Is it?") -> JevQuestion:
    return JevQuestion(type="noul", instructions=text)


def q_choice() -> JevQuestion:
    return JevQuestion(type="choice", instructions="Intent?", criteria={"STOP": "stop", "OTHER": None})


def q_score() -> JevQuestion:
    return JevQuestion(type="score", instructions="Urgency?", criteria=["low", "medium", "high"])


# --- keep-alive ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "seconds"),
    [("30m", 1800.0), ("1h", 3600.0), ("1h30m", 5400.0), ("1800", 1800.0), ("90m", 5400.0)],
)
def test_parse_keep_alive(text: str, seconds: float) -> None:
    assert parse_keep_alive(text) == seconds


@pytest.mark.parametrize("text", ["", "abc", "-1", "0", "5 m", "m30", "30x"])
def test_parse_keep_alive_rejects(text: str) -> None:
    with pytest.raises(ValueError):
        parse_keep_alive(text)


@pytest.mark.parametrize("keep_alive", ["29m", "1799", "5m", "0"])
def test_keep_alive_below_30_minutes_is_rejected(keep_alive: str) -> None:
    """Req 21.12: keep-alive of at least 30 minutes."""
    with pytest.raises(ValueError):
        OllamaJevClient(HOST, keep_alive=keep_alive)


def test_default_keep_alive_is_30_minutes() -> None:
    client = OllamaJevClient(HOST)
    assert (client.model, client.keep_alive) == ("tev1", "30m")


# --- warm-up, readiness, digest (21.11, 21.12, 21.13) ---------------------------------


def test_not_ready_until_warm_up_and_evaluate_sends_nothing() -> None:
    fake = FakeOllama()
    client = make_client(fake)
    assert client.ready is False
    assert client.status() == {"classifier_ready": False, "reason": "warm-up has not run"}
    with pytest.raises(NotReady):
        run(client.evaluate("s", {"q": q_noul()}, timeout_s=1.0))
    assert fake.requests == []  # Req 21.13: not sent


def test_warm_up_sequence_keep_alive_probe_and_digest() -> None:
    fake = FakeOllama()
    client = make_client(fake)
    run(client.warm_up())
    assert fake.paths() == ["GET /api/tags", "POST /api/generate", "POST /v1/systemone"]
    generate = fake.json_bodies("/api/generate")[0]
    assert generate["model"] == "tev1"
    assert generate["keep_alive"] == "30m"  # Req 21.12
    probe = fake.json_bodies("/v1/systemone")[0]
    assert list(probe["questions"].values())[0]["type"] == "noul"
    assert client.ready is True
    assert client.status() == {"classifier_ready": True, "reason": None}
    assert client.not_ready_reason is None
    assert client.last_model_version == VERSION
    assert run(client.model_version()) == VERSION  # Req 21.11


def test_warm_up_runs_once_while_ready() -> None:
    fake = FakeOllama()
    client = make_client(fake)
    run(client.warm_up())
    count = len(fake.requests)
    run(client.warm_up())
    assert len(fake.requests) == count


def test_concurrent_warm_ups_share_one_probe() -> None:
    fake = FakeOllama()
    client = make_client(fake)

    async def go() -> None:
        await asyncio.gather(client.warm_up(), client.warm_up(), client.warm_up())

    asyncio.run(go())
    assert fake.paths().count("POST /v1/systemone") == 1


def test_model_version_fetches_digest_before_warm_up_and_strips_prefix() -> None:
    fake = FakeOllama()
    fake.tags = {"models": [{"name": "other:1", "digest": "x"}, {"name": "tev1", "digest": f"sha256:{DIGEST.upper()}"}]}
    client = make_client(fake)
    assert run(client.model_version()) == VERSION
    assert client.ready is False


@pytest.mark.parametrize(
    ("setup", "reason"),
    [
        (lambda f: setattr(f, "tags", {"models": []}), "model tev1 is not installed"),
        (lambda f: setattr(f, "tags", {"models": [{"name": "tev1:latest"}]}), "model tev1 has no digest"),
        (lambda f: setattr(f, "tags", {"unexpected": 1}), "model tev1 is not installed"),
        (lambda f: setattr(f, "tags_status", 500), "Ollama /api/tags returned HTTP 500"),
        (
            lambda f: setattr(f, "error", httpx.ConnectError("refused")),
            "Ollama is unreachable (ConnectError)",
        ),
        (lambda f: setattr(f, "generate_status", 404), "model tev1 is not installed"),
        (lambda f: setattr(f, "generate_status", 500), "model load returned HTTP 500"),
        (lambda f: setattr(f, "systemone_status", 500), "warm-up probe failed (JevCallError)"),
        (lambda f: setattr(f, "systemone_body", {"answers": {}}), "probe failed (JevMalformedResponse)"),
        (lambda f: setattr(f, "systemone_body", b"not json"), "probe failed (JevMalformedResponse)"),
        (
            lambda f: setattr(f, "systemone_body", {"answers": {"probe": {"type": "noul", "noul": 7}}}),
            "probe failed (JevMalformedResponse)",
        ),
    ],
)
def test_warm_up_failure_leaves_client_not_ready_with_reason(
    setup: Callable[[FakeOllama], None], reason: str
) -> None:
    """Req 21.14: unreachable or tev1 missing -> not ready, with the reason."""
    fake = FakeOllama()
    setup(fake)
    client = make_client(fake)
    with pytest.raises(JevWarmUpError) as info:
        run(client.warm_up())
    assert reason in str(info.value)
    assert client.ready is False
    assert reason in str(client.status()["reason"])
    assert client.status()["classifier_ready"] is False
    with pytest.raises(NotReady):
        run(client.evaluate("s", {"q": q_noul()}, timeout_s=1.0))


def test_failed_warm_up_with_missing_model_does_not_load_or_probe() -> None:
    fake = FakeOllama()
    fake.tags = {"models": []}
    client = make_client(fake)
    with pytest.raises(JevWarmUpError):
        run(client.warm_up())
    assert fake.paths() == ["GET /api/tags"]


def test_start_retries_every_30_seconds_until_warm_up_succeeds() -> None:
    """Req 21.14: the backend starts, reports not ready, retries every 30 s."""
    fake = FakeOllama()
    fake.error = httpx.ConnectError("refused")
    delays: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        delays.append(seconds)
        if len(delays) == 2:
            fake.error = None  # Ollama comes up
        await asyncio.sleep(0)

    client = make_client(fake, sleep=fake_sleep)

    async def go() -> None:
        task = client.start()
        assert client.ready is False  # start returns without waiting
        assert client.start() is task
        await task

    asyncio.run(go())
    assert delays == [30.0, 30.0]
    assert client.ready is True
    assert client.last_model_version == VERSION


def test_aclose_cancels_pending_warm_up_and_is_repeatable() -> None:
    fake = FakeOllama()
    fake.error = httpx.ConnectError("refused")
    gate = asyncio.Event

    async def go() -> None:
        release = gate()

        async def stuck_sleep(_: float) -> None:
            await release.wait()

        client = make_client(fake, sleep=stuck_sleep)
        task = client.start()
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        await client.aclose()
        assert task.done()
        await client.aclose()

    asyncio.run(go())


# --- requests (21.7) ------------------------------------------------------------------


def ready_client(fake: FakeOllama, log: JevDecisionLog | None = None) -> OllamaJevClient:
    client = make_client(fake, log=log)
    run(client.warm_up())
    fake.requests.clear()
    return client


def test_request_body_and_endpoint() -> None:
    fake = FakeOllama()
    fake.answers = {"n": NOUL, "c": CHOICE, "s": SCORE}
    client = ready_client(fake)
    questions = {"n": q_noul(), "c": q_choice(), "s": q_score()}
    run(client.evaluate({"text": "stop"}, questions, timeout_s=1.0))
    assert fake.paths() == ["POST /v1/systemone"]
    assert str(fake.requests[0].url) == f"{HOST}/v1/systemone"
    body = fake.json_bodies("/v1/systemone")[0]
    assert body == {
        "model": "tev1",
        "state": {"text": "stop"},
        "keep_alive": "30m",
        "questions": {
            "n": {"type": "noul", "instructions": "Is it?"},  # no criteria key
            "c": {"type": "choice", "instructions": "Intent?", "criteria": {"STOP": "stop", "OTHER": None}},
            "s": {"type": "score", "instructions": "Urgency?", "criteria": ["low", "medium", "high"]},
        },
    }


def test_string_state_is_sent_as_is() -> None:
    fake = FakeOllama()
    client = ready_client(fake)
    run(client.evaluate("plain text", {"n": q_noul()}, timeout_s=1.0))
    assert fake.json_bodies("/v1/systemone")[0]["state"] == "plain text"


def test_host_trailing_slash_is_ignored() -> None:
    fake = FakeOllama()
    http = httpx.AsyncClient(transport=httpx.MockTransport(fake))
    client = OllamaJevClient(HOST + "/", http_client=http)
    run(client.warm_up())
    assert {r.url.path for r in fake.requests} == {"/api/tags", "/api/generate", "/v1/systemone"}


def test_results_follow_request_order_and_carry_model_version() -> None:
    fake = FakeOllama()
    fake.answers = {"n": NOUL, "c": CHOICE, "s": SCORE}
    client = ready_client(fake)
    questions = {"s": q_score(), "n": q_noul(), "c": q_choice()}
    results = run(client.evaluate("x", questions, timeout_s=1.0))
    assert list(results) == ["s", "n", "c"]  # Req 21.5
    assert all(r.model_version == VERSION for r in results.values())
    assert isinstance(results["n"], JevBoolResult)
    assert results["n"].probability_true == 0.98
    assert results["n"].confidence == pytest.approx(2 * abs(0.98 - 0.5))
    assert isinstance(results["c"], JevChoiceResult)
    assert results["c"].top_choice == "STOP"
    assert isinstance(results["s"], JevScoreResult)
    assert results["s"].value == pytest.approx(0.9 / 2)  # s / (n - 1)
    assert results["s"].level_probabilities == pytest.approx([0.4, 0.3, 0.3])


def test_empty_batch_sends_nothing() -> None:
    fake = FakeOllama()
    client = ready_client(fake)
    assert run(client.evaluate("x", {}, timeout_s=1.0)) == {}
    assert fake.requests == []


# --- wire mapping -----------------------------------------------------------------------


def test_map_wire_answer_accepts_fractional_score_and_dict_forms() -> None:
    result = map_wire_answer(SCORE, VERSION)
    assert isinstance(result, JevScoreResult)
    assert result.value == pytest.approx(0.45)
    # Dict keys are ordered by integer value, not by string order.
    twelve = {
        "type": "score",
        "score": 11.0,
        "legend": {str(i): f"l{i}" for i in range(12)},
        "probabilities": {str(i): (1.0 if i == 11 else 0.0) for i in range(12)},
        "confidence": 1.0,
    }
    mapped = map_wire_answer(twelve, VERSION)
    assert isinstance(mapped, JevScoreResult)
    assert mapped.value == 1.0
    assert mapped.level_probabilities[11] == 1.0


def test_map_wire_answer_list_form_matches_map_answer() -> None:
    answer = {"type": "score", "score": 1, "legend": ["a", "b", "c"], "probabilities": [0.2, 0.5, 0.3], "confidence": 0.1}
    result = map_wire_answer(answer, VERSION)
    assert isinstance(result, JevScoreResult)
    assert result.value == 0.5


@pytest.mark.parametrize(
    "mutation",
    [
        {"score": -0.1},
        {"score": 2.5},
        {"score": True},
        {"score": "1"},
        {"score": float("nan")},
        {"legend": {"0": "a"}, "probabilities": {"0": 1.0}},
        {"legend": {"0": "a", "2": "c"}},
        {"legend": {"x": "a", "y": "b", "z": "c"}},
        {"legend": "abc"},
        {"probabilities": {"0": 0.5, "1": 0.5}},
        {"probabilities": {"0": 0.0, "1": 0.0, "2": 0.0}},
        {"probabilities": {"0": 2.0, "1": 0.0, "2": 0.0}},
        {"probabilities": 3},
        {"confidence": 1.5},
        {"confidence": None},
    ],
)
def test_map_wire_answer_rejects_malformed_scores(mutation: dict[str, Any]) -> None:
    with pytest.raises(JevMalformedResponse):
        map_wire_answer({**SCORE, **mutation}, VERSION)


def test_map_response_delegates_to_wire_mapping() -> None:
    client = OllamaJevClient(HOST)
    assert client.map_response(NOUL, VERSION) == map_wire_answer(NOUL, VERSION)
    with pytest.raises(JevMalformedResponse):
        client.map_response({"type": "mystery"}, VERSION)


# --- failure paths (21.6) -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("setup", "error"),
    [
        (lambda f: setattr(f, "systemone_status", 500), JevCallError),
        (lambda f: setattr(f, "systemone_status", 400), JevCallError),
        (lambda f: setattr(f, "systemone_body", b"<html>"), JevMalformedResponse),
        (lambda f: setattr(f, "systemone_body", [1, 2]), JevMalformedResponse),
        (lambda f: setattr(f, "systemone_body", {"model": "tev1"}), JevMalformedResponse),
        (lambda f: setattr(f, "systemone_body", {"answers": []}), JevMalformedResponse),
        (lambda f: setattr(f, "systemone_body", {"answers": {}}), JevMalformedResponse),
        (lambda f: setattr(f, "systemone_body", {"answers": {"n": "yes"}}), JevMalformedResponse),
        (lambda f: setattr(f, "systemone_body", {"answers": {"n": CHOICE}}), JevMalformedResponse),
        (lambda f: setattr(f, "systemone_body", {"answers": {"n": {"type": "noul", "noul": 1.5}}}), JevMalformedResponse),
        (lambda f: setattr(f, "systemone_body", {"answers": {"n": {"type": "noul", "noul": None}}}), JevMalformedResponse),
        (lambda f: setattr(f, "error", httpx.ReadTimeout("slow")), httpx.ReadTimeout),
        (lambda f: setattr(f, "error", httpx.ReadError("reset")), httpx.ReadError),
    ],
)
def test_evaluate_failures_raise(setup: Callable[[FakeOllama], None], error: type[Exception]) -> None:
    fake = FakeOllama()
    client = ready_client(fake)
    setup(fake)
    with pytest.raises(error):
        run(client.evaluate("x", {"n": q_noul()}, timeout_s=1.0))
    assert client.ready is True  # a bad answer or a timeout does not unload the classifier


def test_evaluate_enforces_total_timeout() -> None:
    fake = FakeOllama()
    client = ready_client(fake)

    async def go() -> None:
        fake.hang = asyncio.Event()  # never set
        await client.evaluate("x", {"n": q_noul()}, timeout_s=0.01)

    with pytest.raises(TimeoutError):
        asyncio.run(go())
    assert client.ready is True


def test_connect_error_and_missing_model_make_the_client_not_ready() -> None:
    fake = FakeOllama()
    client = ready_client(fake)
    fake.error = httpx.ConnectError("refused")
    with pytest.raises(httpx.ConnectError):
        run(client.evaluate("x", {"n": q_noul()}, timeout_s=1.0))
    assert client.ready is False
    assert client.status() == {"classifier_ready": False, "reason": "Ollama is unreachable"}

    fake = FakeOllama()
    client = ready_client(fake)
    fake.systemone_status = 404
    with pytest.raises(JevCallError):
        run(client.evaluate("x", {"n": q_noul()}, timeout_s=1.0))
    assert client.ready is False
    assert "not installed" in str(client.status()["reason"])


def test_lost_ollama_restarts_the_warm_up_loop_when_started() -> None:
    fake = FakeOllama()
    delays: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        delays.append(seconds)
        fake.error = None
        await asyncio.sleep(0)

    client = make_client(fake, sleep=fake_sleep)

    async def go() -> None:
        await client.start()
        assert client.ready
        fake.error = httpx.ConnectError("refused")
        with pytest.raises(httpx.ConnectError):
            await client.evaluate("x", {"n": q_noul()}, timeout_s=1.0)
        assert client.ready is False
        task = client.start()
        await task
        assert client.ready is True

    asyncio.run(go())
    assert delays == [30.0]


# --- through the call-site registry --------------------------------------------------------


def test_registry_gives_safe_defaults_for_every_failure() -> None:
    questions = {"risk_tier": q_choice(), "reversible": q_score()}
    expected = {
        name: callsites.site_definition("mutation_risk").default_for(name) for name in questions
    }
    failures: list[Callable[[FakeOllama], None]] = [
        lambda f: setattr(f, "systemone_status", 500),
        lambda f: setattr(f, "systemone_body", b"nope"),
        lambda f: setattr(f, "error", httpx.ReadTimeout("slow")),
        lambda f: setattr(f, "systemone_body", {"answers": {"risk_tier": CHOICE}}),
    ]
    for setup in failures:
        fake = FakeOllama()
        fake.answers = {"risk_tier": CHOICE, "reversible": SCORE}
        client = ready_client(fake)
        callsites.configure(client, "test", environ={})
        setup(fake)
        result = run(callsites.call("mutation_risk", {}, questions))
        assert result == expected
        assert all(is_safe_default(r) for r in result.values())


def test_registry_default_without_network_when_not_ready() -> None:
    fake = FakeOllama()
    client = make_client(fake)
    callsites.configure(client, "test", environ={})
    result = run(callsites.call("mutation_risk", {}, {"risk_tier": q_choice(), "reversible": q_score()}))
    assert all(is_safe_default(r) for r in result.values())
    assert fake.requests == []


def test_registry_applies_classifier_answers() -> None:
    fake = FakeOllama()
    fake.answers = {"is_semantic_reask": NOUL, "message_stance": CHOICE}
    client = ready_client(fake)
    callsites.configure(client, "test", environ={})
    questions = {"is_semantic_reask": q_noul(), "message_stance": q_choice()}
    result = run(callsites.call("text_affect", "hello", questions))
    assert not any(is_safe_default(r) for r in result.values())
    assert result["is_semantic_reask"].model_version == VERSION


# --- L4 decision log (21.18, 21.19) ----------------------------------------------------------


class MemorySink:
    def __init__(self) -> None:
        self.rows: list[SqlParams] = []
        self.calls = 0
        self.gate: asyncio.Event | None = None
        self.error: Exception | None = None

    async def executemany(self, sql: str, rows: Iterable[SqlParams]) -> None:
        assert sql == INSERT_DECISION_SQL
        self.calls += 1
        if self.gate is not None:
            await self.gate.wait()
        if self.error is not None:
            raise self.error
        self.rows.extend(rows)


def _tick_clock(monkeypatch: pytest.MonkeyPatch, step_s: float = 0.25) -> None:
    now = [0.0]

    def clock() -> float:
        now[0] += step_s
        return now[0]

    monkeypatch.setattr(callsites, "_clock", clock)


def test_decision_is_logged_with_hash_outputs_version_and_latency(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Req 21.18, against a real L4 database."""
    _tick_clock(monkeypatch, 0.25)

    async def go() -> list[tuple[Any, ...]]:
        store = await L4Store.open(tmp_path / "l4.db")
        try:
            log = JevDecisionLog(store)
            fake = FakeOllama()
            fake.answers = {"is_semantic_reask": NOUL, "message_stance": CHOICE}
            client = make_client(fake, log=log)
            await client.warm_up()
            callsites.configure(client, "test", environ={})
            questions = {"is_semantic_reask": q_noul(), "message_stance": q_choice()}
            await callsites.call("text_affect", "hello", questions)
            await client.aclose()  # flushes the log
            return await store.fetchall(
                "SELECT call_site, inputs_sha256, outputs_json, model_version, latency_ms, "
                "safe_default_applied, created_at FROM jev_decisions"
            )
        finally:
            await store.close()

    rows = asyncio.run(go())
    assert len(rows) == 1
    site, digest, outputs, version, latency, defaulted, created = rows[0]
    questions = {"is_semantic_reask": q_noul(), "message_stance": q_choice()}
    assert site == "text_affect"
    assert digest == inputs_sha256("hello", questions)
    assert len(digest) == 64
    assert list(json.loads(outputs)) == ["is_semantic_reask", "message_stance"]
    assert json.loads(outputs)["message_stance"]["top_choice"] == "STOP"
    assert version == VERSION
    assert latency == pytest.approx(250.0)
    assert defaulted == 0
    assert created > 0


def test_failed_call_is_logged_with_safe_default_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    _tick_clock(monkeypatch)
    sink = MemorySink()

    async def go() -> None:
        log = JevDecisionLog(sink)
        fake = FakeOllama()
        client = make_client(fake, log=log)
        await client.warm_up()
        fake.systemone_status = 500
        callsites.configure(client, "test", environ={})
        await callsites.call("text_affect", "hi", {"is_semantic_reask": q_noul()})
        await log.close()

    asyncio.run(go())
    assert len(sink.rows) == 1
    row = sink.rows[0]
    assert isinstance(row, tuple)
    assert row[1] == "text_affect"
    assert row[4] == VERSION  # the digest recorded at warm-up, even for a failed call
    assert row[6] == 1
    assert json.loads(row[3])["is_semantic_reask"]["model_version"] == SAFE_DEFAULT_MODEL_VERSION


def test_call_that_was_not_sent_is_not_logged() -> None:
    sink = MemorySink()

    async def go() -> None:
        log = JevDecisionLog(sink)
        client = make_client(FakeOllama(), log=log)  # never warmed up
        callsites.configure(client, "test", environ={})
        await callsites.call("text_affect", "hi", {"is_semantic_reask": q_noul()})
        callsites.mark_degraded("is_semantic_reask")
        await callsites.call("text_affect", "hi", {"is_semantic_reask": q_noul()})
        await log.close()

    asyncio.run(go())
    assert sink.rows == []


def test_result_is_returned_before_the_log_write_completes() -> None:
    """Req 21.19: the caller does not wait for the L4 write."""
    sink = MemorySink()

    async def go() -> tuple[int, int, int]:
        sink.gate = asyncio.Event()  # the write cannot finish until released
        log = JevDecisionLog(sink)
        fake = FakeOllama()
        client = make_client(fake, log=log)
        await client.warm_up()
        callsites.configure(client, "test", environ={})
        result = await asyncio.wait_for(
            callsites.call("text_affect", "hi", {"is_semantic_reask": q_noul()}), timeout=5
        )
        assert not is_safe_default(result["is_semantic_reask"])
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        before = (sink.calls, len(sink.rows), log.written)
        sink.gate.set()
        assert await log.flush()
        await log.close()
        assert before[1] == 0 and before[2] == 0
        return before[0], len(sink.rows), log.written

    started, rows, written = asyncio.run(go())
    assert started == 1  # the write began, was still blocked, and the call had returned
    assert rows == 1 and written == 1


def test_log_write_failure_is_swallowed_with_a_warning(caplog: pytest.LogCaptureFixture) -> None:
    sink = MemorySink()
    sink.error = RuntimeError("disk full")

    async def go() -> tuple[bool, JevDecisionLog]:
        log = JevDecisionLog(sink)
        fake = FakeOllama()
        client = make_client(fake, log=log)
        await client.warm_up()
        callsites.configure(client, "test", environ={})
        with caplog.at_level(logging.WARNING, logger="capme.jev.decisionlog"):
            result = await callsites.call("text_affect", "hi", {"is_semantic_reask": q_noul()})
            await log.flush()
            ok = not is_safe_default(result["is_semantic_reask"])
            # The writer survives the failure and handles the next entry.
            sink.error = None
            await callsites.call("text_affect", "hi again", {"is_semantic_reask": q_noul()})
            await log.close()
        return ok, log

    ok, log = asyncio.run(go())
    assert ok
    assert log.failed == 1 and log.written == 1
    assert "jev decision log write failed (RuntimeError)" in caplog.text
    assert "disk full" not in caplog.text


def test_full_queue_drops_entries_without_blocking_or_raising() -> None:
    sink = MemorySink()

    async def go() -> tuple[list[bool], JevDecisionLog]:
        sink.gate = asyncio.Event()
        log = JevDecisionLog(sink, max_queue=2, batch_size=1)
        record = build_decision_record(
            call_site="s", state="x", questions={}, results={}, model_version="m",
            latency_ms=1.0, safe_default_applied=False,
        )
        accepted = [log.record(record)]
        await asyncio.sleep(0)  # the writer takes the first entry and blocks in the sink
        accepted += [log.record(record) for _ in range(4)]
        sink.gate.set()
        await log.close()
        return accepted, log

    accepted, log = asyncio.run(go())
    assert accepted == [True, True, True, False, False]
    assert log.dropped == 2
    assert len(sink.rows) == 3


def test_record_without_event_loop_or_after_close_does_not_raise() -> None:
    sink = MemorySink()
    log = JevDecisionLog(sink)
    record = build_decision_record(
        call_site="s", state="x", questions={}, results={}, model_version="m",
        latency_ms=1.0, safe_default_applied=True,
    )
    assert log.record(record) is False  # no running loop

    async def go() -> bool:
        await log.close()
        return log.record(record)

    assert asyncio.run(go()) is False
    assert log.dropped == 2
    assert sink.rows == []


def test_close_flushes_queued_entries_and_is_repeatable() -> None:
    sink = MemorySink()

    async def go() -> None:
        log = JevDecisionLog(sink, batch_size=2)
        record = build_decision_record(
            call_site="s", state="x", questions={}, results={}, model_version="m",
            latency_ms=1.0, safe_default_applied=False,
        )
        for _ in range(5):
            assert log.record(record)
        await log.close()
        await log.close()

    asyncio.run(go())
    assert len(sink.rows) == 5
    assert sink.calls == 3  # batches of 2, 2, 1


def test_record_building_failure_does_not_fail_the_call(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    sink = MemorySink()

    def broken(**_: Any) -> Any:
        raise ValueError("cannot serialise")

    monkeypatch.setattr(callsites, "build_decision_record", broken)

    async def go() -> bool:
        log = JevDecisionLog(sink)
        fake = FakeOllama()
        client = make_client(fake, log=log)
        await client.warm_up()
        callsites.configure(client, "test", environ={})
        with caplog.at_level(logging.WARNING, logger="capme.jev.callsites"):
            result = await callsites.call("text_affect", "hi", {"is_semantic_reask": q_noul()})
        await log.close()
        return not is_safe_default(result["is_semantic_reask"])

    assert asyncio.run(go())
    assert sink.rows == []
    assert "jev decision log entry not queued: ValueError" in caplog.text


def test_input_hash_is_stable_and_sensitive() -> None:
    a = {"n": q_noul("a")}
    assert inputs_sha256({"x": 1, "y": 2}, a) == inputs_sha256({"y": 2, "x": 1}, a)
    assert inputs_sha256("s", a) != inputs_sha256("t", a)
    assert inputs_sha256("s", a) != inputs_sha256("s", {"n": q_noul("b")})
    expected = hashlib.sha256(
        json.dumps(
            {"state": "s", "questions": {"n": {"type": "noul", "instructions": "a", "criteria": None}}},
            sort_keys=True, separators=(",", ":"),
        ).encode()
    ).hexdigest()
    assert inputs_sha256("s", a) == expected


def test_decision_log_rejects_bad_sizes() -> None:
    with pytest.raises(ValueError):
        JevDecisionLog(MemorySink(), max_queue=0)
    with pytest.raises(ValueError):
        JevDecisionLog(MemorySink(), batch_size=0)


def test_configure_picks_up_the_clients_decision_log() -> None:
    sink = MemorySink()
    log = JevDecisionLog(sink)
    client = make_client(FakeOllama(), log=log)
    callsites.configure(client, "test", environ={})
    assert callsites._runtime.decision_log is log
    other = JevDecisionLog(sink)
    callsites.configure(client, "test", environ={}, decision_log=other)
    assert callsites._runtime.decision_log is other


# --- environment (21.7, 21.8, 21.9) ----------------------------------------------------------

BASE_ENV = {"CAPME_BEARER_TOKEN": "t" * 40, "CAPME_SECRETS_FILE": "/nonexistent/secrets.env"}


def _settings(**env: str) -> Settings:
    return load_settings({**BASE_ENV, **env}, check_git=False)


@pytest.mark.parametrize("env_name", ["dev", "test"])
def test_dev_and_test_always_use_tev1_at_ollama_host(env_name: str) -> None:
    settings = _settings(CAPME_ENV=env_name, OLLAMA_HOST="http://gpu-box:11434")
    client = client_from_settings(settings, jev_model="other-model")
    assert (client.host, client.model, client.keep_alive) == ("http://gpu-box:11434", "tev1", "30m")


@pytest.mark.parametrize("env_name", ["dev", "test"])
@pytest.mark.parametrize("extra", [{"JEV_PROVIDER": "openai"}, {"JEV_API_KEY": "k" * 20}])
def test_hosted_provider_in_dev_and_test_refuses_to_start(env_name: str, extra: dict[str, str]) -> None:
    """Req 21.8 is enforced by load_settings; the client factory is never reached."""
    with pytest.raises(ConfigError, match="hosted Jev provider configured in dev/test"):
        _settings(CAPME_ENV=env_name, **extra)


def test_ollama_provider_is_allowed_in_dev() -> None:
    assert _settings(CAPME_ENV="dev", JEV_PROVIDER="ollama").jev_provider == "ollama"


def test_prod_defaults_to_ollama_tev1_and_honours_jev_model() -> None:
    settings = _settings(CAPME_ENV="prod")
    assert client_from_settings(settings).model == "tev1"
    assert client_from_settings(settings, jev_model="tev2").model == "tev2"
    explicit = _settings(CAPME_ENV="prod", JEV_PROVIDER="ollama")
    assert client_from_settings(explicit, jev_model="tev2").model == "tev2"


def test_prod_hosted_provider_is_refused_until_a_hosted_client_exists() -> None:
    settings = _settings(CAPME_ENV="prod", JEV_PROVIDER="openai", JEV_API_KEY="k" * 20)
    with pytest.raises(ConfigError):
        client_from_settings(settings)
