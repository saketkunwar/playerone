"""Transport-agnostic voice gateway. The Pipecat adapter (voice/pipeline.py) feeds it events;
the bridge talks only to this class, so everything above it is testable without audio."""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Awaitable, Callable, Optional

from ..bridge.speech import SpeechQueue

log = logging.getLogger("voice_bridge.voice")


@dataclass
class Transcript:
    text: str
    turn_seq: int            # which user turn this came from (increments each time the user starts speaking)
    during_bot: bool = False  # the turn started while the bot was still speaking (barge-in or echo)


class VoiceGateway:
    def __init__(self, queue: SpeechQueue):
        self.queue = queue
        self.connected = False
        self.turn_seq = 0
        self._turn_during_bot = False
        self._t_user_stop: Optional[float] = None
        self.last_ttfa_ms: Optional[float] = None
        self.on_transcript: Optional[Callable[[Transcript], Awaitable[None]]] = None

    # ---- bridge-facing
    def say(self, text: str, key: Optional[str] = None) -> "asyncio.Future[bool]":
        if not self.connected:
            f: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
            f.set_result(False)
            return f
        return self.queue.say(text, key)

    async def interrupt(self) -> None:
        await self.queue.interrupt()

    # ---- adapter-facing
    def client_connected(self) -> None:
        self.connected = True
        self.queue.start()

    async def client_disconnected(self) -> None:
        self.connected = False
        await self.queue.interrupt()
        await self.queue.stop()

    def user_started(self) -> None:
        self.turn_seq += 1
        self._turn_during_bot = self.queue.bot_speaking
        self.queue.set_user_speaking(True)

    def user_stopped(self) -> None:
        self._t_user_stop = time.monotonic()
        self.queue.set_user_speaking(False)

    def bot_started(self) -> None:
        if self._t_user_stop is not None:   # time to first audio: end of your speech -> first sound back
            self.last_ttfa_ms = (time.monotonic() - self._t_user_stop) * 1000
            log.info("time_to_first_audio_ms=%.0f", self.last_ttfa_ms)
            self._t_user_stop = None
        self.queue.bot_started()

    def bot_stopped(self) -> None:
        self.queue.bot_stopped()

    async def user_interrupted(self) -> None:
        """The user talked over the bot: drop everything queued."""
        await self.queue.interrupt()

    async def transcript(self, text: str) -> None:
        if text.strip() and self.on_transcript:
            await self.on_transcript(Transcript(text.strip(), self.turn_seq, self._turn_during_bot))
