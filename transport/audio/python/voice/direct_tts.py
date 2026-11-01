"""Reply speech without the pipeline TTS service.

KokoroTTSService silently drops reply audio in live calls (starts generation,
then yields nothing, no error). The direct kokoro_onnx call behind POST /tts
works every time, so call speech goes through that exact path: synthesize the
whole utterance in an executor thread, then push raw audio frames downstream.
Single-shot suits summary mode (replies are <220 chars); streaming gains
nothing here. Barge-in drops the result if a newer utterance supersedes it.
"""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any, Optional

log = logging.getLogger("voice_bridge.direct_tts")

NATIVE_RATE = 24000   # kokoro-onnx output; matches the SmallWebRTC output track
_workers: dict[tuple[str, str, str], Any] = {}


def _render(text: str, voice: str, model_path: str, voices_path: str) -> bytes:
    """Blocking synthesis via the isolated worker (timeout+respawn inside).
    Runs in an executor thread; never raises (b"" means skipped)."""
    from .tts_worker import TtsWorker
    key = (model_path, voices_path, voice)
    worker = _workers.get(key)
    if worker is None:
        worker = _workers[key] = TtsWorker(model_path, voices_path, voice)
    return worker.synthesize(text)


def default_paths() -> tuple[str, str]:
    from pipecat.services.kokoro.tts import KOKORO_CACHE_DIR
    d = Path(KOKORO_CACHE_DIR)
    return str(d / "kokoro-v1.0.onnx"), str(d / "voices-v1.0.bin")


def make_processor_class() -> type:
    from pipecat.frames.frames import InterruptionFrame, TTSAudioRawFrame, TTSSpeakFrame
    from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

    class DirectKokoroSpeech(FrameProcessor):
        def __init__(self, voice: str, model_path: Optional[str] = None,
                     voices_path: Optional[str] = None, **kw: Any):
            super().__init__(**kw)
            self._voice = voice
            if model_path is None or voices_path is None:
                model_path, voices_path = default_paths()
            self._model_path, self._voices_path = model_path, voices_path
            self._generation = 0

        async def process_frame(self, frame: Any, direction: Any) -> None:
            await super().process_frame(frame, direction)
            if isinstance(frame, InterruptionFrame):
                log.info("direct_tts: interruption, generation %d -> %d", self._generation, self._generation + 1)
                self._generation += 1   # in-flight synthesis result gets dropped below
            elif isinstance(frame, TTSSpeakFrame):
                await self._speak(frame.text)
                return                  # consumed, like a TTS service: audio frames carry it onward
            await self.push_frame(frame, direction)

        async def _speak(self, text: str) -> None:
            text = (text or "").strip()
            if not text:
                return
            gen = self._generation
            log.info("direct_tts: synthesizing %.60r", text)
            try:
                loop = asyncio.get_running_loop()
                audio = await loop.run_in_executor(
                    None, _render, text[:500], self._voice, self._model_path, self._voices_path)
            except asyncio.CancelledError:
                log.info("direct_tts: synthesis task CANCELLED for %.40r", text)
                raise
            except Exception:
                log.exception("direct kokoro synthesis failed")
                return
            log.info("direct_tts: synthesized %d bytes (superseded=%s)", len(audio), gen != self._generation)
            if gen != self._generation:
                return   # superseded by barge-in while synthesizing
            if not audio:
                log.warning("direct kokoro returned no audio for %r", text[:60])
                return
            await self.push_frame(
                TTSAudioRawFrame(audio=audio, sample_rate=NATIVE_RATE, num_channels=1),
                FrameDirection.DOWNSTREAM)
            log.info("direct_tts: audio pushed downstream")

    return DirectKokoroSpeech
