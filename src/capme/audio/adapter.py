"""VoiceGateway adapter (design component 4; task 18.2; Req 4.1 to 4.9, D-12).

The adapter sits between the CAPME_Bridge and the vendored ``VoiceGateway``. It speaks the
verbatim ``bluf_headline`` of a released CSP, handles transcripts (stop and digest phrases),
``control`` pause/resume/stop, and reports speech timing to the audio client as ``notice``
events (D-12). It does not touch the vendored files: timing hooks wrap instance methods of the
gateway at ``attach`` time.

Not wired here (task 21.1): calling ``speak_csp`` on release, passing a ``forward`` callback
that reaches the Voice_Intent_Resolver, a ``cancel_turn`` callback that cancels the in-flight
LLM request, and honouring ``is_turn_closed`` before sending ``csp.ready`` or ``earcon.cue``.
"""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from collections.abc import Awaitable, Callable
from typing import Any, Protocol
from uuid import UUID

from pydantic import BaseModel

from capme.audio.vendor_loader import import_vendored
from capme.bridge.events import Notice
from capme.csp.models import CSP, RenderCell

log = logging.getLogger(__name__)

AUDIO_UNAVAILABLE = "AUDIO_UNAVAILABLE"
SPEECH_STARTED = "SPEECH_STARTED"
SPEECH_ENDED = "SPEECH_ENDED"
USER_TURN_STARTED = "USER_TURN_STARTED"

SPEAKING_CELLS = frozenset(
    {
        RenderCell.KINETIC_MOBILE,
        RenderCell.KINETIC_DESKTOP,
        RenderCell.GLANCEABLE_MOBILE,
        RenderCell.GLANCEABLE_DESKTOP,
    }
)
KINETIC_CELLS = frozenset({RenderCell.KINETIC_MOBILE, RenderCell.KINETIC_DESKTOP})
OPTIONS_SUFFIX = ":options"

# What the vendored pipeline.py reads from its ``bridge`` argument (checked by a unit test).
VOICE_BRIDGE_ATTRS = frozenset({"attach_voice", "voice", "_hangup_hook"})


class AudioBridge(Protocol):
    """The part of ``CapmeBridge`` the adapter uses."""

    async def send(self, conn: Any, type: str, payload: BaseModel) -> UUID: ...

    async def broadcast(self, session_id: UUID, type: str, payload: BaseModel) -> None: ...


class AudioClient(Protocol):
    """The part of ``ClientConnection`` the adapter uses."""

    @property
    def session_id(self) -> UUID: ...


class TranscriptLike(Protocol):
    text: str
    turn_seq: int
    during_bot: bool


Forward = Callable[[TranscriptLike, bool], Awaitable[None]]
CancelTurn = Callable[[UUID], Awaitable[None]]


class AudioAdapter:
    def __init__(
        self,
        bridge: AudioBridge,
        settings: object | None = None,
        *,
        forward: Forward | None = None,
        cancel_turn: CancelTurn | None = None,
    ) -> None:
        self._bridge = bridge
        self._settings = settings
        self._forward = forward
        self._cancel_turn = cancel_turn
        self._gw: Any = None
        self._client: AudioClient | None = None
        self._paused: set[UUID] = set()
        self._closed_turns: set[int] = set()
        self._fifo: deque[tuple[str, asyncio.Future[bool]]] = deque()
        self._speaking_key: str | None = None
        self._tasks: set[asyncio.Task[None]] = set()

    # --- wiring ---------------------------------------------------------------------------

    def bind(self, client: AudioClient | None) -> None:
        """Set the audio session client: where timing notices go and which session it is."""
        self._client = client

    async def attach(self, gw: Any) -> None:
        """Take over a ``VoiceGateway``: set its transcript callback and wrap three methods."""
        self._gw = gw
        self._fifo.clear()
        self._speaking_key = None
        gw.on_transcript = self.on_transcript
        self._wrap(gw, "user_started", self._after_user_started)
        self._wrap(gw, "bot_started", self._after_bot_started)
        self._wrap(gw, "bot_stopped", self._after_bot_stopped)

    def detach(self, gw: Any) -> None:
        if self._gw is gw:
            self._gw = None

    @staticmethod
    def _wrap(gw: Any, name: str, after: Callable[[], None]) -> None:
        original = getattr(gw, name)

        def wrapper(*args: Any, **kwargs: Any) -> Any:
            result = original(*args, **kwargs)
            after()
            return result

        setattr(gw, name, wrapper)

    # --- speaking -------------------------------------------------------------------------

    async def say(self, text: str, key: str) -> bool:
        """Queue ``text`` on the gateway. True once queued, False when audio is unavailable or
        the gateway raised. The SpeechQueue still decides when, and whether, it is spoken
        (gap detection and key deduplication are not changed)."""
        gw = self._gw
        if gw is None or not gw.connected:
            return False
        try:
            fut = gw.say(text, key)
        except Exception:
            log.exception("VoiceGateway.say failed")
            return False
        self._fifo.append((key, fut))
        return True

    async def interrupt(self) -> None:
        if self._gw is not None:
            await self._gw.interrupt()

    def is_bot_speaking(self) -> bool:
        return self._gw is not None and bool(self._gw.queue.bot_speaking)

    def current_turn_seq(self) -> int:
        return int(self._gw.turn_seq) if self._gw is not None else 0

    def is_turn_closed(self, turn_seq: int) -> bool:
        """True once a stop closed that turn: no further ``csp.ready`` or ``earcon.cue`` for it."""
        return turn_seq in self._closed_turns

    def is_paused(self, session_id: UUID) -> bool:
        return session_id in self._paused

    async def speak_csp(
        self, csp: CSP, audio_cell: RenderCell | None, *, session_id: UUID | None = None
    ) -> None:
        sid = session_id if session_id is not None else self._session_id()
        if sid is not None and sid in self._paused:  # Req 4.7
            return
        if audio_cell not in SPEAKING_CELLS:
            return
        projection = csp.spoken_projection
        key = str(csp.message_id)
        if projection.bluf_headline.strip():  # Req 4.3
            if not await self.say(projection.bluf_headline, key):  # verbatim (Req 4.2)
                await self._audio_unavailable(sid)  # Req 4.9
                return
        if audio_cell in KINETIC_CELLS and projection.voice_options_prompt.strip():
            if not await self.say(projection.voice_options_prompt, key + OPTIONS_SUFFIX):
                await self._audio_unavailable(sid)

    async def _audio_unavailable(self, session_id: UUID | None) -> None:
        if session_id is None:
            log.warning("audio unavailable and no session to notify")
            return
        await self._bridge.broadcast(session_id, "notice", Notice(code=AUDIO_UNAVAILABLE, text=""))

    # --- transcripts and control ----------------------------------------------------------

    async def on_transcript(self, transcript: TranscriptLike) -> None:
        speech = import_vendored("bridge.speech")
        if speech.is_stop_phrase(transcript.text):  # Req 4.6
            await self._stop(transcript.turn_seq)
            return
        if self._forward is not None:
            await self._forward(transcript, bool(speech.is_digest_request(transcript.text)))  # Req 4.8

    async def on_control(self, session_id: UUID, action: str) -> None:
        if action == "stop":
            await self._stop(self.current_turn_seq(), session_id)
        elif action == "pause":
            if session_id not in self._paused:
                self._paused.add(session_id)
                await self.interrupt()  # once, when the pause is received (Req 4.7)
        elif action == "resume":
            self._paused.discard(session_id)

    async def _stop(self, turn_seq: int, session_id: UUID | None = None) -> None:
        self._closed_turns.add(turn_seq)
        await self.interrupt()
        sid = session_id if session_id is not None else self._session_id()
        if self._cancel_turn is not None and sid is not None:
            await self._cancel_turn(sid)

    # --- D-12 timing notices --------------------------------------------------------------

    def _session_id(self) -> UUID | None:
        return self._client.session_id if self._client is not None else None

    def _notify(self, code: str, text: str) -> None:
        client = self._client
        if client is None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(self._send_notice(client, code, text))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _send_notice(self, client: AudioClient, code: str, text: str) -> None:
        try:
            await self._bridge.send(client, "notice", Notice(code=code, text=text))
        except Exception:
            log.exception("could not send %s", code)

    async def flush(self) -> None:
        """Wait for timing notices that are still being sent (tests, shutdown)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    def _after_user_started(self) -> None:
        self._notify(USER_TURN_STARTED, str(self.current_turn_seq()))

    def _after_bot_started(self) -> None:
        while self._fifo and self._fifo[0][1].done():
            self._fifo.popleft()
        if not self._fifo:
            return
        key = self._fifo[0][0]
        self._speaking_key = key
        self._notify(SPEECH_STARTED, key.removesuffix(OPTIONS_SUFFIX))

    def _after_bot_stopped(self) -> None:
        key, self._speaking_key = self._speaking_key, None
        if key is not None:
            self._notify(SPEECH_ENDED, key.removesuffix(OPTIONS_SUFFIX))


class VoiceBridgeShim:
    """What the vendored ``pipeline.py`` expects as ``bridge`` (``VOICE_BRIDGE_ATTRS``)."""

    def __init__(self, adapter: AudioAdapter) -> None:
        self._adapter = adapter
        self.voice: Any = None
        self._hangup_hook: Callable[[], Awaitable[None]] | None = None

    async def attach_voice(self, gw: Any) -> None:
        self.voice = gw
        await self._adapter.attach(gw)
