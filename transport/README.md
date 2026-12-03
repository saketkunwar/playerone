# transport/

Vendored audio transport layer — copied from Bhasmasur on 2026-10-31. Bhasmasur is the author's own earlier project;
this folder is covered by the repository's Apache-2.0 license.
Bhasmasur is unlinked from the workspace; these files are the canonical source
going forward. CAPME owns them.

## What lives here

```
transport/audio/
  python/
    speech.py              # SpeechQueue, SentenceChunker, HeuristicSummarizer, is_stop_phrase()
    config.example.yaml    # voice/VAD/TTS config reference
    voice/
      gateway.py           # VoiceGateway — transport-agnostic bridge between Pipecat and SpeechQueue
      pipeline.py          # Pipecat adapter: Silero VAD → Whisper → BridgeProcessor → Kokoro TTS
      direct_tts.py        # kokoro_onnx synthesis path (bypasses live-call hang bug)
      tts_worker.py        # Isolated Kokoro worker process with timeout + respawn
      tts_preview.py       # TTS preview endpoint
      __init__.py
  android/
    voice/
      BridgeRtcClient.kt   # Full-duplex WebRTC: POST /api/offer + PATCH trickle ICE, hardware AEC
      VoiceCallService.kt  # Foreground service: mute, PTT, speaker, waveform animation
    telecom/               # Android Telecom API integration (call manager, connection service)
    data/
      remote/              # Retrofit API client + API service interface
      model/               # Wire model data classes (SDP, ICE, Attachments)
```

## Usage contract from CAPME's perspective

CAPME treats this layer as a **dependency service**, not as infrastructure it
owns architecturally:

| CAPME needs | Transport provides | Interface |
|---|---|---|
| Speak `bluf_headline` to user | `VoiceGateway.say(text, key)` | Python async |
| Interrupt current utterance | `VoiceGateway.interrupt()` | Python async |
| Receive ASR transcript | `VoiceGateway.on_transcript` callback | `Transcript(text, turn_seq, during_bot)` |
| Full-duplex WebRTC on Android | `BridgeRtcClient.join(baseUrl, token)` | Kotlin suspend |
| Mute / PTT / speaker state | `VoiceCallService.voiceState` StateFlow | Kotlin Flow |

Everything above `VoiceGateway` (CSP compilation, Jev routing, formal verifiers,
HITL gate, wire protocol) is CAPME-native code, not this layer.

## Do not modify

These files are a reference copy. Before modifying, open a task in tasks.md
tagged `transport-layer` so the change is tracked. The hardened verification
pipeline treats this layer as Tier 1 (stateless adapter glue) — no Tier 2
PBT harness required unless a security-relevant change is made to the TTS path.
