"""Calling the model: Muse through the engine's provider, with a cache, call caps and a timeout.

The notebook never needs the model to work. Every failure here raises ``LLMUnavailable`` and the
caller falls back to the rules-only result. No secret value is read into any file, log or message:
the key is loaded by the engine's ``load_muse_key`` from ``MODEL_API_KEY`` or the owner's auth file.

Environment variables (names only):

- ``NOTEBOOK_LLM``                     ``on`` to use the model at all. Default off.
- ``NOTEBOOK_LLM_MODEL``               model id. Default ``CAPME_LLM_MODEL``, else ``DEFAULT_MODEL``.
- ``NOTEBOOK_LLM_REPLAY``              ``1`` to answer from the cache only and never call the network.
- ``NOTEBOOK_LLM_CACHE_DIR``           where cached answers live. Default ``notebook/llm/cache``.
- ``NOTEBOOK_LLM_MAX_CALLS_PER_RUN``   default 2 (one call and one retry).
- ``NOTEBOOK_LLM_MAX_CALLS_PER_SESSION`` default 100 live calls per process. Cached answers are free.
- ``NOTEBOOK_LLM_TIMEOUT``             seconds per call, default 20.
- ``NOTEBOOK_LLM_MAX_TOKENS``          output budget per call (it includes the model's hidden reasoning), default 4000.
- ``NOTEBOOK_LLM_PRICE_IN`` and ``NOTEBOOK_LLM_PRICE_OUT``  price per million tokens, to compute a cost. Unset means cost is not computed.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import threading
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Protocol, TypeVar

DEFAULT_MODEL = "muse-spark-1.3-contributor"
CACHE_DIR = Path(__file__).resolve().parent / "cache"
T = TypeVar("T")


class LLMUnavailable(Exception):
    """The model could not be used for this narration. ``code`` says why; the rules-only result stands."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


@dataclass(frozen=True)
class Reply:
    """One answer: the text, what it cost in tokens, and whether it came from the cache."""

    text: str
    input_tokens: int
    output_tokens: int
    latency_s: float
    cached: bool
    model: str


class Completer(Protocol):
    async def complete(self, system: str, user: str) -> Reply: ...


@dataclass(frozen=True)
class Settings:
    enabled: bool = False
    model: str = DEFAULT_MODEL
    replay: bool = False
    cache_dir: Path = CACHE_DIR
    max_calls_per_run: int = 2
    max_calls_per_session: int = 100
    timeout_s: float = 20.0
    max_tokens: int = 4000
    price_in: float | None = None  # per million input tokens
    price_out: float | None = None

    @staticmethod
    def from_env(env: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if env is None else env

        def number(name: str, default: float) -> float:
            try:
                return float(env.get(name, default))
            except ValueError:
                return default

        def price(name: str) -> float | None:
            raw = env.get(name)
            try:
                return float(raw) if raw else None
            except ValueError:
                return None

        return Settings(
            enabled=env.get("NOTEBOOK_LLM", "").strip().lower() in ("on", "1", "true", "yes"),
            model=env.get("NOTEBOOK_LLM_MODEL") or env.get("CAPME_LLM_MODEL") or DEFAULT_MODEL,
            replay=env.get("NOTEBOOK_LLM_REPLAY", "").strip() in ("1", "true", "yes"),
            cache_dir=Path(env.get("NOTEBOOK_LLM_CACHE_DIR") or CACHE_DIR),
            max_calls_per_run=int(number("NOTEBOOK_LLM_MAX_CALLS_PER_RUN", 2)),
            max_calls_per_session=int(number("NOTEBOOK_LLM_MAX_CALLS_PER_SESSION", 100)),
            timeout_s=number("NOTEBOOK_LLM_TIMEOUT", 20.0),
            max_tokens=int(number("NOTEBOOK_LLM_MAX_TOKENS", 4000)),
            price_in=price("NOTEBOOK_LLM_PRICE_IN"),
            price_out=price("NOTEBOOK_LLM_PRICE_OUT"),
        )

    def cost(self, input_tokens: int, output_tokens: int) -> float | None:
        """Dollars for one call, or None when no price is configured. Never guessed."""
        if self.price_in is None or self.price_out is None:
            return None
        return (input_tokens * self.price_in + output_tokens * self.price_out) / 1_000_000


# ---- running async code from the notebook's synchronous code --------------------------------------


def run_sync(factory: Callable[[], Awaitable[T]]) -> T:
    """Run a coroutine to completion, also when the caller is already inside an event loop."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(_await(factory))
    box: dict[str, Any] = {}

    def target() -> None:
        try:
            box["value"] = asyncio.run(_await(factory))
        except BaseException as exc:  # noqa: BLE001 - re-raised in the caller's thread
            box["error"] = exc

    thread = threading.Thread(target=target)
    thread.start()
    thread.join()
    if "error" in box:
        raise box["error"]
    return box["value"]  # type: ignore[no-any-return]


async def _await(factory: Callable[[], Awaitable[T]]) -> T:
    return await factory()


# ---- the cache --------------------------------------------------------------------------------------


def cache_key(model: str, prompt_version: str, system: str, user: str) -> str:
    material = json.dumps([model, prompt_version, system, user], ensure_ascii=False)
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


class CachedCompleter:
    """Answers from files named by the hash of model, prompt version and input; otherwise asks ``inner``.

    A cached answer carries the token counts of the live call that made it, so a replay reports what
    the call cost. With ``replay`` set, a miss raises ``LLMUnavailable("cache_miss")``: no network.
    """

    def __init__(self, inner: Completer | None, settings: Settings, prompt_version: str) -> None:
        self._inner = inner
        self._settings = settings
        self._prompt_version = prompt_version
        self.live_calls = 0

    def _path(self, key: str) -> Path:
        return self._settings.cache_dir / f"{key}.json"

    @property
    def prompt_version(self) -> str:
        return self._prompt_version

    def forget(self, system: str, user: str) -> None:
        """Drop the saved answer to a request, for example one the caller could not use."""
        self._path(cache_key(self._settings.model, self._prompt_version, system, user)).unlink(missing_ok=True)

    async def complete(self, system: str, user: str) -> Reply:
        key = cache_key(self._settings.model, self._prompt_version, system, user)
        path = self._path(key)
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                return Reply(data["text"], int(data["input_tokens"]), int(data["output_tokens"]),
                             float(data["latency_s"]), True, str(data["model"]))
            except (OSError, ValueError, KeyError, TypeError):
                path.unlink(missing_ok=True)  # a damaged entry is a miss
        if self._settings.replay or self._inner is None:
            raise LLMUnavailable("cache_miss", "no cached answer and the network is off")
        reply = await self._inner.complete(system, user)
        self.live_calls += 1
        self._settings.cache_dir.mkdir(parents=True, exist_ok=True)
        entry = {**asdict(reply), "cached": False, "prompt_version": self._prompt_version, "user": user}
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(entry, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(path)
        return reply


# ---- caps -------------------------------------------------------------------------------------------


class CallBudget:
    """Counts live calls. A cached answer is free; only live calls spend the budget."""

    def __init__(self, per_run: int, per_session: int) -> None:
        self.per_run = per_run
        self.per_session = per_session
        self.session_calls = 0
        self._lock = threading.Lock()

    def take(self, calls_this_run: int) -> None:
        with self._lock:
            if calls_this_run >= self.per_run:
                raise LLMUnavailable("run_cap", f"already made {calls_this_run} live calls for this narration")
            if self.session_calls >= self.per_session:
                raise LLMUnavailable("session_cap", f"{self.per_session} live calls made in this session")
            self.session_calls += 1


# ---- Muse ---------------------------------------------------------------------------------------------


class MuseCompleter:
    """One live call through the engine's ``MuseProvider``, with a timeout and one retry."""

    def __init__(self, settings: Settings, budget: CallBudget, provider: Any = None) -> None:
        self._settings = settings
        self._budget = budget
        self._provider = provider

    def _get_provider(self) -> Any:
        if self._provider is None:
            from capme.config import ConfigError
            from capme.llm.muse_provider import MuseProvider, load_muse_key, muse_base_url

            try:
                key = load_muse_key()
            except ConfigError as exc:
                raise LLMUnavailable("no_key", str(exc)) from None
            self._provider = MuseProvider(key, self._settings.model, base_url=muse_base_url(), max_tokens=self._settings.max_tokens)
        return self._provider

    async def complete(self, system: str, user: str) -> Reply:
        from capme.llm.provider import ChatMessage, LLMProviderError, LLMRequest

        provider = self._get_provider()
        last: Exception | None = None
        for attempt in range(2):  # one try and one retry
            self._budget.take(attempt)
            request = LLMRequest(system=system, messages=[ChatMessage(role="user", content=user)],
                                 max_tokens=self._settings.max_tokens, request_id=uuid.uuid4())
            started = time.monotonic()
            try:
                text = await asyncio.wait_for(provider.complete_text(request), self._settings.timeout_s)
            except LLMProviderError as exc:
                last = exc
                if not exc.retryable:
                    raise LLMUnavailable("provider_refused", str(exc)[:200]) from None
                continue
            except asyncio.TimeoutError:
                last = TimeoutError("timeout")
                continue
            output_tokens = int(getattr(text, "output_tokens", 0))
            if output_tokens >= self._settings.max_tokens:
                # The model used its whole budget (its hidden reasoning counts), so the answer may be cut off.
                raise LLMUnavailable("truncated", f"the answer used all {self._settings.max_tokens} output tokens")
            return Reply(
                str(text), int(getattr(text, "input_tokens", 0)), output_tokens,
                time.monotonic() - started, False, self._settings.model,
            )
        code = "timeout" if isinstance(last, TimeoutError) else "provider_error"
        raise LLMUnavailable(code, str(last)[:200] if last else "")


def make_completer(settings: Settings, prompt_version: str, budget: CallBudget | None = None) -> CachedCompleter:
    """The completer the notebook uses: cache first, then Muse (unless replaying)."""
    budget = budget or CallBudget(settings.max_calls_per_run, settings.max_calls_per_session)
    inner = None if settings.replay else MuseCompleter(settings, budget)
    return CachedCompleter(inner, settings, prompt_version)
