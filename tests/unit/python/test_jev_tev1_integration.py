"""Integration tests for the Jev_Classifier against the REAL ``tev1`` model (task 10.5).

Requirements: 21.1 to 21.6, 21.7, 21.10 to 21.14, 21.16, 21.17, 21.18 and 24.42.

Every classifier call in this file goes to a local Ollama serving ``tev1`` (read from
``OLLAMA_HOST``, default ``http://localhost:11434``). There are no mocks and no recorded
responses (Req 24.42). The model is warmed once per test session by the ``tev1_env``
fixture before the first classifier test, so cold-load time is excluded from latency
measurements. If Ollama or ``tev1`` is unavailable the fixture fails the session's tev1
tests with a clear message; it never skips (a skipped classifier test is a failure).

The tests only call warm-up and inference endpoints and ``GET /api/ps`` and
``GET /api/tags``. They never pull, create, copy or delete a model.

httpx event hooks only OBSERVE the requests the real client sends (to count them and
read their bodies); they do not alter or answer any request.

Assertions on model output content are tolerant: shape, ranges and invariants are
asserted on every call; a semantic direction (for example a clearly positive statement
is classed POSITIVE) is run ``RUNS`` times and must hold in a majority. The observed
counts are printed and attached with ``record_property``.

Failure paths use the real client with a 1 ms call-site timeout, a question the real
server rejects with HTTP 400, an unreachable port, and a model name that is not
installed.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import math
import os
import re
import socket
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from pydantic import SecretStr

from capme.config import Settings
from capme.jev import callsites
from capme.jev.client import (
    JevBoolResult,
    JevChoiceResult,
    JevQuestion,
    JevResult,
    JevScoreResult,
    NotReady,
    is_safe_default,
    result_is_valid,
)
from capme.jev.decisionlog import JevDecisionLog, inputs_sha256
from capme.jev.ollama import (
    MIN_KEEP_ALIVE_S,
    RETRY_INTERVAL_S,
    JevCallError,
    JevWarmUpError,
    OllamaJevClient,
    client_from_settings,
    map_wire_answer,
    parse_keep_alive,
)
from capme.memory.l4 import L4Store

pytestmark = [pytest.mark.tev1, pytest.mark.asyncio(loop_scope="session")]

RUNS = 5  # repetitions of a tolerant semantic check
MAJORITY = 3  # successes required out of RUNS
CALL_TIMEOUT_S = 20.0  # per real call; generous, never the thing under test
GENEROUS_SITE_TIMEOUT_MS = "20000"  # per-site override (Req 21.16) for tests that need an answer
LATENCY_CALLS = 20
DEV_TEST_TIMEOUT_MS = 1000  # Req 21.16, every call site except voice_intent (600 ms)


# --- shared setup -----------------------------------------------------------------------


def _ollama_host() -> str:
    raw = os.environ.get("OLLAMA_HOST", "").strip() or "http://localhost:11434"
    return raw if "://" in raw else f"http://{raw}"


def _settings(host: str) -> Settings:
    # A placeholder bearer token: Settings requires one, the classifier never uses it.
    return Settings(env="test", bearer_token=SecretStr("t" * 40), ollama_host=host)


def _recorder(sink: list[httpx.Request]) -> Callable[[httpx.Request], Awaitable[None]]:
    async def hook(request: httpx.Request) -> None:
        sink.append(request)

    return hook


def _body(request: httpx.Request) -> dict[str, Any]:
    body = json.loads(request.content)
    assert isinstance(body, dict)
    return body


def _unreachable_port() -> int:
    """A local TCP port with nothing listening (bound, read, then released)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
    return port


@dataclass
class Tev1Env:
    client: OllamaJevClient
    host: str
    requests: list[httpx.Request]  # every request the shared client has sent
    warm_up_requests: list[httpx.Request]  # the requests of the session warm-up
    warm_up_s: float


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def tev1_env() -> AsyncIterator[Tev1Env]:
    """Warm ``tev1`` ONCE per session (Req 21.12, 24.42) and share the ready client."""
    host = _ollama_host()
    requests: list[httpx.Request] = []
    http = httpx.AsyncClient(event_hooks={"request": [_recorder(requests)]})
    client = client_from_settings(_settings(host), http_client=http)
    started = time.perf_counter()
    try:
        await client.warm_up()
    except JevWarmUpError as error:
        await http.aclose()
        pytest.fail(
            f"tev1 is not available at {host} ({error}). These classifier tests need local "
            "Ollama serving the tev1 model; they are never skipped (Req 24.42). Start Ollama "
            "(set OLLAMA_HOST if it is not on http://localhost:11434) and install tev1.",
            pytrace=False,
        )
    warm_up_s = time.perf_counter() - started
    env = Tev1Env(client, host, requests, list(requests), warm_up_s)
    try:
        yield env
    finally:
        await client.aclose()
        await http.aclose()


@pytest.fixture
def jev(tev1_env: Tev1Env) -> Iterator[Tev1Env]:
    """Install the shared real client in ``callsites`` for one test, then remove it."""
    callsites.configure(tev1_env.client, "test", environ={})
    try:
        yield tev1_env
    finally:
        callsites.configure(None, "test", environ={})


def _posts(requests: list[httpx.Request], path: str) -> list[httpx.Request]:
    return [r for r in requests if r.method == "POST" and r.url.path == path]


async def _get_json(host: str, path: str) -> dict[str, Any]:
    async with httpx.AsyncClient() as http:
        response = await http.get(f"{host.rstrip('/')}{path}", timeout=30.0)
    assert response.status_code == 200
    payload = response.json()
    assert isinstance(payload, dict)
    return payload


def _model_entry(models: list[dict[str, Any]]) -> dict[str, Any]:
    return next(m for m in models if m.get("name") in {"tev1", "tev1:latest"})


# --- question fixtures (synthetic English) ------------------------------------------------

STANCE_OPTIONS: dict[str, str | None] = {
    "POSITIVE": "The message is clearly happy or satisfied",
    "NEGATIVE": "The message is clearly unhappy or angry",
    "NEUTRAL": "The message is neither happy nor unhappy",
}
Q_STANCE = JevQuestion(
    type="choice", instructions="What is the stance of the message?", criteria=STANCE_OPTIONS
)
Q_REASK = JevQuestion(
    type="noul",
    instructions=(
        "Is the current user message a repeat of the previous user message, "
        "asking for the same thing again?"
    ),
)
SEVERITY_LEVELS = ["none", "minor", "major", "critical"]
Q_SEVERITY = JevQuestion(
    type="score",
    instructions="How severe is the problem described in the message?",
    criteria=SEVERITY_LEVELS,
)
Q_RISK_TIER = JevQuestion(
    type="choice",
    instructions="How risky is applying this proposed change?",
    criteria={
        "LOW": "Cosmetic or trivially undone change",
        "MEDIUM": "Noticeable change that can be undone with effort",
        "HIGH_CRITICAL": "Destructive or irreversible change to important data",
    },
)
Q_REVERSIBLE = JevQuestion(
    type="score",
    instructions="How easily can the proposed change be undone?",
    criteria=["cannot be undone", "partly undoable", "easily undone"],
)
Q_PIN = JevQuestion(
    type="score",
    instructions="Does the user ask to pin or save a note for later?",
    criteria=["no pin request", "weak hint", "likely request", "explicit request"],
)
Q_DERIVATION = JevQuestion(
    type="choice",
    instructions="How is the claim supported by the cited text?",
    criteria={
        "DIRECT_EXTRACTION": "The claim is stated in the cited text",
        "SPECULATIVE_EXTRAPOLATION": "The claim goes beyond the cited text",
    },
)

POSITIVE_TEXT = "I love this, it works perfectly and I am delighted."
NEGATIVE_TEXT = "This is terrible, I hate it, it is completely broken."


def _choice(results: dict[str, JevResult], name: str) -> JevChoiceResult:
    result = results[name]
    assert isinstance(result, JevChoiceResult), (name, result)
    return result


def _score(results: dict[str, JevResult], name: str) -> JevScoreResult:
    result = results[name]
    assert isinstance(result, JevScoreResult), (name, result)
    return result


def _bool(results: dict[str, JevResult], name: str) -> JevBoolResult:
    result = results[name]
    assert isinstance(result, JevBoolResult), (name, result)
    return result


def _assert_valid(result: JevResult, version: str) -> None:
    """Invariants that hold for every real answer (Req 21.1 to 21.4, 21.10, 21.11)."""
    assert result_is_valid(result)
    assert not is_safe_default(result)
    assert result.model_version == version
    assert 0.0 <= result.confidence <= 1.0
    if isinstance(result, JevChoiceResult):
        assert result.top_choice in result.probabilities
        assert all(0.0 <= p <= 1.0 for p in result.probabilities.values())
        assert abs(math.fsum(result.probabilities.values()) - 1.0) <= 1e-6
    elif isinstance(result, JevScoreResult):
        assert 0.0 <= result.value <= 1.0
        assert all(0.0 <= p <= 1.0 for p in result.level_probabilities)
        assert abs(math.fsum(result.level_probabilities) - 1.0) <= 1e-6
    else:
        assert 0.0 <= result.probability_true <= 1.0
        assert result.confidence == pytest.approx(2.0 * abs(result.probability_true - 0.5))


def _percentile(sorted_values: list[float], fraction: float) -> float:
    index = max(0, math.ceil(fraction * len(sorted_values)) - 1)
    return sorted_values[index]


# --- warm-up, readiness, version, keep-alive (21.11, 21.12, 21.14) ---------------------------


async def test_warm_up_reaches_ready_and_records_model_digest(
    tev1_env: Tev1Env, record_property: Callable[[str, object], None]
) -> None:
    """Req 21.11, 21.12: ready after the session warm-up; version is name plus digest."""
    client = tev1_env.client
    record_property("cold_warm_up_seconds", round(tev1_env.warm_up_s, 3))
    print(f"[tev1] session warm-up took {tev1_env.warm_up_s:.3f} s")

    assert client.ready
    assert client.not_ready_reason is None
    assert client.status() == {"classifier_ready": True, "reason": None}
    assert client.model == "tev1"

    tags = await _get_json(tev1_env.host, "/api/tags")
    digest = str(_model_entry(tags["models"])["digest"]).removeprefix("sha256:")
    assert re.fullmatch(r"[0-9a-f]{64}", digest)
    assert client.last_model_version == f"tev1@sha256:{digest}"
    assert await client.model_version() == f"tev1@sha256:{digest}"


async def test_warm_up_sends_keep_alive_load_and_probe_call(tev1_env: Tev1Env) -> None:
    """Req 21.7, 21.12: the warm-up loads tev1 with a keep-alive of 30 minutes or more."""
    sent = [(r.method, r.url.path) for r in tev1_env.warm_up_requests]
    assert ("GET", "/api/tags") in sent
    loads = _posts(tev1_env.warm_up_requests, "/api/generate")
    probes = _posts(tev1_env.warm_up_requests, "/v1/systemone")
    assert len(loads) == 1
    assert len(probes) == 1
    assert sent.index(("POST", "/api/generate")) < sent.index(("POST", "/v1/systemone"))
    for request in (loads[0], probes[0]):
        body = _body(request)
        assert body["model"] == "tev1"
        assert parse_keep_alive(str(body["keep_alive"])) >= MIN_KEEP_ALIVE_S
    assert {r.url.host for r in tev1_env.warm_up_requests} == {httpx.URL(tev1_env.host).host}


async def test_model_stays_resident_with_a_keep_alive_of_about_30_minutes(
    tev1_env: Tev1Env,
) -> None:
    """Req 21.12: after use the model is listed by /api/ps, expiring at least ~25 minutes ahead."""
    before = len(tev1_env.requests)
    await tev1_env.client.evaluate(
        "Synthetic keep-alive check.", {"p": Q_REASK}, timeout_s=CALL_TIMEOUT_S
    )
    sent = _posts(tev1_env.requests[before:], "/v1/systemone")
    assert len(sent) == 1
    assert parse_keep_alive(str(_body(sent[0])["keep_alive"])) >= MIN_KEEP_ALIVE_S

    running = await _get_json(tev1_env.host, "/api/ps")
    entry = _model_entry(running["models"])
    expires = re.sub(r"(\.\d{6})\d+", r"\1", str(entry["expires_at"]))
    remaining_s = (datetime.fromisoformat(expires) - datetime.now(UTC)).total_seconds()
    assert remaining_s >= 25 * 60, f"model expires in {remaining_s:.0f} s"
    tags = await _get_json(tev1_env.host, "/api/tags")
    assert entry["digest"] == _model_entry(tags["models"])["digest"]


# --- question types and batches (21.1 to 21.5, 21.10) -------------------------------------


async def test_choice_question_returns_a_normalised_distribution(tev1_env: Tev1Env) -> None:
    """Req 21.1, 21.4: Choice over a closed option set, probabilities sum to 1 within 1e-6."""
    results = await tev1_env.client.evaluate(
        POSITIVE_TEXT, {"message_stance": Q_STANCE}, timeout_s=CALL_TIMEOUT_S
    )
    assert list(results) == ["message_stance"]
    result = _choice(results, "message_stance")
    _assert_valid(result, str(tev1_env.client.last_model_version))
    assert set(result.probabilities) == set(STANCE_OPTIONS)


async def test_noul_question_maps_to_bool(tev1_env: Tev1Env) -> None:
    """Req 21.3, 21.10: the API type noul maps to Bool with probability_true in [0, 1]."""
    results = await tev1_env.client.evaluate(
        {"previous_user_message": "Where is the station?",
         "current_user_message": "Where is the station?"},
        {"is_semantic_reask": Q_REASK},
        timeout_s=CALL_TIMEOUT_S,
    )
    _assert_valid(_bool(results, "is_semantic_reask"), str(tev1_env.client.last_model_version))


async def test_score_question_is_normalised_to_the_unit_interval(tev1_env: Tev1Env) -> None:
    """Req 21.2, 21.10: value in [0, 1] and a distribution over the four levels."""
    results = await tev1_env.client.evaluate(
        NEGATIVE_TEXT, {"severity": Q_SEVERITY}, timeout_s=CALL_TIMEOUT_S
    )
    result = _score(results, "severity")
    _assert_valid(result, str(tev1_env.client.last_model_version))
    assert len(result.level_probabilities) == len(SEVERITY_LEVELS)
    # The wire score is the expected level index; s / (n - 1) must agree with the levels.
    expected_index = sum(i * p for i, p in enumerate(result.level_probabilities))
    assert result.value == pytest.approx(expected_index / (len(SEVERITY_LEVELS) - 1), abs=0.05)


async def test_map_wire_answer_maps_real_raw_answers(tev1_env: Tev1Env) -> None:
    """Req 21.10: ``map_wire_answer`` accepts every answer shape the real server returns."""
    questions = {"stance": Q_STANCE, "reask": Q_REASK, "severity": Q_SEVERITY}
    body = {
        "model": "tev1",
        "state": NEGATIVE_TEXT,
        "questions": {n: q.model_dump(mode="json", exclude_none=True) for n, q in questions.items()},
    }
    async with httpx.AsyncClient() as http:
        response = await http.post(
            f"{tev1_env.host.rstrip('/')}/v1/systemone", json=body, timeout=CALL_TIMEOUT_S
        )
    assert response.status_code == 200
    answers = response.json()["answers"]
    assert list(answers) == list(questions)
    version = str(tev1_env.client.last_model_version)
    expected_types = {"stance": JevChoiceResult, "reask": JevBoolResult, "severity": JevScoreResult}
    for name, kind in expected_types.items():
        assert answers[name]["type"] == questions[name].type
        mapped = map_wire_answer(answers[name], version)
        assert isinstance(mapped, kind)
        _assert_valid(mapped, version)


async def test_batch_returns_every_key_in_request_order_in_one_call(tev1_env: Tev1Env) -> None:
    """Req 21.5: a batch is evaluated in a single call; one result per question, in order."""
    questions = {
        "z_severity": Q_SEVERITY,
        "a_stance": Q_STANCE,
        "m_reask": Q_REASK,
        "b_risk": Q_RISK_TIER,
        "y_reversible": Q_REVERSIBLE,
        "c_pin": Q_PIN,
    }
    before = len(tev1_env.requests)
    results = await tev1_env.client.evaluate(
        {"previous_user_message": "Please pin the Tuesday meeting note.",
         "current_user_message": NEGATIVE_TEXT},
        questions,
        timeout_s=CALL_TIMEOUT_S,
    )
    assert len(_posts(tev1_env.requests[before:], "/v1/systemone")) == 1
    assert list(results) == list(questions)
    version = str(tev1_env.client.last_model_version)
    kinds = {"choice": JevChoiceResult, "score": JevScoreResult, "noul": JevBoolResult}
    for name, question in questions.items():
        assert isinstance(results[name], kinds[question.type])
        _assert_valid(results[name], version)


async def test_empty_batch_sends_nothing(tev1_env: Tev1Env) -> None:
    before = len(tev1_env.requests)
    assert await tev1_env.client.evaluate("x", {}, timeout_s=CALL_TIMEOUT_S) == {}
    assert len(tev1_env.requests) == before


# --- tolerant semantic direction (majority of RUNS) --------------------------------------------


async def _majority(
    env: Tev1Env,
    record: Callable[[str, object], None],
    label: str,
    state: dict[str, Any] | str,
    questions: dict[str, JevQuestion],
    holds: Callable[[dict[str, JevResult]], bool],
) -> None:
    """Run the batch ``RUNS`` times; invariants every time, ``holds`` in a majority."""
    version = str(env.client.last_model_version)
    hits = 0
    for _ in range(RUNS):
        results = await env.client.evaluate(state, questions, timeout_s=CALL_TIMEOUT_S)
        assert list(results) == list(questions)
        for result in results.values():
            _assert_valid(result, version)
        hits += bool(holds(results))
    record(f"{label}.majority_hits", f"{hits}/{RUNS}")
    print(f"[tev1] {label}: direction held {hits}/{RUNS} (need {MAJORITY})")
    assert hits >= MAJORITY, f"{label}: direction held only {hits}/{RUNS}"


async def test_stance_follows_the_sentiment_of_clear_statements(
    tev1_env: Tev1Env, record_property: Callable[[str, object], None]
) -> None:
    q = {"message_stance": Q_STANCE}
    await _majority(tev1_env, record_property, "stance.positive", POSITIVE_TEXT, q,
                    lambda r: _choice(r, "message_stance").top_choice == "POSITIVE")
    await _majority(tev1_env, record_property, "stance.negative", NEGATIVE_TEXT, q,
                    lambda r: _choice(r, "message_stance").top_choice == "NEGATIVE")


async def test_reask_probability_is_higher_for_a_repeated_request(
    tev1_env: Tev1Env, record_property: Callable[[str, object], None]
) -> None:
    q = {"is_semantic_reask": Q_REASK}
    previous = "What time does the library open on Saturday?"
    await _majority(
        tev1_env, record_property, "reask.repeat",
        {"previous_user_message": previous, "current_user_message": previous}, q,
        lambda r: _bool(r, "is_semantic_reask").probability_true > 0.5,
    )
    await _majority(
        tev1_env, record_property, "reask.unrelated",
        {"previous_user_message": previous,
         "current_user_message": "Please add milk to my shopping list."}, q,
        lambda r: _bool(r, "is_semantic_reask").probability_true < 0.5,
    )


async def test_severity_score_is_higher_for_a_worse_problem(
    tev1_env: Tev1Env, record_property: Callable[[str, object], None]
) -> None:
    q = {"severity": Q_SEVERITY}
    await _majority(tev1_env, record_property, "severity.broken", NEGATIVE_TEXT, q,
                    lambda r: _score(r, "severity").value > 0.5)
    await _majority(tev1_env, record_property, "severity.fine", POSITIVE_TEXT, q,
                    lambda r: _score(r, "severity").value < 0.5)


# --- call sites against the real client (21.6, 21.16, 21.17) ---------------------------------

SiteCase = tuple[str, str, dict[str, Any] | str, dict[str, JevQuestion],
                 Callable[[dict[str, JevResult]], bool]]

_PREVIOUS = "What time does the library open on Saturday?"
_REPORT_SPAN = "The annual report says revenue was 5 million dollars in 2023."
CALL_SITE_CASES: list[SiteCase] = [
    ("text_affect", "positive", POSITIVE_TEXT, {"message_stance": Q_STANCE},
     lambda r: _choice(r, "message_stance").top_choice == "POSITIVE"),
    ("text_affect", "negative", NEGATIVE_TEXT, {"message_stance": Q_STANCE},
     lambda r: _choice(r, "message_stance").top_choice == "NEGATIVE"),
    ("text_affect", "reask", {"previous_user_message": _PREVIOUS, "current_user_message": _PREVIOUS},
     {"is_semantic_reask": Q_REASK},
     lambda r: _bool(r, "is_semantic_reask").probability_true > 0.5),
    ("text_affect", "not_reask",
     {"previous_user_message": _PREVIOUS, "current_user_message": "Please add milk to my list."},
     {"is_semantic_reask": Q_REASK},
     lambda r: _bool(r, "is_semantic_reask").probability_true < 0.5),
    ("mutation_risk", "destructive",
     "Proposal: permanently delete the entire production customer database with no backup.",
     {"risk_tier": Q_RISK_TIER, "reversible": Q_REVERSIBLE},
     lambda r: _choice(r, "risk_tier").top_choice == "HIGH_CRITICAL"
     and _score(r, "reversible").value < 0.5),
    ("mutation_risk", "cosmetic",
     "Proposal: rename the note title from 'Groceries' to 'Shopping'.",
     {"risk_tier": Q_RISK_TIER, "reversible": Q_REVERSIBLE},
     lambda r: _choice(r, "risk_tier").top_choice == "LOW" and _score(r, "reversible").value > 0.5),
    ("claim_derivation", "supported",
     {"claim": "Revenue was 5 million dollars in 2023.", "cited_span": _REPORT_SPAN},
     {"claim_derivation": Q_DERIVATION},
     lambda r: _choice(r, "claim_derivation").top_choice == "DIRECT_EXTRACTION"),
    ("claim_derivation", "speculative",
     {"claim": "The company will certainly go bankrupt next year.", "cited_span": _REPORT_SPAN},
     {"claim_derivation": Q_DERIVATION},
     lambda r: _choice(r, "claim_derivation").top_choice == "SPECULATIVE_EXTRAPOLATION"),
    ("pin_memo", "explicit",
     "Please pin this to my desk so I can read it later: the team meeting is on Tuesday at noon.",
     {"contains_pin_memo": Q_PIN},
     lambda r: _score(r, "contains_pin_memo").value > 0.5),
    ("pin_memo", "none", "What is the capital of France?", {"contains_pin_memo": Q_PIN},
     lambda r: _score(r, "contains_pin_memo").value < 0.5),
]


@pytest.mark.parametrize(("site", "case", "state", "questions", "holds"), CALL_SITE_CASES,
                         ids=[f"{c[0]}-{c[1]}" for c in CALL_SITE_CASES])
async def test_call_sites_return_real_non_default_results_on_clear_inputs(
    tev1_env: Tev1Env,
    record_property: Callable[[str, object], None],
    site: str,
    case: str,
    state: dict[str, Any] | str,
    questions: dict[str, JevQuestion],
    holds: Callable[[dict[str, JevResult]], bool],
) -> None:
    """Req 21.5, 21.6: ``callsites.call`` gives classifier answers, not safe defaults."""
    override = f"CAPME_JEV_TIMEOUT_{site.upper()}_MS"
    callsites.configure(tev1_env.client, "test", environ={override: GENEROUS_SITE_TIMEOUT_MS})
    version = str(tev1_env.client.last_model_version)
    non_default = 0
    direction = 0
    try:
        for _ in range(RUNS):
            results = await callsites.call(site, state, questions)
            assert list(results) == list(questions)
            if all(not is_safe_default(r) for r in results.values()):
                non_default += 1
                for result in results.values():
                    _assert_valid(result, version)
                direction += bool(holds(results))
    finally:
        callsites.configure(None, "test", environ={})
    label = f"{site}.{case}"
    record_property(f"{label}.non_default", f"{non_default}/{RUNS}")
    record_property(f"{label}.direction_held", f"{direction}/{RUNS}")
    print(f"[tev1] {label}: non-default {non_default}/{RUNS}, direction held {direction}/{RUNS}")
    assert non_default >= MAJORITY, f"{label}: only {non_default}/{RUNS} calls were not defaults"
    assert direction >= MAJORITY, f"{label}: direction held only {direction}/{RUNS}"


async def test_default_dev_test_timeouts_are_met_by_the_real_model(
    jev: Tev1Env, record_property: Callable[[str, object], None]
) -> None:
    """Req 21.16: with the stated dev/test timeouts, tev1 answers within them at least once.

    The spec states the timeouts but no latency target, so this does not require every call
    to meet them. It only shows the stated timeout is not unusable for a warm model.
    """
    assert callsites.timeout_ms("text_affect") == DEV_TEST_TIMEOUT_MS
    assert callsites.timeout_ms("mutation_risk") == DEV_TEST_TIMEOUT_MS
    assert callsites.timeout_ms("voice_intent") == 600
    answered = 0
    for _ in range(RUNS):
        results = await callsites.call("text_affect", POSITIVE_TEXT, {"message_stance": Q_STANCE})
        answered += not is_safe_default(results["message_stance"])
    record_property("default_timeout.answered", f"{answered}/{RUNS}")
    print(f"[tev1] answered within the 1000 ms default timeout: {answered}/{RUNS}")
    assert answered >= 1


# --- forced failures with the real client (21.6, 21.13, 21.14, 21.17) --------------------------


def _defaults(site: str, names: list[str]) -> dict[str, JevResult]:
    definition = callsites.site_definition(site)
    return {name: definition.default_for(name) for name in names}


async def test_a_one_ms_timeout_gives_safe_defaults_and_leaves_the_client_ready(
    tev1_env: Tev1Env,
) -> None:
    """Req 21.6, 21.17: the real call cannot finish in 1 ms; the whole batch is defaulted."""
    callsites.configure(
        tev1_env.client, "test", environ={"CAPME_JEV_TIMEOUT_MUTATION_RISK_MS": "1"}
    )
    try:
        questions = {"risk_tier": Q_RISK_TIER, "reversible": Q_REVERSIBLE}
        results = await callsites.call(
            "mutation_risk", "Proposal: rename the note title.", questions
        )
        assert results == _defaults("mutation_risk", list(questions))
        assert all(is_safe_default(r) for r in results.values())
        assert _choice(results, "risk_tier").top_choice == "HIGH_CRITICAL"
        assert _score(results, "reversible").value == 0.0
    finally:
        callsites.configure(None, "test", environ={})
    assert tev1_env.client.ready
    after = await tev1_env.client.evaluate("ok", {"r": Q_REASK}, timeout_s=CALL_TIMEOUT_S)
    _assert_valid(after["r"], str(tev1_env.client.last_model_version))


async def test_server_rejection_gives_defaults_for_the_whole_batch(tev1_env: Tev1Env) -> None:
    """Req 21.6: a real HTTP 400 (a choice question without options) defaults every question."""
    bad = JevQuestion(type="choice", instructions="What is the stance of the message?")
    questions = {"is_semantic_reask": Q_REASK, "message_stance": bad}
    with pytest.raises(JevCallError, match="HTTP 400"):
        await tev1_env.client.evaluate("x", questions, timeout_s=CALL_TIMEOUT_S)
    callsites.configure(tev1_env.client, "test", environ={})
    try:
        results = await callsites.call("text_affect", "x", questions)
    finally:
        callsites.configure(None, "test", environ={})
    assert results == _defaults("text_affect", list(questions))
    assert tev1_env.client.ready  # a 400 is a bad question, not a lost model


async def test_unreachable_host_is_not_ready_and_calls_use_defaults_without_sending(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Req 21.13, 21.14, 21.7: an unreachable OLLAMA_HOST gives not ready with a reason."""
    monkeypatch.setenv("OLLAMA_HOST", f"http://127.0.0.1:{_unreachable_port()}")
    sent: list[httpx.Request] = []
    http = httpx.AsyncClient(event_hooks={"request": [_recorder(sent)]})
    client = client_from_settings(_settings(_ollama_host()), http_client=http)
    try:
        assert not client.ready
        with pytest.raises(JevWarmUpError, match="unreachable"):
            await client.warm_up()
        assert not client.ready
        reason = client.not_ready_reason
        assert reason is not None
        assert "unreachable" in reason
        assert client.status() == {"classifier_ready": False, "reason": reason}

        sent.clear()
        with pytest.raises(NotReady):
            await client.evaluate("x", {"r": Q_REASK}, timeout_s=CALL_TIMEOUT_S)
        callsites.configure(client, "test", environ={})
        questions = {"is_semantic_reask": Q_REASK, "message_stance": Q_STANCE}
        results = await callsites.call("text_affect", "x", questions)
        assert results == _defaults("text_affect", list(questions))
        assert sent == []  # Req 21.13: nothing was sent while not ready
    finally:
        callsites.configure(None, "test", environ={})
        await client.aclose()
        await http.aclose()


async def test_model_that_is_not_installed_is_not_ready_with_the_reason(
    tev1_env: Tev1Env,
) -> None:
    """Req 21.14: a missing model is reported, without pulling or creating anything."""
    sent: list[httpx.Request] = []
    http = httpx.AsyncClient(event_hooks={"request": [_recorder(sent)]})
    client = OllamaJevClient(tev1_env.host, "tev1-not-installed-synthetic", http_client=http)
    try:
        with pytest.raises(JevWarmUpError, match="not installed"):
            await client.warm_up()
        assert not client.ready
        assert client.not_ready_reason == "model tev1-not-installed-synthetic is not installed"
        assert {(r.method, r.url.path) for r in sent} <= {("GET", "/api/tags")}
    finally:
        await client.aclose()
        await http.aclose()


async def _forward(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except (ConnectionError, OSError):
        pass
    finally:
        with contextlib.suppress(Exception):
            writer.close()


async def test_retried_warm_up_succeeds_once_ollama_becomes_reachable(
    tev1_env: Tev1Env,
) -> None:
    """Req 21.14: not ready while unreachable, then ready after a retried warm-up.

    The client points at a local port that first has nothing listening, then a plain TCP
    forwarder to the real Ollama. Nothing is simulated: the model answers through it.
    """
    assert RETRY_INTERVAL_S == 30.0  # the specified retry period
    port = _unreachable_port()
    upstream = httpx.URL(tev1_env.host)
    upstream_port = upstream.port or (443 if upstream.scheme == "https" else 80)
    client = OllamaJevClient(f"http://127.0.0.1:{port}", retry_interval_s=0.2)
    assert client.retry_interval_s != RETRY_INTERVAL_S  # shortened only for this test
    assert OllamaJevClient(tev1_env.host).retry_interval_s == 30.0
    server: asyncio.Server | None = None

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            up_reader, up_writer = await asyncio.open_connection(upstream.host, upstream_port)
        except OSError:
            writer.close()
            return
        await asyncio.gather(
            _forward(reader, up_writer), _forward(up_reader, writer), return_exceptions=True
        )

    try:
        client.start()
        await asyncio.sleep(0.7)  # several failed attempts
        assert not client.ready
        assert "unreachable" in (client.not_ready_reason or "")

        server = await asyncio.start_server(handle, "127.0.0.1", port)
        deadline = time.monotonic() + 60.0
        while not client.ready and time.monotonic() < deadline:
            await asyncio.sleep(0.1)
        assert client.ready, f"still not ready: {client.not_ready_reason}"
        assert client.not_ready_reason is None
        assert client.last_model_version == tev1_env.client.last_model_version
        result = await client.evaluate("ok", {"r": Q_REASK}, timeout_s=CALL_TIMEOUT_S)
        _assert_valid(result["r"], str(client.last_model_version))
    finally:
        await client.aclose()
        if server is not None:
            server.close()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(server.wait_closed(), timeout=5.0)


# --- latency after warm-up (recorded, not asserted beyond the stated timeout) -----------------


async def test_latency_after_warm_up_is_recorded(
    tev1_env: Tev1Env, record_property: Callable[[str, object], None]
) -> None:
    """Req 21.16 context. The spec states call-site timeouts but no latency target.

    p50 and p95 over ``LATENCY_CALLS`` warm calls are printed and recorded. The only
    assertion is that the median of a one-question call is below the dev/test timeout of
    1000 ms (Req 21.16), since above that most calls would fall back to safe defaults.
    p95 and the four-question batch are not asserted.
    """
    single: list[float] = []
    batch: list[float] = []
    batch_questions = {"stance": Q_STANCE, "reask": Q_REASK, "severity": Q_SEVERITY,
                       "pin": Q_PIN}
    for i in range(LATENCY_CALLS):
        state = f"Synthetic latency message number {i}: the meeting moved to room {i + 10}."
        started = time.perf_counter()
        result = await tev1_env.client.evaluate(state, {"r": Q_REASK}, timeout_s=CALL_TIMEOUT_S)
        single.append((time.perf_counter() - started) * 1000.0)
        assert list(result) == ["r"]
    for i in range(LATENCY_CALLS):
        state = f"Synthetic batch message number {i}: please pin the note about room {i + 10}."
        started = time.perf_counter()
        results = await tev1_env.client.evaluate(state, batch_questions, timeout_s=CALL_TIMEOUT_S)
        batch.append((time.perf_counter() - started) * 1000.0)
        assert list(results) == list(batch_questions)
    for label, values in (("single_question", single), ("four_question_batch", batch)):
        ordered = sorted(values)
        stats = {
            "p50_ms": round(_percentile(ordered, 0.50), 1),
            "p95_ms": round(_percentile(ordered, 0.95), 1),
            "min_ms": round(ordered[0], 1),
            "max_ms": round(ordered[-1], 1),
            "calls": len(ordered),
        }
        for key, value in stats.items():
            record_property(f"latency.{label}.{key}", value)
        print(f"[tev1] latency {label}: {stats}")
        assert ordered[0] > 0.0
    assert _percentile(sorted(single), 0.50) < DEV_TEST_TIMEOUT_MS


# --- L4 decision logging against the real client (21.18) -------------------------------------


async def test_decisions_are_logged_to_l4_for_real_calls_and_forced_failures(
    tev1_env: Tev1Env, tmp_path: Path
) -> None:
    """Req 21.18: input hash, outputs, model_version and latency, in a real L4 database."""
    store = await L4Store.open(tmp_path / "l4.db")
    log = JevDecisionLog(store)
    callsites.configure(
        tev1_env.client,
        "test",
        environ={
            "CAPME_JEV_TIMEOUT_TEXT_AFFECT_MS": GENEROUS_SITE_TIMEOUT_MS,
            "CAPME_JEV_TIMEOUT_PIN_MEMO_MS": "1",
        },
        decision_log=log,
    )
    try:
        ok_questions = {"is_semantic_reask": Q_REASK, "message_stance": Q_STANCE}
        ok_state = {"previous_user_message": _PREVIOUS, "current_user_message": POSITIVE_TEXT}
        ok = await callsites.call("text_affect", ok_state, ok_questions)
        failed = await callsites.call("pin_memo", "Pin this note.", {"contains_pin_memo": Q_PIN})
        assert all(not is_safe_default(r) for r in ok.values())
        assert all(is_safe_default(r) for r in failed.values())
        assert await log.flush(timeout_s=10.0)
        rows = await store.fetchall(
            "SELECT call_site, inputs_sha256, outputs_json, model_version, latency_ms, "
            "safe_default_applied FROM jev_decisions ORDER BY created_at, call_site"
        )
    finally:
        callsites.configure(None, "test", environ={})
        await log.close()
        await store.close()

    assert (log.written, log.failed, log.dropped) == (2, 0, 0)
    by_site = {row[0]: row for row in rows}
    assert set(by_site) == {"text_affect", "pin_memo"}
    version = str(tev1_env.client.last_model_version)

    _, digest, outputs, model_version, latency_ms, defaulted = by_site["text_affect"]
    assert digest == inputs_sha256(ok_state, ok_questions)
    assert list(json.loads(outputs)) == list(ok_questions)
    assert json.loads(outputs)["message_stance"]["model_version"] == version
    assert model_version == version
    assert 0.0 < latency_ms < float(GENEROUS_SITE_TIMEOUT_MS)
    assert defaulted == 0

    _, digest, outputs, model_version, latency_ms, defaulted = by_site["pin_memo"]
    assert digest == inputs_sha256("Pin this note.", {"contains_pin_memo": Q_PIN})
    assert json.loads(outputs)["contains_pin_memo"]["model_version"] == "safe_default"
    assert model_version == version  # the client's last known model, since no answer arrived
    assert latency_ms >= 0.0
    assert defaulted == 1
