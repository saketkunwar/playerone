"""Pipecat adapter (pipecat-ai 1.12): Silero VAD -> Whisper -> [bridge] -> Kokoro, over SmallWebRTC.

There is no LLM in the pipeline. The user aggregator turns your speech into a user turn; BridgeProcessor
hands that text to the bridge (OpenCode) and swallows the frame. Replies come back by pushing
TTSSpeakFrame into the running task, one sentence at a time, through the SpeechQueue.

Written against the pipecat-ai 1.12 sources and import-checked, but NOT exercised with real audio in the
environment it was written in: first run it on your machine with a browser (see README, phase 1).
"""
from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any, Optional

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request

from ..bridge.speech import SpeechQueue
from .gateway import VoiceGateway

if TYPE_CHECKING:
    from ..bridge.core import Bridge
    from ..config import Config

log = logging.getLogger("voice_bridge.voice")

_WHISPER_ALIASES = {"distil-medium-en": "DISTIL_MEDIUM_EN", "distil-large-v2": "DISTIL_LARGE_V2", "tiny": "TINY",
                    "base": "BASE", "small": "SMALL", "medium": "MEDIUM", "large-v3": "LARGE",
                    "large-v3-turbo": "LARGE_V3_TURBO"}


def pipecat_available() -> bool:
    try:
        import pipecat.transports.smallwebrtc.transport  # noqa: F401
        return True
    except ImportError:
        return False


def _last_user_text(context: Any) -> str:
    for m in reversed(context.get_messages()):
        if isinstance(m, dict) and m.get("role") == "user":
            c = m.get("content")
            if isinstance(c, str):
                return c
            if isinstance(c, list):
                return " ".join(p.get("text", "") for p in c if isinstance(p, dict) and p.get("type") == "text")
    return ""


def _make_processor_class() -> type:
    from pipecat.frames.frames import (BotStartedSpeakingFrame, BotStoppedSpeakingFrame, InterruptionFrame,
                                        LLMContextFrame, UserStartedSpeakingFrame, UserStoppedSpeakingFrame)
    from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

    class BridgeProcessor(FrameProcessor):
        def __init__(self, gw: VoiceGateway, **kw: Any):
            super().__init__(**kw)
            self.gw = gw

        async def process_frame(self, frame: Any, direction: Any) -> None:
            await super().process_frame(frame, direction)
            if isinstance(frame, LLMContextFrame):
                # User turns arrive via the aggregator's on_user_turn_message_added event, never
                # from context frames (sending from both would double every turn).
                try:
                    frame.context.set_messages([])          # we keep our own history (OpenCode's session)
                except Exception:
                    pass
                return                                         # swallow: nothing downstream wants a context
            if isinstance(frame, UserStartedSpeakingFrame) and direction == FrameDirection.DOWNSTREAM:
                self.gw.user_started()
            elif isinstance(frame, UserStoppedSpeakingFrame) and direction == FrameDirection.DOWNSTREAM:
                self.gw.user_stopped()
            elif isinstance(frame, BotStartedSpeakingFrame):
                self.gw.bot_started()
            elif isinstance(frame, BotStoppedSpeakingFrame):
                self.gw.bot_stopped()
            elif isinstance(frame, InterruptionFrame):
                await self.gw.user_interrupted()
            await self.push_frame(frame, direction)

    return BridgeProcessor


def _build_stt(cfg: "Config") -> Any:
    s = cfg.voice.stt
    if s.kind == "openai_compat":                       # "your STT server": any OpenAI-compatible /audio/transcriptions
        from pipecat.services.openai.stt import OpenAISTTService
        return OpenAISTTService(api_key=s.api_key, base_url=s.base_url, model=s.model)
    from pipecat.services.whisper.stt import Model, WhisperSTTService
    member = _WHISPER_ALIASES.get(s.model)
    return WhisperSTTService(model=Model[member] if member else s.model,
                             device=s.device, compute_type=s.compute_type)


async def run_call(bridge: "Bridge", cfg: "Config", connection: Any) -> None:
    from pipecat.audio.vad.silero import SileroVADAnalyzer
    from pipecat.audio.vad.vad_analyzer import VADParams
    from pipecat.frames.frames import InterruptionFrame, TTSSpeakFrame
    from pipecat.pipeline.pipeline import Pipeline
    from pipecat.pipeline.runner import PipelineRunner
    from pipecat.pipeline.task import PipelineParams, PipelineTask
    from pipecat.processors.aggregators.llm_context import LLMContext
    from pipecat.processors.aggregators.llm_response_universal import (
        LLMContextAggregatorPair, LLMUserAggregatorParams, UserTurnStrategies)
    from pipecat.transports.base_transport import TransportParams
    from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport
    from pipecat.turns.user_start.min_words_user_turn_start_strategy import MinWordsUserTurnStartStrategy

    from .direct_tts import make_processor_class as make_tts_class

    holder: dict[str, Any] = {}

    async def sink(text: str) -> None:
        await holder["task"].queue_frame(TTSSpeakFrame(text, append_to_context=False))

    # NOTE: no on_interrupt re-queue. An InterruptionFrame reaching BridgeProcessor already
    # cancels in-flight speech (direct_tts generation guard); re-queueing another one here
    # feeds it straight back into the processor -> infinite interruption storm (46k frames
    # observed) that saturates the pipeline worker and drops all later speech.
    sp = cfg.speech
    gw = VoiceGateway(SpeechQueue(sink, gap_s=sp.gap_s, max_wait_s=sp.max_wait_for_gap_s))
    transport = SmallWebRTCTransport(webrtc_connection=connection,
                                     params=TransportParams(audio_in_enabled=True, audio_out_enabled=True))
    tts = make_tts_class()(voice=cfg.voice.tts.voice)
    context = LLMContext()
    turn_strategies = UserTurnStrategies(
        start=[MinWordsUserTurnStartStrategy(min_words=max(1, cfg.voice.min_interrupt_words))])
    aggregators = LLMContextAggregatorPair(context, user_params=LLMUserAggregatorParams(
        vad_analyzer=SileroVADAnalyzer(params=VADParams(stop_secs=cfg.voice.vad_stop_secs)),
        user_turn_strategies=turn_strategies))

    @aggregators.user().event_handler("on_user_turn_message_added")
    async def _forward_user_turn(agg: Any, message: Any) -> None:
        # The one reliable transcript path: the aggregator's own finalized user text.
        content = (getattr(message, "content", None) or "").strip()
        if content:
            await gw.transcript(content)
    processor_cls = _make_processor_class()
    processor = processor_cls(gw)
    pipeline = Pipeline([transport.input(), _build_stt(cfg), aggregators.user(), processor, tts, transport.output()])
    task = PipelineTask(pipeline, params=PipelineParams(), idle_timeout_secs=None)   # a long agent run is not idleness
    holder["task"] = task

    @transport.event_handler("on_client_connected")
    async def _connected(_t: Any, _c: Any) -> None:
        gw.client_connected()
        await bridge.attach_voice(gw)
        log.info("voice call connected")
        if cfg.voice.greeting.strip():
            gw.say(cfg.voice.greeting.strip())   # greet immediately; reply speech follows transcripts

    @transport.event_handler("on_client_disconnected")
    async def _disconnected(_t: Any, _c: Any) -> None:
        log.info("voice call ended")
        await gw.client_disconnected()
        if bridge.voice is gw:
            bridge.voice = None
        await task.cancel()

    await PipelineRunner(handle_sigint=False).run(task)


def register_voice_routes(app: FastAPI, bridge: "Bridge", cfg: "Config", auth: Any) -> bool:
    """POST/PATCH /api/offer: SmallWebRTC signalling, the endpoint the Pipecat client SDKs expect."""
    if not cfg.voice.enabled:
        return False
    if not pipecat_available():
        log.warning("pipecat-ai is not installed: voice is off (pip install 'voice-bridge[voice]')")

        @app.post("/api/offer", dependencies=[Depends(auth)])
        async def _no_voice() -> None:
            raise HTTPException(503, "voice is not installed on this server")
        return False

    from pydantic import BaseModel  # noqa: F401  (kept: documents the wire shapes below)

    class OfferIn(BaseModel):
        # Wire shape mirror of SmallWebRTCRequest (a plain class FastAPI won't parse from JSON).
        sdp: str
        type: str = "offer"
        pc_id: Optional[str] = None
        restart_pc: Optional[bool] = None

    class IceIn(BaseModel):
        candidate: str = ""
        sdp_mid: str = ""
        sdp_mline_index: int = 0

    class PatchIn(BaseModel):
        pc_id: str
        candidates: list[IceIn] = []

    from pipecat.transports.smallwebrtc.connection import IceServer
    from pipecat.transports.smallwebrtc.request_handler import (ConnectionMode, SmallWebRTCPatchRequest,
                                                                SmallWebRTCRequest, SmallWebRTCRequestHandler)
    handler = SmallWebRTCRequestHandler(ice_servers=[IceServer(urls=u) for u in cfg.voice.ice_servers] or None,
                                        connection_mode=ConnectionMode.MULTIPLE)
    state: dict[str, Optional[asyncio.Task]] = {"call": None}

    @app.post("/api/offer", dependencies=[Depends(auth)])
    async def offer(http_request: Request, background: BackgroundTasks):
        # Parsed manually: SmallWebRTCRequest is a plain class, FastAPI maps it to query params.
        from pipecat.transports.smallwebrtc.request_handler import SmallWebRTCRequest
        try:
            data = await http_request.json()
        except Exception:
            raise HTTPException(422, "offer body must be JSON")
        try:
            request = SmallWebRTCRequest.from_dict(data if isinstance(data, dict) else {})
        except TypeError as e:
            raise HTTPException(422, f"bad offer shape: {e}")

        async def on_connection(connection: Any) -> None:
            prev = state["call"]
            if prev and not prev.done():          # one user, one call: a new call replaces a stale one
                prev.cancel()
            state["call"] = asyncio.ensure_future(run_call(bridge, cfg, connection))
        return await handler.handle_web_request(request=request, webrtc_connection_callback=on_connection)

    @app.patch("/api/offer", dependencies=[Depends(auth)])
    async def ice_patch(http_request: Request):
        from pipecat.transports.smallwebrtc.request_handler import IceCandidate, SmallWebRTCPatchRequest
        try:
            data = await http_request.json()
        except Exception:
            raise HTTPException(422, "patch body must be JSON")
        if not isinstance(data, dict) or "pc_id" not in data:
            raise HTTPException(422, "patch needs pc_id + candidates")
        cands = data.get("candidates") or []
        request = SmallWebRTCPatchRequest(
            pc_id=data["pc_id"],
            candidates=[IceCandidate(candidate=c.get("candidate", ""), sdp_mid=c.get("sdp_mid", ""),
                                     sdp_mline_index=c.get("sdp_mline_index", 0))
                        for c in cands if isinstance(c, dict)])
        await handler.handle_patch_request(request)
        return {"status": "success"}

    async def _hangup_current_call() -> None:
        """Server-side hangup (user said goodbye): cancel the running call task."""
        gw = bridge.voice
        call = state.get("call")
        if call is not None and not call.done():
            call.cancel()
            try:
                await call
            except (asyncio.CancelledError, Exception):
                pass
        if gw is not None:
            await gw.client_disconnected()
            if bridge.voice is gw:
                bridge.voice = None

    bridge._hangup_hook = _hangup_current_call

    try:   # Pipecat's own prebuilt browser page, used as the phase-1 test page (we write no frontend)
        from pipecat_ai_small_webrtc_prebuilt.frontend import SmallWebRTCPrebuiltUI
        app.mount("/prebuilt", SmallWebRTCPrebuiltUI)
    except ImportError:
        log.info("pipecat-ai-small-webrtc-prebuilt not installed; no browser test page at /prebuilt")
    return True
