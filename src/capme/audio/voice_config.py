"""Voice configuration for the vendored pipeline (design D-11; task 18.1).

``CapmeVoiceConfig`` supplies exactly the attributes ``transport/audio/python/voice/pipeline.py``
reads from its ``cfg`` argument. ``voice.greeting`` is always empty so every utterance passes
through the adapter's FIFO, and ``speech.gap_s`` is always 0.6 s (Req 4.4).

Secrets: the STT API key is read from the environment variable ``CAPME_STT_API_KEY`` by
``from_env``. It is never stored in code or logged, and is hidden from ``repr``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

GAP_S = 0.6
DEFAULT_MAX_WAIT_FOR_GAP_S = 20.0
_TRUE = frozenset({"1", "true", "yes", "on"})
_FALSE = frozenset({"0", "false", "no", "off"})


@dataclass(frozen=True)
class SttConfig:
    kind: Literal["local_whisper", "openai_compat"] = "local_whisper"
    model: str = "distil-medium-en"
    base_url: str = ""
    api_key: str = field(default="", repr=False)
    device: str = "auto"
    compute_type: str = "default"


@dataclass(frozen=True)
class TtsConfig:
    voice: str = "af_heart"


@dataclass(frozen=True)
class VoiceSection:
    enabled: bool = True
    stt: SttConfig = field(default_factory=SttConfig)
    tts: TtsConfig = field(default_factory=TtsConfig)
    min_interrupt_words: int = 2
    vad_stop_secs: float = 0.6
    ice_servers: tuple[str, ...] = ()
    greeting: str = field(default="", init=False)


@dataclass(frozen=True)
class SpeechSection:
    max_wait_for_gap_s: float = DEFAULT_MAX_WAIT_FOR_GAP_S
    gap_s: float = field(default=GAP_S, init=False)


@dataclass(frozen=True)
class CapmeVoiceConfig:
    voice: VoiceSection = field(default_factory=VoiceSection)
    speech: SpeechSection = field(default_factory=SpeechSection)

    @classmethod
    def from_env(cls, environ: Mapping[str, str]) -> CapmeVoiceConfig:
        """Build the config from ``CAPME_VOICE_ENABLED``, ``CAPME_STT_KIND``, ``CAPME_STT_MODEL``,
        ``CAPME_STT_BASE_URL``, ``CAPME_STT_API_KEY`` and ``CAPME_TTS_VOICE``. Unset names keep
        their defaults. A bad value raises ``ValueError`` naming the variable, not its value."""
        stt_defaults = SttConfig()
        raw_kind = environ.get("CAPME_STT_KIND", stt_defaults.kind)
        kind: Literal["local_whisper", "openai_compat"]
        if raw_kind == "local_whisper":
            kind = "local_whisper"
        elif raw_kind == "openai_compat":
            kind = "openai_compat"
        else:
            raise ValueError("CAPME_STT_KIND must be local_whisper or openai_compat")
        stt = SttConfig(
            kind=kind,
            model=environ.get("CAPME_STT_MODEL", stt_defaults.model),
            base_url=environ.get("CAPME_STT_BASE_URL", stt_defaults.base_url),
            api_key=environ.get("CAPME_STT_API_KEY", ""),
        )
        flag = environ.get("CAPME_VOICE_ENABLED")
        enabled = True
        if flag is not None:
            lowered = flag.strip().lower()
            if lowered in _TRUE:
                enabled = True
            elif lowered in _FALSE:
                enabled = False
            else:
                raise ValueError("CAPME_VOICE_ENABLED must be a boolean")
        tts = TtsConfig(voice=environ.get("CAPME_TTS_VOICE", TtsConfig().voice))
        return cls(voice=VoiceSection(enabled=enabled, stt=stt, tts=tts))
