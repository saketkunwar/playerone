"""Everything about turning agent output into short speakable text, and the queue that speaks it."""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Optional, Protocol

import httpx

log = logging.getLogger("voice_bridge.speech")

# ------------------------------------------------------------------ text cleaning
_FENCE = re.compile(r"```.*?```", re.S)
_INLINE = re.compile(r"`([^`]+)`")
_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_URL = re.compile(r"https?://\S+")
_ABBREV = ("e.g", "i.e", "vs", "etc", "approx", "mr", "mrs", "dr", "no", "fig")


def has_code(text: str) -> bool:
    return "```" in text


def strip_for_speech(text: str) -> str:
    """Drop what sounds terrible read aloud: code blocks, tables, URLs, markdown noise."""
    t = _FENCE.sub(" ", text)
    t = t.split("```")[0]  # an unterminated fence: ignore everything after it
    t = _LINK.sub(r"\1", t)
    t = _URL.sub("a link", t)
    t = _INLINE.sub(r"\1", t)
    lines = []
    for ln in t.splitlines():
        s = ln.strip()
        if not s or re.fullmatch(r"[|\-:+ ]+", s) or s.startswith("|"):
            lines.append("")
            continue
        s = re.sub(r"^#{1,6}\s*", "", s)
        s = re.sub(r"^[-*+]\s+|^\d+[.)]\s+", "", s)
        s = s.replace("**", "").replace("__", "").replace("*", "")
        lines.append(s if s[-1] in ".!?:" else s + ".")
    return re.sub(r"\s+", " ", " ".join(lines)).strip()


def split_sentences(text: str) -> list[str]:
    out, buf = [], ""
    for tok in re.split(r"(?<=[.!?])\s+", text.strip()):
        if not tok:
            continue
        buf = f"{buf} {tok}".strip() if buf else tok
        last = buf.rsplit(" ", 1)[-1].rstrip(".!?").lower()
        if last in _ABBREV or re.fullmatch(r"[a-z]", last):
            continue  # "e.g." / initials are not sentence ends
        out.append(buf)
        buf = ""
    if buf:
        out.append(buf)
    return out


class SentenceChunker:
    """Feed streamed deltas, get complete speakable sentences. Code fences are never emitted;
    `skipped_code` records that some existed so the caller can say 'details are on screen'."""

    def __init__(self) -> None:
        self._buf = ""
        self.skipped_code = False

    def feed(self, delta: str) -> list[str]:
        self._buf += delta
        if _FENCE.search(self._buf):
            self.skipped_code = True
            self._buf = _FENCE.sub("\n", self._buf)
        ready = ""
        if "```" in self._buf:  # open fence: only the text before it is safe to speak
            self.skipped_code = True
            head, _, tail = self._buf.partition("```")
            ready, self._buf = head, "```" + tail
            return self._sentences(ready, final=True)
        # Emit only up to the last paragraph/sentence boundary; keep the tail buffered.
        m = list(re.finditer(r"(?<=[.!?])\s+|\n+", self._buf))
        if not m:
            return []
        cut = m[-1].end()
        ready, self._buf = self._buf[:cut], self._buf[cut:]
        return self._sentences(ready, final=False)

    def flush(self) -> list[str]:
        rest, self._buf = self._buf.split("```")[0], ""
        return self._sentences(rest, final=True)

    @staticmethod
    def _sentences(text: str, final: bool) -> list[str]:
        cleaned = strip_for_speech(text)
        parts = split_sentences(cleaned) if cleaned else []
        return parts


# ------------------------------------------------------------------ summaries
class Summarizer(Protocol):
    async def summarize(self, text: str, max_chars: int) -> str: ...


def _truncate_words(s: str, n: int) -> str:
    if len(s) <= n:
        return s
    cut = s[:n].rsplit(" ", 1)[0].rstrip(",;:")
    return cut + "."


SCREEN_TAIL = " The details are on your screen."


class HeuristicSummarizer:
    """No model: the first sentences that fit, plus a pointer to the screen when code or length was left out."""

    async def summarize(self, text: str, max_chars: int = 220) -> str:
        spoken = strip_for_speech(text)
        if not spoken:
            return "Done. The details are on your screen." if has_code(text) else ""
        sents = split_sentences(spoken)
        full = " ".join(sents)
        if len(full) <= max_chars and not has_code(text):
            return full
        budget = max(40, max_chars - len(SCREEN_TAIL))       # something was left out: reserve room to say so
        out: list[str] = []
        for s in sents:
            if out and len(" ".join(out + [s])) > budget:
                break
            out.append(s)
        result = " ".join(out)
        if len(result) > budget:
            result = _truncate_words(result, budget)
        return result + SCREEN_TAIL


class LLMSummarizer:
    """Asks a local OpenAI-compatible model for a short spoken version; falls back to the heuristic."""

    def __init__(self, base_url: str, model: str, api_key: str = "local", timeout_s: float = 4.0,
                 client: Optional[httpx.AsyncClient] = None):
        self.base_url, self.model, self.api_key, self.timeout_s = base_url.rstrip("/"), model, api_key, timeout_s
        self._client = client or httpx.AsyncClient(timeout=timeout_s)
        self._fallback = HeuristicSummarizer()

    async def summarize(self, text: str, max_chars: int = 220) -> str:
        try:
            r = await asyncio.wait_for(self._client.post(
                f"{self.base_url}/chat/completions", headers={"Authorization": f"Bearer {self.api_key}"},
                json={"model": self.model, "temperature": 0.2, "max_tokens": 120, "messages": [
                    {"role": "system", "content": f"Rewrite the assistant reply as a spoken summary under {max_chars} "
                     "characters, plain sentences, no markdown, no code. Mention that details are on screen if code, "
                     "diffs or tables were omitted."},
                    {"role": "user", "content": text[:6000]}]}), self.timeout_s + 1)
            out = r.json()["choices"][0]["message"]["content"].strip()
            if out:
                return _truncate_words(strip_for_speech(out), max_chars)
        except Exception as e:
            log.info("llm summarizer unavailable (%s); using heuristic", e)
        return await self._fallback.summarize(text, max_chars)


# ------------------------------------------------------------------ tool progress lines
def progress_line(tool: str, tool_input: dict | None) -> Optional[str]:
    """Short templated line for a tool starting, or None for tools not worth announcing."""
    i = tool_input or {}
    t = tool.lower()
    if t.startswith("voice-bridge_") or t.startswith("voice_bridge_") or t in ("todowrite", "todoread"):
        return None
    name = lambda k: os.path.basename(str(i.get(k) or i.get("filePath") or i.get("path") or "")) or "a file"  # noqa: E731
    if t == "read":
        return f"Reading {name('filePath')}."
    if t in ("edit", "patch", "multiedit"):
        return f"Editing {name('filePath')}."
    if t == "write":
        return f"Writing {name('filePath')}."
    if t == "bash":
        cmd = str(i.get("command", "")).strip().lower()
        if re.search(r"\b(pytest|npm (run )?test|go test|cargo test|jest|vitest|gradlew? (test|check))\b", cmd):
            return "Running the tests."
        if re.search(r"\b(pip|uv|npm|pnpm|yarn|cargo|apt|brew)\b.*\b(install|add|sync)\b", cmd):
            return "Installing dependencies."
        if cmd.startswith("git "):
            return "Running git."
        if re.search(r"\b(build|compile|make|tsc|gradle)\b", cmd):
            return "Building."
        return "Running a command."
    if t in ("grep", "glob", "list", "find"):
        return "Searching the code."
    if t in ("webfetch", "websearch"):
        return "Looking something up online."
    if t == "task":
        return "Handing part of this to a sub-agent."
    return "Working on it."


_STOP = re.compile(r"^(?:ok(?:ay)?[, ]+)?(?:please[, ]+)?(?:stop|cancel|abort|halt|never ?mind|that'?s enough|stop (?:it|that|now|talking|working))[.! ]*$", re.I)


def is_stop_phrase(text: str) -> bool:
    t = text.strip()
    return len(t.split()) <= 4 and bool(_STOP.match(t))


_DIGEST = re.compile(r"\b(digest|catch me up|status update|what did i miss|what have you been doing)\b", re.I)


def is_digest_request(text: str) -> bool:
    return bool(_DIGEST.search(text)) and len(text.split()) <= 10


# ------------------------------------------------------------------ the speech queue
@dataclass
class Utterance:
    text: str
    key: Optional[str]
    done: "asyncio.Future[bool]"
    queued_at: float = field(default_factory=time.monotonic)


Sink = Callable[[str], Awaitable[None]]


class SpeechQueue:
    """Transport-agnostic. Speaks one utterance at a time, only into a gap in the user's speech.

    The voice adapter feeds it `set_user_speaking` / `bot_started` / `bot_stopped`, and gives it a
    `sink` that pushes text into the TTS. Everything else (waiting for a gap, dedupe, interrupt,
    'resolve when finished') lives here so it can be tested without any audio.
    """

    def __init__(self, sink: Sink, *, gap_s: float = 0.6, max_wait_s: float = 20.0, start_timeout_s: float = 5.0,
                 finish_timeout_s: float = 45.0, on_interrupt: Optional[Callable[[], Awaitable[None]]] = None):
        self._sink, self.gap_s, self.max_wait_s = sink, gap_s, max_wait_s
        self.start_timeout_s, self.finish_timeout_s = start_timeout_s, finish_timeout_s
        self._on_interrupt = on_interrupt
        self._q: asyncio.Queue[Utterance] = asyncio.Queue()
        self._user_speaking = False
        self._silent_since = time.monotonic()
        self._bot_started, self._bot_stopped = asyncio.Event(), asyncio.Event()
        self._current: Optional[Utterance] = None
        self._task: Optional[asyncio.Task] = None
        self._last_key: Optional[str] = None
        self.bot_speaking = False

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name="speech-queue")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        self._drain(False)

    # ---- state fed by the voice adapter
    def set_user_speaking(self, speaking: bool) -> None:
        if self._user_speaking and not speaking:
            self._silent_since = time.monotonic()
        self._user_speaking = speaking

    def bot_started(self) -> None:
        self.bot_speaking = True
        self._bot_started.set()

    def bot_stopped(self) -> None:
        self.bot_speaking = False
        self._bot_stopped.set()

    # ---- public
    def say(self, text: str, key: Optional[str] = None) -> "asyncio.Future[bool]":
        """Queue an utterance. The future resolves True when it was spoken, False if dropped/interrupted."""
        fut: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        text = text.strip()
        if not text or (key is not None and key == self._last_key):
            fut.set_result(False)
            return fut
        self._last_key = key
        self._q.put_nowait(Utterance(text, key, fut))
        return fut

    async def interrupt(self) -> None:
        self._drain(False)
        if self._current and not self._current.done.done():
            self._current.done.set_result(False)
        self._bot_stopped.set()
        if self._on_interrupt:
            await self._on_interrupt()

    def _drain(self, result: bool) -> None:
        while not self._q.empty():
            u = self._q.get_nowait()
            if not u.done.done():
                u.done.set_result(result)

    async def _wait_for_gap(self, u: Utterance) -> bool:
        while True:
            quiet = (not self._user_speaking) and (time.monotonic() - self._silent_since >= self.gap_s)
            if quiet and not self.bot_speaking:
                return True
            if time.monotonic() - u.queued_at > self.max_wait_s:
                return False
            await asyncio.sleep(0.05)

    async def _run(self) -> None:
        while True:
            u = await self._q.get()
            if u.done.done():
                continue
            self._current = u
            try:
                if not await self._wait_for_gap(u):
                    log.info("dropping utterance, no gap in speech within %.0fs", self.max_wait_s)
                    u.done.set_result(False)
                    continue
                self._bot_started.clear()
                self._bot_stopped.clear()
                await self._sink(u.text)
                try:
                    await asyncio.wait_for(self._bot_started.wait(), self.start_timeout_s)
                    await asyncio.wait_for(self._bot_stopped.wait(), self.finish_timeout_s)
                    ok = True
                except asyncio.TimeoutError:
                    ok = self._bot_started.is_set()
                if not u.done.done():
                    u.done.set_result(ok)
            except asyncio.CancelledError:
                if not u.done.done():
                    u.done.set_result(False)
                raise
            except Exception:
                log.exception("speech sink failed")
                if not u.done.done():
                    u.done.set_result(False)
            finally:
                self._current = None
