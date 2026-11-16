"""Ollama-backed Jev client for ``tev1`` (design component 18).

Implements Requirements 21.7, 21.8, 21.9, 21.11, 21.12, 21.14, 21.18 and 21.19.

Wire API (observed against a local Ollama serving ``tev1``)::

    POST {host}/v1/systemone
      {"model", "state", "questions": {name: {type, instructions, criteria?}},
       "keep_alive"?}
    200 {"model", "answers": {name: answer}, "usage": {...}}
      choice: {"type":"choice","choice","probabilities":{option: p},"confidence"}
      score:  {"type":"score","score": s,"legend":{"0": label, ...},
               "probabilities":{"0": p, ...},"confidence"}   (s is the expected
               level index, so it is fractional)
      noul:   {"type":"noul","noul": p}
    4xx {"error": "..."}

    GET  {host}/api/tags      -> models[].{name, model, digest}   (digest is bare hex)
    POST {host}/api/generate  {"model","keep_alive"}  -> {"done":true,"done_reason":"load"}

Readiness: the client is not ready until ``warm_up`` has loaded the model with the
keep-alive and a probe call has returned a valid answer. While not ready,
``evaluate`` raises ``NotReady`` without network I/O. ``start`` runs warm-up in the
background and retries every ``retry_interval_s`` (Req 21.12, 21.14).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any

import httpx

from capme.jev.client import (
    JevMalformedResponse,
    JevQuestion,
    JevResult,
    JevScoreResult,
    NotReady,
    _number,
    _unit,
    map_answer,
)
from capme.jev.decisionlog import JevDecisionLog

if TYPE_CHECKING:
    from capme.config import Settings

__all__ = [
    "DEFAULT_KEEP_ALIVE",
    "DEFAULT_MODEL",
    "MIN_KEEP_ALIVE_S",
    "RETRY_INTERVAL_S",
    "JevCallError",
    "JevWarmUpError",
    "OllamaJevClient",
    "client_from_settings",
    "map_wire_answer",
    "parse_keep_alive",
]

_log = logging.getLogger(__name__)

DEFAULT_MODEL = "tev1"
DEFAULT_KEEP_ALIVE = "30m"
MIN_KEEP_ALIVE_S = 30 * 60  # Req 21.12
RETRY_INTERVAL_S = 30.0  # Req 21.14
WARM_UP_TIMEOUT_S = 120.0  # cold model load; not a call-site timeout
PROBE_STATE = "Warm-up probe."
PROBE_QUESTION = JevQuestion(type="noul", instructions="Is the state a probe?")

_DURATION = re.compile(r"(\d+(?:\.\d+)?)(ns|us|µs|ms|s|m|h)")
_UNIT_SECONDS = {"ns": 1e-9, "us": 1e-6, "µs": 1e-6, "ms": 1e-3, "s": 1.0, "m": 60.0, "h": 3600.0}


class JevCallError(Exception):
    """A System One call that failed (HTTP status or transport). Callers use safe defaults."""


class JevWarmUpError(Exception):
    """Warm-up failed. ``str(error)`` is the reason shown as ``classifier_ready`` reason."""


def parse_keep_alive(value: str) -> float:
    """Seconds in an Ollama keep-alive such as ``30m``, ``1h30m`` or ``1800`` (plain seconds).

    Raises ValueError for anything else, including a negative or zero duration.
    """

    text = value.strip()
    if re.fullmatch(r"\d+(?:\.\d+)?", text):
        seconds = float(text)
    else:
        parts = _DURATION.findall(text)
        if not parts or "".join(n + u for n, u in parts) != text:
            raise ValueError(f"unsupported keep-alive {value!r}")
        seconds = sum(float(n) * _UNIT_SECONDS[u] for n, u in parts)
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError(f"keep-alive must be positive: {value!r}")
    return seconds


# --- wire answer mapping (Req 21.1 to 21.4, 21.10) --------------------------------


def _ordered_levels(raw: object, what: str) -> list[Any]:
    """Level values in index order from a list, or from a dict keyed ``"0"`` to ``"n-1"``."""

    if isinstance(raw, Mapping):
        if not raw or not all(isinstance(k, str) and k.isdigit() for k in raw):
            raise JevMalformedResponse(f"{what} keys are not level indices")
        indexed = sorted((int(k), v) for k, v in raw.items())
        if [i for i, _ in indexed] != list(range(len(indexed))):
            raise JevMalformedResponse(f"{what} keys are not 0 to n-1")
        return [v for _, v in indexed]
    if isinstance(raw, str) or not isinstance(raw, Sequence):
        raise JevMalformedResponse(f"{what} is not a list or object")
    return list(raw)


def _map_wire_score(answer: Mapping[str, Any], model_version: str) -> JevScoreResult:
    legend = _ordered_levels(answer.get("legend"), "legend")
    raw = _ordered_levels(answer.get("probabilities"), "probabilities")
    levels = len(legend)
    if levels < 2 or len(raw) != levels:
        raise JevMalformedResponse("score needs n >= 2 levels and n probabilities")
    score = _number(answer.get("score"), "score")
    if not 0.0 <= score <= levels - 1:
        raise JevMalformedResponse("score is outside the legend")
    probabilities = [_unit(value, "level probability") for value in raw]
    total = math.fsum(probabilities)
    if abs(total - 1.0) > 1e-6:
        if total <= 0.0:
            raise JevMalformedResponse("level probabilities have no mass")
        probabilities = [value / total for value in probabilities]
    try:
        return JevScoreResult(
            value=score / (levels - 1),  # Req 21.10: s / (n - 1); s may be fractional
            level_probabilities=probabilities,
            confidence=_unit(answer.get("confidence"), "confidence"),
            model_version=model_version,
        )
    except ValueError as error:
        raise JevMalformedResponse(str(error)) from error


def map_wire_answer(answer: Mapping[str, Any], model_version: str) -> JevResult:
    """Map one answer as Ollama returns it. Same as ``map_answer`` for choice and noul.

    A score answer may carry a fractional ``score`` (the expected level index) and
    ``legend`` and ``probabilities`` as objects keyed by level index; the list form
    with an integer index is accepted too. Raises ``JevMalformedResponse``.
    """

    if answer.get("type") == "score":
        return _map_wire_score(answer, model_version)
    return map_answer(answer, model_version)


def _normalise_digest(digest: str) -> str:
    return digest.removeprefix("sha256:").strip().lower()


def _tag_matches(entry: Mapping[str, Any], model: str) -> bool:
    wanted = {model, model if ":" in model else f"{model}:latest"}
    return any(entry.get(key) in wanted for key in ("name", "model"))


class OllamaJevClient:
    """``JevClient`` over Ollama's ``/v1/systemone``. One instance per process."""

    def __init__(
        self,
        host: str,
        model: str = DEFAULT_MODEL,
        keep_alive: str = DEFAULT_KEEP_ALIVE,
        *,
        http_client: httpx.AsyncClient | None = None,
        retry_interval_s: float = RETRY_INTERVAL_S,
        warm_up_timeout_s: float = WARM_UP_TIMEOUT_S,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        decision_log: JevDecisionLog | None = None,
    ) -> None:
        if parse_keep_alive(keep_alive) < MIN_KEEP_ALIVE_S:
            raise ValueError("keep_alive must be at least 30 minutes (Req 21.12)")
        if retry_interval_s <= 0 or warm_up_timeout_s <= 0:
            raise ValueError("retry_interval_s and warm_up_timeout_s must be positive")
        self.host = host
        self.model = model
        self.keep_alive = keep_alive
        self.retry_interval_s = retry_interval_s
        self.warm_up_timeout_s = warm_up_timeout_s
        self.decision_log = decision_log
        self._base = host.rstrip("/")
        self._sleep = sleep
        self._owns_http = http_client is None
        self._http = http_client if http_client is not None else httpx.AsyncClient()
        self._ready = False
        self._reason: str | None = "warm-up has not run"
        self._model_version: str | None = None
        self._warm_lock = asyncio.Lock()
        self._warm_task: asyncio.Task[None] | None = None
        self._closed = False

    # --- state ---------------------------------------------------------------

    @property
    def ready(self) -> bool:
        return self._ready

    @property
    def not_ready_reason(self) -> str | None:
        """Why the classifier is not ready; ``None`` while ready (Req 21.14)."""

        return None if self._ready else self._reason

    @property
    def last_model_version(self) -> str | None:
        """``"tev1@sha256:<digest>"`` recorded at the last warm-up, if any."""

        return self._model_version

    def status(self) -> dict[str, bool | str | None]:
        """Payload for ``GET /api/status``: ``{classifier_ready, reason}``."""

        return {"classifier_ready": self._ready, "reason": self.not_ready_reason}

    def map_response(self, answer: Mapping[str, Any], model_version: str) -> JevResult:
        """Map one System One answer (Req 21.1 to 21.4, 21.10). No I/O."""

        return map_wire_answer(answer, model_version)

    async def model_version(self) -> str:
        """``"<model>@sha256:<digest>"`` from ``GET /api/tags`` (Req 21.11)."""

        if self._model_version is not None:
            return self._model_version
        return await self._fetch_model_version()

    async def _fetch_model_version(self) -> str:
        try:
            response = await self._http.get(
                f"{self._base}/api/tags", timeout=self.warm_up_timeout_s
            )
        except httpx.HTTPError as error:
            raise JevWarmUpError(f"Ollama is unreachable ({type(error).__name__})") from error
        if response.status_code != 200:
            raise JevWarmUpError(f"Ollama /api/tags returned HTTP {response.status_code}")
        try:
            models = response.json()["models"]
            entry = next(m for m in models if _tag_matches(m, self.model))
        except (ValueError, KeyError, TypeError, StopIteration):
            raise JevWarmUpError(f"model {self.model} is not installed") from None
        digest = entry.get("digest") if isinstance(entry, Mapping) else None
        if not isinstance(digest, str) or not _normalise_digest(digest):
            raise JevWarmUpError(f"model {self.model} has no digest")
        return f"{self.model}@sha256:{_normalise_digest(digest)}"

    # --- warm-up (Req 21.12, 21.14) -----------------------------------------------

    async def warm_up(self) -> None:
        """Load the model with the keep-alive, probe it, and become ready.

        Does nothing while already ready, so it runs once per process unless the
        client has since been marked not ready. Raises ``JevWarmUpError`` with the
        reason on failure; the client stays not ready.
        """

        async with self._warm_lock:
            if self._ready:
                return
            try:
                version = await self._fetch_model_version()
                await self._load_model()
                probe = await self._post_systemone(
                    PROBE_STATE, {"probe": PROBE_QUESTION}, self.warm_up_timeout_s, version
                )
                if "probe" not in probe:
                    raise JevWarmUpError("probe returned no answer")
            except JevWarmUpError as error:
                self._set_not_ready(str(error))
                raise
            except Exception as error:  # noqa: BLE001 - any failure leaves the client not ready
                reason = f"warm-up probe failed ({type(error).__name__})"
                self._set_not_ready(reason)
                raise JevWarmUpError(reason) from error
            self._model_version = version
            self._ready = True
            self._reason = None
            _log.info("jev classifier ready: %s", version)

    async def _load_model(self) -> None:
        try:
            response = await self._http.post(
                f"{self._base}/api/generate",
                json={"model": self.model, "keep_alive": self.keep_alive, "stream": False},
                timeout=self.warm_up_timeout_s,
            )
        except httpx.HTTPError as error:
            raise JevWarmUpError(f"Ollama is unreachable ({type(error).__name__})") from error
        if response.status_code == 404:
            raise JevWarmUpError(f"model {self.model} is not installed")
        if response.status_code == 400 and "does not support generate" in response.text:
            # Ollama 0.40+ rejects /api/generate for decision models. The systemone
            # probe that follows sends the keep-alive and loads the model instead.
            return
        if response.status_code != 200:
            raise JevWarmUpError(f"model load returned HTTP {response.status_code}")

    def _set_not_ready(self, reason: str) -> None:
        self._ready = False
        self._reason = reason

    def start(self) -> asyncio.Task[None]:
        """Begin warm-up in the background, retrying every ``retry_interval_s``.

        Returns at once, so the backend starts whether or not Ollama is available.
        Calling it again while a warm-up task is running returns that task.
        """

        if self._warm_task is None or self._warm_task.done():
            self._warm_task = asyncio.get_running_loop().create_task(
                self._warm_up_until_ready(), name="jev-warm-up"
            )
        return self._warm_task

    async def _warm_up_until_ready(self) -> None:
        while not self._ready and not self._closed:
            try:
                await self.warm_up()
            except JevWarmUpError as error:
                _log.warning(
                    "jev classifier not ready: %s; retrying in %.0f s",
                    error,
                    self.retry_interval_s,
                )
                await self._sleep(self.retry_interval_s)

    # --- classification --------------------------------------------------------------

    async def evaluate(
        self,
        state: dict[str, Any] | str,
        questions: dict[str, JevQuestion],
        *,
        timeout_s: float,
    ) -> dict[str, JevResult]:
        """One batch in one call; results in request order (Req 21.5).

        Raises ``NotReady`` with no network I/O while not ready. Transport errors,
        HTTP errors, timeouts and malformed answers raise; ``callsites.call`` turns
        every one of them into the call-site safe default.
        """

        if not self._ready or self._model_version is None:
            raise NotReady(self._reason or "classifier is not ready")
        if not questions:
            return {}
        try:
            async with asyncio.timeout(timeout_s):
                return await self._post_systemone(state, questions, timeout_s, self._model_version)
        except httpx.ConnectError:
            self._lost_ollama("Ollama is unreachable")
            raise

    def _lost_ollama(self, reason: str) -> None:
        """A call showed Ollama or the model is gone: go not ready and re-run warm-up."""

        self._set_not_ready(reason)
        if self._warm_task is not None and not self._closed:
            self.start()

    async def _post_systemone(
        self,
        state: dict[str, Any] | str,
        questions: Mapping[str, JevQuestion],
        timeout_s: float,
        model_version: str,
    ) -> dict[str, JevResult]:
        body: dict[str, Any] = {
            "model": self.model,
            "state": state,
            "questions": {
                name: question.model_dump(mode="json", exclude_none=True)
                for name, question in questions.items()
            },
            "keep_alive": self.keep_alive,
        }
        response = await self._http.post(
            f"{self._base}/v1/systemone", json=body, timeout=timeout_s
        )
        if response.status_code == 404:
            self._lost_ollama(f"model {self.model} is not installed")
        if response.status_code != 200:
            raise JevCallError(f"/v1/systemone returned HTTP {response.status_code}")
        try:
            payload = response.json()
        except ValueError as error:
            raise JevMalformedResponse("response is not JSON") from error
        answers = payload.get("answers") if isinstance(payload, Mapping) else None
        if not isinstance(answers, Mapping):
            raise JevMalformedResponse("response has no answers object")
        results: dict[str, JevResult] = {}
        for name, question in questions.items():
            answer = answers.get(name)
            if not isinstance(answer, Mapping):
                raise JevMalformedResponse(f"no answer for question {name!r}")
            if answer.get("type") != question.type:
                raise JevMalformedResponse(f"answer type for {name!r} differs from the question")
            results[name] = self.map_response(answer, model_version)
        return results

    # --- shutdown ----------------------------------------------------------------------

    async def aclose(self) -> None:
        """Stop warm-up, flush the decision log and close the HTTP client. Safe to repeat."""

        self._closed = True
        task = self._warm_task
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        if self.decision_log is not None:
            await self.decision_log.close()
        if self._owns_http:
            await self._http.aclose()


def client_from_settings(
    settings: Settings,
    *,
    jev_model: str | None = None,
    http_client: httpx.AsyncClient | None = None,
    decision_log: JevDecisionLog | None = None,
) -> OllamaJevClient:
    """The Ollama client for ``settings`` (Req 21.7, 21.9).

    dev and test always use ``tev1`` at ``OLLAMA_HOST``. prod uses ``jev_model``
    (``JEV_MODEL``, default ``tev1``) when ``JEV_PROVIDER`` is unset or ``ollama``.
    The refusal of a hosted provider in dev and test (Req 21.8) is made by
    ``capme.config.load_settings`` and is not repeated here. A hosted provider in
    prod needs ``HostedJevClient``, which does not exist yet, so it is refused.
    """

    model = DEFAULT_MODEL
    if settings.env == "prod":
        provider = settings.jev_provider or "ollama"
        if provider != "ollama":
            from capme.config import ConfigError

            raise ConfigError("hosted Jev provider is not supported yet")
        model = jev_model or DEFAULT_MODEL
    return OllamaJevClient(
        settings.ollama_host,
        model,
        http_client=http_client,
        decision_log=decision_log,
    )
