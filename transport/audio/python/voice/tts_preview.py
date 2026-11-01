"""Server-rendered speech preview: POST /tts {text} -> WAV bytes (Kokoro, same voice as calls).

Lets the console play agent replies with the pro voice when there is no live
voice call (e.g. no mic). Text is capped so synthesis stays fast.
"""
from __future__ import annotations

import io
import logging
import wave
from typing import TYPE_CHECKING

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from ..config import Config

log = logging.getLogger("voice_bridge.tts")

MAX_CHARS = 500
_tts = None


class TtsIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


def _engine(voice: str):
    global _tts
    if _tts is not None:
        return _tts
    try:
        from kokoro_onnx import Kokoro
        from pipecat.services.kokoro.tts import KOKORO_CACHE_DIR
    except ImportError:
        raise HTTPException(503, "voice is not installed on this server")
    d = KOKORO_CACHE_DIR
    try:
        _tts = Kokoro(str(d / "kokoro-v1.0.onnx"), str(d / "voices-v1.0.bin"))
    except Exception as e:
        log.warning("kokoro load failed: %s", e)
        raise HTTPException(503, f"voice model unavailable: {e}")
    return _tts


def tts_router(cfg: "Config", auth) -> APIRouter:
    r = APIRouter()

    @r.post("/tts", dependencies=[Depends(auth)])
    async def tts(body: TtsIn):
        from fastapi.responses import Response
        text = " ".join(body.text.split())[:MAX_CHARS]
        if not text:
            raise HTTPException(400, "empty text")
        try:
            samples, sr = _engine(cfg.voice.tts.voice).create(text, voice=cfg.voice.tts.voice, lang="en-us")
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(500, f"synthesis failed: {e}")
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(int(sr))
            w.writeframes((samples * 32767).astype("<i2").tobytes())
        return Response(content=buf.getvalue(), media_type="audio/wav")

    return r
