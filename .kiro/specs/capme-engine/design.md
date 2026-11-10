# Design Document: CAPME Engine

## Overview

CAPME (Context-Adaptive Presentation & Modality Engine) turns every language-model response into a schema-validated Canonical Semantic Payload (CSP), enriches it with deterministic epistemic checks, and projects it onto one of six Render_Cells (3 Cognitive_Modes × 2 Device_Classes). The backend owns generation, verification, risk gating, memory, and learning. The two clients (Desktop_Client web app and Android_App) own rendering, earcons, mode detection, and, on the phone, affect sensing.

CAPME is a native stack. The only reused code is the vendored audio transport in `transport/` (Req intro, Req 4). Per `transport/README.md`, CAPME treats that layer as a dependency service:

| CAPME needs | Vendored component | Interface used by CAPME |
|---|---|---|
| Speak `bluf_headline` | `VoiceGateway.say(text, key)` | Python async, returns `Future[bool]` |
| Interrupt current utterance | `VoiceGateway.interrupt()` | Python async |
| Receive ASR transcript | `VoiceGateway.on_transcript` | `Transcript(text, turn_seq, during_bot)` |
| Gap detection, barge-in, dedupe by key | `SpeechQueue` (0.6 s gap) | used unmodified (Req 4.4) |
| Stop and digest matchers | `is_stop_phrase()`, `is_digest_request()` in `speech.py` | pure functions |
| Pipecat pipeline (Silero VAD → Whisper → Kokoro over SmallWebRTC) | `voice/pipeline.py` `register_voice_routes`, `run_call` | `POST/PATCH /api/offer` |
| Android full-duplex WebRTC | `BridgeRtcClient.join(baseUrl, token)` | Kotlin suspend |
| Mute / PTT / speaker state | `VoiceCallService.voiceState` | `StateFlow<LiveVoiceState>` |
| Android call integration | `telecom/*` | Android Telecom API |
| Android WebSocket with reconnect | `VoiceBridgeWebSocket` | Kotlin, see D-9 |

Everything above `VoiceGateway` (CSP compilation, Jev routing, formal verifiers, HITL gate, Wire_Protocol semantics) is CAPME-native code.

### Key design decisions

| ID | Decision | Rationale | Traces to |
|---|---|---|---|
| D-1 | Python 3.12 backend on FastAPI + asyncio | The vendored Pipecat pipeline and `VoiceGateway` are Python and must run in-process with the CAPME_Bridge. | Req 4 |
| D-2 | The backend pre-assigns `message_id` per user turn and the LLM must echo it | `message_id` is streamed after `epistemic_summary`, but the draft `earcon.cue` needs it first. Reusing one id across retries of a turn lets the verified cue supersede the draft through `(message_id, cue)` dedupe. | Req 1.4, 1.5, 2.6, 2.8, 9.10 |
| D-3 | Hand-written incremental JSON scanner emits each completed top-level field | Allows per-field validation before release and extraction of `earcon_cue` from the first few tokens. | Req 2.4–2.7 |
| D-4 | Graph_Pruner, Viewport_Verifier, and Presentation_Compiler run on the clients, implemented twice (TypeScript, Kotlin) from one rendering spec and tested against the same JSON fixtures | The compiler is client-side by definition and needs the live viewport; the 1 ms budgets rule out a backend round trip. Shared fixtures keep the two ports equivalent. | Req 6, 7, 8 |
| D-5 | Kinetic Render_Cells are realised by a backend `KineticRenderer` | In Kinetic mode every output is speech, and speech is produced by `VoiceGateway` on the backend. | Req 6.4, 6.5 |
| D-6 | Claim derivation = Jev Bool `span_entails_claim` per (proposition, span) + deterministic set logic | Jev returns classifications only; set containment and every threshold stay in deterministic code. | Req 11.1–11.7, 21.20 |
| D-7 | Mutation_Risk_Gate is a pure function of the proposal, its classification, Critical_Scopes, and the Render_Cell | No affect or mood input can reach the risk path, and the function is directly property-testable. | Req 13.5, 13.6, 16.15 |
| D-8 | L3 and L4 are two SQLite files; no vector DB in v1 | Single user, keyed and time-range lookups, and FTS5 for source retrieval meet the 50 ms / 200 ms budgets without another service. | Req 20.6, 20.7, 20.9 |
| D-9 | Android keeps `VoiceBridgeWebSocket` for socket and reconnect, with a CAPME `WireSession` layer on top for journal, dedupe, and validation, plus one small `transport-layer` task | The vendored client acks every Moshi-parsable envelope (including `ack`) before validation and journals only unsent messages. Req 3.4, 3.5, and 3.12 need caller-controlled acks and raw access. | Req 3.4–3.12, 4.10 |
| D-10 | All CAPME code, including the Desktop_Client and Android_App, lives under `src/` | The PostTaskExec_Hook fails any Builder change outside `src/` and `tests/unit/`. | Req 24.24 |
| D-11 | Vendored Python is loaded through an import shim, not edited | `pipeline.py` uses package-relative imports (`..bridge.speech`, `..config`) from its original repo. A loader that registers a `voice_bridge` package in `sys.modules` satisfies them without touching `transport/`. | Req 4.4, 4.10 |
| D-12 | Speech start/stop and user-turn timing reach clients as `notice` events with codes `SPEECH_STARTED`, `SPEECH_ENDED`, `USER_TURN_STARTED`, `CLARIFICATION` | Keeps the Wire_Protocol catalogue of Req 3.2 unchanged while giving clients the timing they need for node pulsing and the phone affect formulas. | Req 3.2, 10.5, 16.1 |

### Design extensions flagged for review

These are additions the requirements do not forbid but do not name. Each is the smallest change that makes a requirement implementable.

| Extension | Needed for |
|---|---|
| Optional node fields `label`, `concept_key`, `valid_from`, `valid_to`; optional edge `kind` (`DEFAULT` or `PRECEDES`) | Display text, L2 salience keys (Req 18.3), Allen labels on TEMPORAL_TIMELINE bridges (Req 7.8), `precedes` edges (Req 12.5) |
| Optional top-level CSP field `glossary` (list of {`concept_key`, `definition`} with at most 25 words each) | A place for the definitions requested under Req 18.7 |
| Optional claim field `confidence` (computed by the pipeline; any LLM value discarded) | The "confidence values" in the truth-bearing state of Req 17.6 and 17.13 |
| REST endpoints for pin, resolve, reconciliation accept/decline, policy revert, interactions, sources | Actions the Wire_Protocol catalogue does not carry (Req 14.5, 14.10, 17.12, 19.7, 19.8) |

## Design Amendment A (supersedes conflicting text)

Where any later section conflicts with this amendment or with requirements.md, requirements.md and this amendment win; detailed sections are updated during implementation.

**Superseded design → current rule**

| Superseded design | Current rule |
|---|---|
| V-1 agent loops inside `capme_verification` calling the Anthropic API | Verifier_Compiler, Builder, Vanilla_Baseline_Agent, and Arbiter_Agent are separate Kiro Agent_Steps; `capme_verification` and hooks make no LLM calls; no `ANTHROPIC_API_KEY` for verification (Req 24.34) |
| `generate_locked_harness` | Verifier_Compiler Agent_Step writes the harness; `lock_harness` only hashes and locks it (Req 24.3, 24.19) |
| `invoke_arbiter` | Arbiter_Agent Agent_Step edits files; `record_arbiter_resolution` validates and records (Req 24.9, 24.27–24.29) |
| `agent_model == builder_model` | Three declared models, all different: `VERIFICATION_BUILDER_MODEL` = Claude Sonnet 5.5 (medium) for Builder and Vanilla_Baseline_Agent, `VERIFICATION_VERIFIER_MODEL` = GPT-5.6 Luna, `VERIFICATION_ARBITER_MODEL` = Claude Opus (Req 24.32, 24.35, 24.36) |
| Vanilla run inside PostTaskExec | Vanilla suite written by its own Agent_Step after the build steps; then `run_vanilla_baseline` and the vanilla Mutation_Gate (Req 24.37, 24.38, 26.1) |
| Arbiter BOTH keeps harness edits | BOTH discards Arbiter edits under `tests/properties/` and regenerates via a new Verifier_Compiler Agent_Step (Req 24.28) |
| Langfuse traces per LLM call with token cost | One trace per Agent_Step and per deterministic stage; token/cost null unless Kiro exposes them (Req 24.8, 24.22) |
| Claim downgrade on any low-entailment citation | Drop that citation and judge on the remaining ones; SPECULATIVE only if none remain (Req 11.2) |

**Orchestration (Req 24.37, 24.39).** v1 uses Kiro spec tasks with the PreTaskExec/PostTaskExec hooks. Each Tier 2 feature is three tasks in order:

1. (a) Write locked tests [Verifier model].
2. (b) Implement [Builder model].
3. (c) Write vanilla tests [Builder model].

An arbiter task [Arbiter model] runs on demand after the third FAILED. The operator selects the model in Kiro's model picker per task; hooks cannot detect the model, so the log records the declared model. A `PreToolUse` hook denies writes under `tests/properties/` except during (a)-type tasks (Req 24.40). Migrating to Kiro Workflows later needs no requirement change (Req 24.39).

## Technology Stack

| Area | Choice | Rationale |
|---|---|---|
| Backend runtime | Python 3.12, asyncio, FastAPI, uvicorn (with `websockets`) | D-1. FastAPI already hosts the vendored `/api/offer` routes. |
| Schemas | pydantic v2 models for CSP, Wire_Protocol, ledger, feedback | One model per contract gives validation, JSON Schema export (used in the LLM system prompt), and canonical serialization (Req 1.21, 1.22, 3.13). |
| L1 memory | In-process `dict`s keyed by `session_id` (backend); Kotlin in-memory state holders (phone) | Req 20.1: cleared on session end; ≤ 5 ms. |
| L2 memory | Android Room (SQLite) database `capme_l2.db` | Req 20.2: survives restart; ≤ 20 ms. |
| L3 memory | SQLite in WAL mode via `aiosqlite`, file `data/capme_l3.db` | Req 20.6: durable, transactional state transitions (ledger guard, journal), ≤ 50 ms. |
| L4 memory | Second SQLite database `data/capme_l4.db` (WAL) with FTS5 | Req 20.7. Bi-temporal spans need range queries on (`entity_key`, `claim_predicate`), which B-tree indexes serve directly. Source retrieval in v1 is lexical over a single user's corpus, which FTS5 (BM25) handles. A vector DB would add a service, a model dependency, and an operational surface for no v1 requirement. Revisit if semantic retrieval is added. |
| LLM | `LLMProvider` protocol; `AnthropicProvider` on the official `anthropic` Python SDK with `messages.stream` | Req 2.1, 2.2. Model from `CAPME_LLM_MODEL`, max tokens from `CAPME_LLM_MAX_TOKENS` (default 4096). |
| Jev_Classifier | `httpx.AsyncClient` to `{OLLAMA_HOST}/v1/systemone`, model `tev1` | Req 21.7. Request body `{model, state, questions}`; question types `choice`, `score`, `noul` ([Databricks System One reference](https://learn.microsoft.com/azure/databricks/machine-learning/model-serving/query-systemone-models)). |
| Desktop_Client | TypeScript 5, React 18, Vite; Web Audio API; IndexedDB for the client journal | Req 9.2, 22. Built to static assets served by FastAPI. |
| Android_App | Kotlin 2, Jetpack Compose, OkHttp, Moshi, Room, Google Play Services Activity Recognition (Transition API), `AudioTrack` | Req 5, 9.1, 16. Reuses the vendored Kotlin sources unmodified except for the D-9 `transport-layer` task. |
| Property testing (Part 2 detail) | Hypothesis (Python), fast-check (TypeScript), Kotest property (Kotlin) | Req 24.29 |

### Android package constraint

The vendored Kotlin sources are in package `com.example` and reference `com.example.MainActivity` and `com.example.ui.call.IncomingCallActivity`. The Android_App therefore uses Kotlin namespace `com.example` (application id `ai.capme.android`), provides those two activities, and puts CAPME code under `com.example.capme.*`. The vendored directory is added as an extra source set (`sourceSets["main"].kotlin.srcDir("../../../transport/audio/android")`) so it compiles unmodified. The backend implements only the parts of the vendored `VoiceBridgeApiService` that `BridgeRtcClient` calls (`POST /api/offer`, `PATCH /api/offer`).

### D-9 `transport-layer` change to `VoiceBridgeWebSocket`

One task tagged `transport-layer` makes these backward-compatible changes and nothing else:

1. Constructor flag `autoAck: Boolean = true`. CAPME passes `false` and acks after envelope-shape validation (Req 3.4, 3.12).
2. `incomingRaw: SharedFlow<String>` emitting each received text frame before Moshi parsing, so defaults such as `ts = now()` cannot mask a missing field (Req 3.12).
3. Never auto-ack an envelope whose `type` is `ack` (Req 3.4).
4. `fun send(envelope: Envelope): Boolean` overload so the caller controls `id` for journaling (Req 3.5).

### Repository layout

```
playerone/
├── src/
│   ├── capme/                      # backend (Python package)
│   │   ├── app.py                  # FastAPI factory, lifespan (startup checks, warm-up)
│   │   ├── main.py                 # uvicorn entry: bind resolution, TLS
│   │   ├── config.py               # Settings (env + secrets file)
│   │   ├── csp/                    # models.py, validator.py, errors.py, sources.py,
│   │   │                           # stream_scanner.py, pipeline.py, prompts.py, headline.py, earcon_rule.py
│   │   ├── llm/                    # provider.py (protocol), anthropic_provider.py
│   │   ├── bridge/                 # envelope.py, events.py, server.py (WS), journal.py,
│   │   │                           # sessions.py, rest.py, kinetic_renderer.py
│   │   ├── audio/                  # vendor_loader.py (D-11), adapter.py, voice_config.py
│   │   ├── epistemic/              # propositions.py, derivation.py, belnap.py, allen.py, conflicts.py, glance_select.py
│   │   ├── hitl/                   # scopes.py, risk.py, gate.py, dialogue.py, executor.py
│   │   ├── ledger/                 # ledger.py
│   │   ├── voice/                  # intent.py
│   │   ├── affect/                 # combine.py
│   │   ├── feedback/               # router.py
│   │   ├── evolution/              # bandit.py, salience.py, pkm.py, prompt_versions.py,
│   │   │                           # regression_suite.py, calibration.py, versions.py, questions.py
│   │   ├── memory/                 # l1.py, l3.py, l4.py, migrations/{l3,l4}/*.sql
│   │   ├── jev/                    # client.py, ollama.py, callsites.py, calibrated.py, eval.py
│   │   └── security/               # auth.py, bind.py, startup.py, redact.py
│   ├── capme_verification/         # Verification_MCP server (detailed in Part 2)
│   ├── desktop/                    # Desktop_Client (Vite project)
│   │   ├── package.json, vite.config.ts, tsconfig.json
│   │   └── src/{main.tsx, wire/, mode/, compiler/, pruner/, viewport/, allen/,
│   │            earcon/, cells/, components/, diff/, ledger/, feedback/}
│   └── android/                    # Android_App (Gradle project)
│       ├── settings.gradle.kts, build.gradle.kts
│       └── app/src/main/kotlin/com/example/
│           ├── MainActivity.kt, ui/call/IncomingCallActivity.kt
│           └── capme/{wire, mode, affect, earcon, compiler, pruner, viewport, allen, pkm, ui}
├── transport/                      # vendored, unchanged except D-9 (transport-layer task)
├── tests/
│   ├── unit/
│   │   ├── python/  desktop/  android/
│   │   └── fixtures/render/        # shared Presentation_Compiler / pruner / viewport fixtures
│   └── properties/                 # locked harness (Verifier_Compiler only)
│       ├── python/  desktop/  android/
├── verification/
│   ├── tier_registry.json, gate_status.json
│   ├── log/verification_log.jsonl, log/summary_report.md
│   ├── jev_eval/<question>.jsonl
│   └── vanilla/<task_id>/
├── config/                         # capme.example.toml, secrets.env (git-ignored)
└── data/                           # capme_l3.db, capme_l4.db, sources/<sha256> (git-ignored)
```

Vitest and Gradle are configured to read tests from `tests/unit/{desktop,android}` and `tests/properties/{desktop,android}` so that test code stays inside the paths the hooks allow (Req 24.24).

## Architecture

### Component diagram

```mermaid
flowchart LR
  subgraph Phone["Android_App (MOBILE_PORTRAIT_TOUCH)"]
    AMD[Mode_Detector]
    AAE[Affect_Estimator]
    APC[Presentation_Compiler<br/>Graph_Pruner, Viewport_Verifier]
    AEE[Earcon_Engine AudioTrack]
    AWS[WireSession over VoiceBridgeWebSocket]
    ARTC[BridgeRtcClient + VoiceCallService]
    AL2[(L2 Room: PKM, ALWAYS rules, journal)]
  end
  subgraph Desk["Desktop_Client (DESKTOP_LANDSCAPE)"]
    DMD[Mode_Detector]
    DPC[Presentation_Compiler<br/>Graph_Pruner, Viewport_Verifier]
    DEE[Earcon_Engine Web Audio]
    DWS[WireClient WebSocket]
  end
  subgraph Backend["CAPME backend (Python)"]
    BR[CAPME_Bridge<br/>WS, REST, journal, dedupe]
    KR[KineticRenderer]
    CP[CSP_Pipeline]
    LLM[LLM_Provider]
    JC[Jev_Core]
    AV[Allen_Verifier]
    BV[Belnap_Verifier]
    MRG[Mutation_Risk_Gate]
    VIR[Voice_Intent_Resolver]
    FR[Feedback_Router]
    EVO[Self-evolution L1-L5]
    CL[Continuity_Ledger]
    L1[(L1 session dicts)]
    L3[(L3 SQLite)]
    L4[(L4 SQLite + FTS5)]
    AT[Audio_Transport<br/>VoiceGateway, SpeechQueue, Pipecat]
  end
  ANTH[(Anthropic API)]
  OLL[(Ollama tev1 /v1/systemone)]

  AWS <-->|Wire_Protocol WSS| BR
  DWS <-->|Wire_Protocol WSS| BR
  ARTC <-->|SmallWebRTC audio| AT
  BR --> CP
  CP --> LLM --> ANTH
  CP --> JC
  CP --> AV
  CP --> BV
  CP --> MRG
  JC --> OLL
  MRG --> JC
  MRG --> CL
  AT -->|on_transcript| BR
  BR --> VIR --> JC
  VIR --> MRG
  VIR --> FR
  BR --> FR --> EVO
  FR --> JC
  BR --> KR --> AT
  BR -->|say / interrupt| AT
  CL --> L3
  BR --> L3
  EVO --> L3
  EVO --> L4
  AV --> L4
  JC --> L4
  CP --> L4
  BR --> L1
  AMD --> AWS
  AAE --> AWS
  AL2 --> AWS
  DMD --> DWS
```

### Sequence: one Kinetic voice turn

```mermaid
sequenceDiagram
  autonumber
  participant U as User (phone, headphones)
  participant AT as Audio_Transport
  participant BR as CAPME_Bridge
  participant VIR as Voice_Intent_Resolver
  participant CP as CSP_Pipeline
  participant LLM as LLM_Provider
  participant J as Jev_Core (tev1)
  participant V as Allen + Belnap
  participant A as Android_App
  U->>AT: speech
  AT->>BR: on_transcript(Transcript(text, turn_seq, during_bot=false))
  BR->>BR: is_stop_phrase? no
  BR->>VIR: resolve(transcript)
  VIR->>J: batch {kinetic_voice_intent, is_new_request, contains_pin_memo, requested_mode}
  J-->>VIR: every intent p < 0.80, is_new_request = 0.93
  VIR->>CP: start_turn(text, message_id = uuid4)
  CP->>LLM: stream(system prompt + schema + sources)
  LLM-->>CP: tokens {"epistemic_summary":{"earcon_cue":"CHIME_VERIFIED",...
  CP->>BR: draft earcon_cue
  BR->>A: earcon.cue {message_id, CHIME_VERIFIED} (draft)
  A->>A: play earcon (first sample <= 200 ms after first token)
  LLM-->>CP: remaining fields
  CP->>CP: per-field validation, full validation, provenance splice
  CP->>J: span_entails_claim batches (per claim)
  J-->>CP: probabilities
  CP->>V: Allen pair classification, Belnap aggregation
  V-->>CP: dominant_derivation = CONFLICT_DETECTED, has_unresolved_conflict = true
  CP->>BR: verified CSP (earcon_cue = ALERT_CONFLICT)
  BR->>A: earcon.cue {message_id, ALERT_CONFLICT} (differs from draft)
  A->>A: stop draft cue, play ALERT_CONFLICT
  BR->>A: csp.ready {message_id, csp, render_cell = KINETIC_MOBILE}
  BR->>AT: say(bluf_headline, key = message_id)
  BR->>AT: say(voice_options_prompt, key = message_id + ":options")
  AT->>U: TTS audio
```

A spoken question that is not a command starts a new turn through the Bool `is_new_request` in the same batch (Req 15.1, 15.4). The exact rule and its interaction with Req 15.3, 15.5, and 15.7 are in the Voice_Intent_Resolver component.

### Sequence: HIGH_CRITICAL proposal from Kinetic to desk approval

```mermaid
sequenceDiagram
  autonumber
  participant CP as CSP_Pipeline
  participant J as Jev_Core
  participant G as Mutation_Risk_Gate
  participant CL as Continuity_Ledger
  participant BR as CAPME_Bridge
  participant AT as Audio_Transport
  participant D as Desktop_Client
  participant X as MutationExecutor
  CP->>J: mutation_risk batch {risk_tier, reversible}
  J-->>CP: risk_tier = MEDIUM, reversible = 0.97
  CP->>CP: target_scope intersects Critical_Scope -> HIGH_CRITICAL
  CP->>G: route(proposal, classification, scopes, KINETIC_MOBILE)
  G-->>BR: RouteDecision(DEFER, HIGH_CRITICAL_DEFERRED, allowed_surfaces=[DESKTOP_DIFF])
  BR->>CL: create(PINNED_UNRESOLVED, HIGH_CRITICAL_DEFERRED)
  CL-->>BR: entry
  BR->>AT: say("Pinned for desk — high-risk change queued")
  BR-->>BR: ledger.update to connected clients
  Note over D: later, user opens the Desktop_Client
  D->>BR: WSS connect (bearer token)
  BR->>D: ledger.update x N (HIGH_CRITICAL_DEFERRED first, then created_at asc)
  D->>BR: mode.state {MODE_3_DEEP_AUDIT, DESKTOP_LANDSCAPE}
  BR->>D: hitl.request {proposal_id, risk_tier=HIGH_CRITICAL, allowed_surfaces=[DESKTOP_DIFF]}
  D->>D: open split diff modal, confirm disabled until both panes visible 2 s
  D->>BR: hitl.answer {APPROVE, DESKTOP_DIFF, confirmation_step=2}
  BR->>G: check(answer, connection = desktop, render_cell = DEEP_AUDIT_DESKTOP)
  G->>X: execute(proposal)
  X-->>G: ExecutionResult(ok)
  G->>CL: transition(entry, RESOLVED)
  BR->>D: ledger.update {entry RESOLVED}
```

### State diagram: Continuity_Ledger entry (Req 14)

```mermaid
stateDiagram-v2
  [*] --> PINNED_UNRESOLVED: create (USER_PIN, HIGH_CRITICAL_DEFERRED,<br/>APPROVAL_TIMEOUT, GATE_UNAVAILABLE, CALIBRATION_QUESTION)
  [*] --> DECLINED: DECLINE for a proposal with no entry (Req 13.17)
  PINNED_UNRESOLVED --> RESOLVED: proposal approved and executed /<br/>user marks resolved / reconciliation accepted
  PINNED_UNRESOLVED --> SUPERSEDED: pin_superseded_by_turn >= 0.90
  PINNED_UNRESOLVED --> DECLINED: DECLINE hitl.answer /<br/>reconciliation declined
  RESOLVED --> [*]
  SUPERSEDED --> [*]
  DECLINED --> [*]
```

Any request to change a terminal entry is rejected and leaves the row unchanged (Req 14.13, 14.14, 14.17).

### State diagram: Double_Confirmation_Dialogue (Req 13.11, 13.12, 13.16)

```mermaid
stateDiagram-v2
  [*] --> READING_REQUEST: MEDIUM proposal, VOICE surface active
  READING_REQUEST --> AWAIT_FIRST_YES: request reading finished (bot stopped)
  AWAIT_FIRST_YES --> READING_BACK: APPROVE (during_bot = false, bot not speaking)
  AWAIT_FIRST_YES --> DECLINED: DECLINE
  AWAIT_FIRST_YES --> TIMED_OUT: 60 s after hitl.request
  READING_BACK --> AWAIT_SECOND_YES: read-back finished, record turn_seq_at_end
  AWAIT_SECOND_YES --> EXECUTED: APPROVE with turn_seq > turn_seq_at_end
  AWAIT_SECOND_YES --> DECLINED: DECLINE
  AWAIT_SECOND_YES --> TIMED_OUT: 60 s after read-back end
  TIMED_OUT --> [*]: defer APPROVAL_TIMEOUT
  EXECUTED --> [*]
  DECLINED --> [*]
```

In every state, a Transcript with `during_bot = true` or one received while `SpeechQueue.bot_speaking` is true is ignored (Req 13.12). A TAP or DESKTOP_DIFF approve from a visual Render_Cell bypasses the dialogue (Req 13.14).

### Sessions and clients

| Concept | Definition |
|---|---|
| Session | Starts when a client connects and no session is active; ends 30 min after the last client disconnects (`CAPME_SESSION_IDLE_S = 1800`). Session end clears backend L1 and THIS_ONCE overrides (Req 17.7, 20.1). |
| Client | One WebSocket connection identified by a persistent `client_id` (UUID kept in L2 on the phone and IndexedDB on the desktop) and a `client_type` ∈ {`android`, `desktop`}. Each client has its own Cognitive_Mode, `manual_override`, and Render_Cell (Req 5.10). |
| Turn origin client | The client whose `text.input` started the turn, or the client holding the audio session for a Transcript. Its Render_Cell, Cognitive_Mode, and activity state are the context for the headline ceiling, bandit, HITL deferral, and feedback scope. |
| Audio session client | The client currently joined through `/api/offer`. The vendored pipeline allows one call; a new call replaces the old one. |
| Active CSP | The most recently released CSP of the session (Req 15.1, 17.3). |


## Components and Interfaces

Signatures use Python type hints for backend code, TypeScript for the Desktop_Client, and Kotlin for the Android_App. Model types are defined in Data Models.

### 1. CSP models, validator, and SourceStore

**Implements:** Req 1.1–1.22, 10.1–10.3, 12.3.

**Validation order.** `validate_csp` stops at the first failing step and returns that step's failure kind. Steps 5 and 6 are SCHEMA_FAILURE by Req 2.10.

| Step | Check | Failure kind | Req |
|---|---|---|---|
| 1 | Strip one optional leading ```` ```json ```` fence and trailing fence; `json.loads` | PARSE_FAILURE | 1.18 |
| 2 | `csp_version` matches `^(0\|[1-9]\d*)\.(0\|[1-9]\d*)\.(0\|[1-9]\d*)$`, MAJOR = `SUPPORTED_MAJOR`, MINOR ≥ `SUPPORTED_MIN_MINOR` | VERSION_MISMATCH | 1.2, 1.3 |
| 3 | pydantic structural validation (required fields, enums, ranges, `message_id` UUIDv4, `message_id` = pre-assigned turn id (D-2)) | SCHEMA_FAILURE | 1.1, 1.4, 1.6–1.10, 1.13, 1.15, 1.19 |
| 4 | Referential checks: unique node `id`, unique `span_id`, edge endpoints exist, all cited span ids exist, unique `priority_rank`, ≤ 3 distinct `mapped_action_id` | SCHEMA_FAILURE | 1.7–1.10, 1.14 |
| 5 | For each span with both `valid_from` and `valid_to`: `valid_from` < `valid_to` | SCHEMA_FAILURE | 12.3 |
| 6 | Headline checks: 12 ≤ words ≤ ceiling (Req 10.2/10.3) and `words × 60 / KOKORO_WPM` < 15 s | SCHEMA_FAILURE | 1.7, 10.1–10.3 |
| 7 | Provenance splice: resolve `source_title` in SourceStore, `byte_end` ≤ length, bytes decode as UTF-8; set `text`, discard LLM text | SCHEMA_FAILURE | 1.10–1.12 |
| 8 | Discard LLM `risk_tier`, `reversible`, claim `confidence`; assign `proposal_id = uuid4()` | — | 1.15 |

Constants: `SUPPORTED_CSP_VERSION = "1.0.0"`, `SUPPORTED_MAJOR = 1`, `SUPPORTED_MIN_MINOR = 0`, `KOKORO_WPM = 165`.

With 165 wpm, the 32-word cap is 11.6 s, so check 6's duration clause can fail only if `KOKORO_WPM` is configured below 128.

**Headline ceiling (Req 10.2, 10.3).**

```
def headline_ceiling(affect: AffectEstimate | None) -> int:
    if affect is None or affect.arousal_phys <= 0.55: return 32
    x = 32 - 20 * (affect.arousal_phys - 0.55) / 0.45
    return floor(x + 0.5)          # round half up; 12 at arousal 1.0
```

Word count is `len(text.split())` (whitespace-delimited tokens, Req 1.7).

```python
# csp/validator.py
class ValidationFailure(BaseModel):
    kind: Literal["PARSE_FAILURE", "SCHEMA_FAILURE", "VERSION_MISMATCH"]
    reason: str                                  # redacted, ≤ 500 chars
    step: int

def validate_csp(raw: str, *, expected_message_id: UUID, headline_ceiling: int,
                 sources: SourceStore) -> CSP | ValidationFailure: ...
def validate_field(name: str, raw_value: str) -> None | ValidationFailure: ...   # Req 2.5
def make_system_error(kind: SystemErrorKind, reason: str) -> CSP: ...           # Req 1.20
def csp_to_json(csp: CSP) -> bytes: ...                                         # Req 1.21
def csp_from_json(data: bytes) -> CSP: ...                                      # Req 1.22
```

**SYSTEM_ERROR construction (Req 1.20).** `make_system_error` returns a CSP with `csp_version = SUPPORTED_CSP_VERSION`, a fresh `uuid4()` `message_id`, `system_error = {kind, reason}`, headline per kind (PARSE_FAILURE: "I couldn't read that response. Please retry."; SCHEMA_FAILURE and VERSION_MISMATCH: "That response was malformed. Please retry."), empty `voice_options_prompt` and `grammar_triggers`, `epistemic_summary = {earcon_cue: null, dominant_derivation: null, has_unresolved_conflict: false}`, empty `provenance_ledger` and `audit_claims`, and no optional fields. The pydantic model uses a discriminated validator: when `system_error` is present, checks of Req 1.6, 1.7, 1.16, 1.17 are skipped.

**Canonical serialization (Req 1.21, 1.22).** `csp_to_json` = `json.dumps(csp.model_dump(mode="json", exclude_none=False), ensure_ascii=False, separators=(",", ":"))` after removing absent optional top-level fields (`visual_topology`, `comparative_matrix`, `hitl_proposal`, `glossary`, `system_error`). Field order is declaration order, which equals the streaming order of Req 2.4. Floats use Python's shortest round-trip `repr`. Datetimes are serialized as UTC ISO-8601 with millisecond precision and `Z`; the parser normalises to the same form, so serialize → parse → serialize is byte-identical.

**SourceStore.** `source_title` is the identifier the LLM sees. Titles are unique within the registry; each title maps to an immutable content snapshot keyed by `source_id = sha256(content)`, so byte offsets stay valid even if the original file changes.

```python
class SourceStore(Protocol):
    async def resolve(self, source_title: str) -> SourceRef | None: ...
    async def read_bytes(self, source_id: str, start: int, end: int) -> bytes: ...
    async def length(self, source_id: str) -> int: ...
    async def register(self, title: str, content: bytes, origin_path: str | None) -> SourceRef: ...
    async def segments(self, query: str, k: int = 40) -> list[SourceSegment]: ...   # FTS5 BM25

class LocalFileSourceStore(SourceStore):
    """Content copied to data/sources/<source_id>; metadata in L4 `sources`; sentence segments in L4 `source_segments` (FTS5)."""
```

Retrieval for a turn: `segments(user_text, k=40)` returns sentence-level segments with exact `byte_start`/`byte_end`. The system prompt lists them as `{source_title, byte_start, byte_end, text}` and instructs the LLM to cite by copying a segment's offsets (or the first start and last end of adjacent segments). LLMs do not count bytes reliably; copying offsets they were given does work.

### 2. CSP_Pipeline and LLM_Provider

**Implements:** Req 2.1–2.15, 10.1–10.3, 18.7, and orchestration of Req 11, 12, 13.1.

```python
# llm/provider.py
class LLMRequest(BaseModel):
    system: str
    messages: list[ChatMessage]
    max_tokens: int
    request_id: UUID

class LLMProvider(Protocol):
    def stream(self, req: LLMRequest) -> AsyncIterator[str]: ...   # yields text deltas; raises LLMProviderError
    async def complete_text(self, req: LLMRequest) -> str: ...     # used when CSP generation is disabled (Req 2.14)

class AnthropicProvider(LLMProvider):
    def __init__(self, api_key: SecretStr, model: str, max_tokens: int = 4096): ...
```

`get_provider(settings)` returns `AnthropicProvider` when `CAPME_LLM_PROVIDER` is unset or `anthropic` (Req 2.2).

**System prompt (Req 2.3, 2.4).** Built by `csp/prompts.py` from: the CSP JSON Schema exported from the pydantic model; the instruction to output exactly one JSON object and nothing else; the key order `epistemic_summary` (with `earcon_cue` first), `spoken_projection`, then the rest; the pre-assigned `message_id`; the headline target from the L1 stance policy and the current ceiling; the source segment table; concept-definition instructions (Req 18.7); and, on retries, the previous failure reason.

**Incremental scanner (D-3).**

```python
# csp/stream_scanner.py
class ScanEvent(BaseModel):
    kind: Literal["DRAFT_EARCON", "FIELD_COMPLETE", "DOCUMENT_COMPLETE", "SCAN_ERROR"]
    key: str | None = None
    raw: str | None = None          # raw JSON text of the completed top-level value

class CspStreamScanner:
    def feed(self, delta: str) -> list[ScanEvent]: ...
    def finish(self) -> list[ScanEvent]: ...
```

The scanner is a character state machine tracking string/escape state and nesting depth. When a depth-1 member value closes it emits `FIELD_COMPLETE(key, raw)`. It emits `DRAFT_EARCON` exactly when the first depth-1 key is `epistemic_summary`, the first depth-2 key inside it is `earcon_cue`, and that string value has closed with a valid Earcon name (Req 2.6). Any other shape sets `draft_possible = False` and no draft is sent (Req 2.7). Leading whitespace and one ```` ```json ```` fence are skipped. A structural error emits `SCAN_ERROR`, which is a PARSE_FAILURE.

**Turn algorithm.**

```
run_turn(session, origin_client, text):
  message_id = uuid4()                                   # D-2, shared by all attempts
  if not session.csp_enabled:                            # Req 2.13-2.15
      reply = provider.complete_text(...); send notice(PLAIN_RESPONSE, reply); return
  for attempt in 0..2:                                   # 1 try + 2 retries (Req 2.9)
      ceiling = headline_ceiling(latest_affect(session))
      scanner = CspStreamScanner(); last_token_at = now()
      try:
          async for delta in with_token_timeout(provider.stream(req), first=30s, gap=30s):  # Req 2.11
              for ev in scanner.feed(delta):
                  DRAFT_EARCON   -> bridge.send_earcon(message_id, ev.cue, draft=True)
                  FIELD_COMPLETE -> f = validate_field(ev.key, ev.raw); if f: raise Invalid(f)  # Req 2.5
          csp = validate_csp(joined, expected_message_id=message_id, headline_ceiling=ceiling, ...)
          if isinstance(csp, ValidationFailure): raise Invalid(csp)
      except LLMProviderError | TokenTimeout as e:
          last = ("LLM", e); log_failure(message_id, str(e), attempt); continue
      except Invalid as e:
          last = ("CSP", e.failure); log_failure(message_id, e.failure.reason, attempt); continue   # Req 2.12
      csp = await enrich(csp, session)                   # Jev derivations, Allen, Belnap, risk, earcon rule
      await bridge.release(csp, draft_cue_sent)          # verified earcon.cue rules, csp.ready, say
      return
  if last[0] == "LLM": send notice(LLM_UNAVAILABLE); return                 # Req 2.11
  bridge.release(make_system_error(last[1].kind, last[1].reason))           # Req 2.10
```

`with_token_timeout` raises `TokenTimeout` if no delta arrives within 30 s of the request or of the previous delta. A field-level failure aborts the stream early (the HTTP stream is closed) and counts as that attempt's failure.

**Enrichment order (`enrich`).**

1. Apply L2 salience priors to `criticality_weight` and `priority_rank` (component 16).
2. Allen_Verifier pair classification and L4 reclassification (Req 12), which may set CONFLICT_DETECTED on claims and nodes, `has_unresolved_conflict`, and `precedes` edges.
3. Claim derivations through Jev_Core with Allen precedence (Req 11.1–11.7).
4. Belnap aggregation → `dominant_derivation` (Req 11.8–11.12).
5. If `hitl_proposal`: risk classification (Req 13.1–13.4).
6. Earcon rule (below).
7. Persist CSP to L3 `csp_history`, spans to L4, and PKM `TOUCH` changes for referenced concepts (Req 18.6, 20.4).

**Earcon rule (Req 1.16, 1.17, 12.9).**

```
def verified_cue(csp) -> Earcon | None:
    if csp.system_error: return None
    if csp.epistemic_summary.has_unresolved_conflict: return ALERT_CONFLICT
    if csp.hitl_proposal and csp.hitl_proposal.risk_tier in {LOW, MEDIUM, HIGH_CRITICAL} \
       and csp.epistemic_summary.dominant_derivation != CONFLICT_DETECTED: return PROMPT_HITL
    return {DIRECT_EXTRACTION: CHIME_VERIFIED, MULTI_HOP_INFERENCE: TONE_INFERRED,
            SPECULATIVE_EXTRAPOLATION: TONE_SPECULATIVE, CONFLICT_DETECTED: ALERT_CONFLICT}[dominant]
```

**Release (Req 2.7, 2.8, 3.2, 4.1, 6.3).**

```
release(csp, draft_cue):
  if not system_error:
      if draft_cue is None or draft_cue != csp.epistemic_summary.earcon_cue:
          send earcon.cue {message_id, cue = verified}                    # before csp.ready
  for client in session.clients: send csp.ready {message_id, csp, render_cell = client.render_cell_snapshot()}
  audio.speak_csp(csp, audio_client_render_cell)                          # component 4
  if render cell of origin client is KINETIC_*: kinetic_renderer.on_release(csp)
```

**Concept definitions (Req 18.7).** Before building the prompt, `pkm.concepts_in(text)` matches the user text case-insensitively on whole words against PKM concept keys and aliases and against the L4 vocabulary of known `entity_key`/`concept_key` values. Each match with F_k(t) < 0.50, or present in the L4 vocabulary but absent from the PKM, adds the instruction "Define <concept> in at most 25 words in `glossary`."

### 3. CAPME_Bridge and Wire_Protocol

**Implements:** Req 3.1–3.13, 2.13–2.15, 14.15, 14.16, 22.1, 22.3, 23.1–23.3.

```python
# bridge/envelope.py
PROTOCOL_VERSION = 1

def parse_envelope(text: str) -> Envelope | EnvelopeError: ...      # Req 3.12: shape and types only
def parse_payload(env: Envelope) -> EventPayload | PayloadError | UnknownType: ...   # Req 3.9, 3.11
def envelope_to_json(env: Envelope) -> str: ...                     # Req 3.13

# bridge/server.py
class ClientConnection:
    client_id: UUID; client_type: Literal["android", "desktop"]; session_id: UUID
    cognitive_mode: CognitiveMode; device_class: DeviceClass; manual_override: bool
    activity_state: ActivityState                                     # from Android mode.state context, else UNKNOWN
    ws: WebSocket

class CapmeBridge:
    async def on_connect(self, ws: WebSocket, client_id: UUID, client_type: str) -> None: ...
    async def on_text_frame(self, conn: ClientConnection, text: str) -> None: ...
    async def send(self, conn: ClientConnection, type: str, payload: BaseModel) -> UUID: ...   # journals first
    async def broadcast(self, session_id: UUID, type: str, payload: BaseModel) -> None: ...
    async def on_ack(self, conn: ClientConnection, acked_id: UUID) -> None: ...
    # pipeline.py Bridge protocol subset (vendored, D-11):
    async def attach_voice(self, gw: VoiceGateway) -> None: ...
    voice: VoiceGateway | None
```

**Receive algorithm (one text frame).**

```
1. env = parse_envelope(text)
   if EnvelopeError: send notice(INVALID_ENVELOPE) to sender; no ack; stop        # Req 3.12
2. if env.type == "ack": journal.delete(env.payload.id); stop                    # acks are never acked
3. send ack(env.id)                                                              # Req 3.4 (also for 10, 11)
4. if dedupe.seen(env.id): stop                                                  # Req 3.8
5. if env.v != PROTOCOL_VERSION: dedupe.mark(env.id); notice(PROTOCOL_VERSION_MISMATCH); stop   # Req 3.10
6. p = parse_payload(env)
   UnknownType  -> dedupe.mark(env.id); stop                                     # Req 3.9
   PayloadError -> dedupe.mark(env.id); notice(INVALID_PAYLOAD); stop            # Req 3.11
7. dedupe.mark(env.id) and dispatch(p) in one L3 transaction where dispatch writes L3
```

Step 3 sends the `ack` before processing; the `id` is marked processed in step 4–7, so a replay arriving after the ack is discarded and re-acked (Req 3.8). The step-1 shape check requires a JSON object with `v` int, `id` string, `type` string, `ts` int, `payload` object. Step 3 runs only if `id` is a UUIDv4 (Req 3.4); otherwise the envelope is treated as invalid under step 1.

**Journal and replay (Req 3.5, 3.6).** `send` inserts `(envelope_id, client_id, seq, json)` into L3 `wire_journal` before writing to the socket; `on_ack` deletes the row. On reconnect, `on_connect` streams every journal row for that `client_id` in `seq` order before any new envelope; new sends during replay wait on a per-client `asyncio.Lock`. The backend dedupe set is L3 `processed_envelopes` with a 7-day retention purge.

**Client side (Req 3.5, 3.7, 3.8).** Both clients keep the same three structures: an outbound journal (IndexedDB store `journal` on desktop, Room table `journal` on Android), a processed-id set (IndexedDB `processed`, Room `processed`, 7-day retention), and the same receive algorithm without the `notice` replies. On reconnect a client resends its journal in order before new envelopes.

**Event routing.**

| Inbound event | Handler | Req |
|---|---|---|
| `text.input` | `CspPipeline.run_turn` (after Jev text-affect batch is started concurrently) | 2, 16.7 |
| `hitl.answer` | `MutationRiskGate.on_answer` | 13 |
| `mode.state` | update `ClientConnection`, `AffectStore.on_phone_estimate` | 5, 16 |
| `feedback.event` | `FeedbackRouter.route` | 17 |
| `pkm.snapshot` | `PkmReplica.replace` | 20.3, 20.4 |
| `control` | stop / pause / resume → `AudioAdapter`; `capme_enable`/`capme_disable` → session flag | 2.13, 2.14, 4.6, 4.7 |

**REST endpoints.** All require the bearer token except static assets (Req 23.1).

| Method and path | Purpose | Req |
|---|---|---|
| `GET /`, `GET /assets/*` | Desktop_Client static assets (no token) | 22.1, 23.1 |
| `GET /ws?client_id=&client_type=` | WebSocket upgrade; token in `Authorization` (Android) or `Sec-WebSocket-Protocol: capme.bearer.<token>` (browser) | 22.3, 23.1 |
| `POST /api/offer`, `PATCH /api/offer` | Vendored SmallWebRTC signalling | 4 |
| `GET /api/status` | Classifier readiness and reason, audio session state, protocol and CSP versions | 21.12, 21.14 |
| `POST /api/ledger/pin` `{message_id?}` | Pin for Desk from a visual control | 14.5, 22.10 |
| `POST /api/ledger/{entry_id}/resolve` | Mark resolved from the Desktop_Client | 14.10 |
| `POST /api/calibration/{entry_id}/accept` and `/decline` | Reconciliation decision | 19.7, 19.8 |
| `GET /api/policy/diffs`, `POST /api/policy/diffs/{diff_id}/revert` | Policy_Evolution_Diff drawer | 17.12, 17.14 |
| `POST /api/policy/rollback/{artifact}` | One-step rollback of a learned artifact | 18.14 |
| `POST /api/interactions` `{message_id, action ∈ {EXPAND, COLLAPSE, OPEN_SOURCE}, element_ref}` | Revealed-preference signals for Req 19.4 | 19.4 |
| `POST /api/sources`, `GET /api/sources` | Register and list sources | 1.10–1.12 |

`POST /api/interactions` carries discrete UI commands only, never sensor or timing streams, so it stays outside the affect perimeter of Req 16.4.

**`notice` codes.** `LLM_UNAVAILABLE`, `PLAIN_RESPONSE`, `PROTOCOL_VERSION_MISMATCH`, `INVALID_PAYLOAD`, `INVALID_ENVELOPE`, `AUDIO_UNAVAILABLE`, `LEDGER_WRITE_FAILED`, `HITL_APPROVAL_REJECTED`, `HITL_ALREADY_DECIDED`, `FEEDBACK_CONFIRMED`, `CALIBRATION_QUESTION`, `CLASSIFIER_NOT_READY`, `SET_MODE` (text = Cognitive_Mode), and the D-12 timing codes `SPEECH_STARTED`, `SPEECH_ENDED` (text = `message_id`), `USER_TURN_STARTED` (text = `turn_seq`), `CLARIFICATION` (text = empty).

### 4. Audio integration

**Implements:** Req 4.1–4.10, 6.4, 10.5, 13.8, 15.3, 15.5, 17.11.

**Vendor loader (D-11).** `audio/vendor_loader.py` registers modules in `sys.modules` before importing the pipeline: package `voice_bridge` (empty), `voice_bridge.bridge` with submodule `speech` loaded from `transport/audio/python/speech.py`, `voice_bridge.voice` with `__path__ = [transport/audio/python/voice]`, and `voice_bridge.config` exposing a `Config` type alias for `CapmeVoiceConfig`. `CapmeVoiceConfig` supplies the attributes `pipeline.py` reads: `voice.enabled`, `voice.stt`, `voice.tts.voice`, `voice.min_interrupt_words`, `voice.vad_stop_secs`, `voice.greeting = ""`, `speech.gap_s = 0.6`, `speech.max_wait_for_gap_s`. A unit test parses `pipeline.py` with `ast` and fails if it reads an attribute the config or the Bridge protocol subset does not provide.

```python
# audio/adapter.py
class AudioAdapter:
    def __init__(self, bridge: CapmeBridge, settings: Settings): ...
    async def attach(self, gw: VoiceGateway) -> None: ...      # sets gw.on_transcript, decorates bot_started/stopped, user_started
    async def say(self, text: str, key: str) -> bool: ...      # False if unavailable or error -> caller sends AUDIO_UNAVAILABLE
    async def interrupt(self) -> None: ...
    def is_bot_speaking(self) -> bool: ...                     # gw.queue.bot_speaking
    def current_turn_seq(self) -> int: ...                     # gw.turn_seq
    async def speak_csp(self, csp: CSP, audio_cell: RenderCell | None) -> None: ...
```

- `speak_csp`: if paused, do nothing (Req 4.7). If `audio_cell` ∈ {KINETIC_*, GLANCEABLE_*} and the headline is non-blank, `say(bluf_headline, key=str(message_id))` verbatim with no HeuristicSummarizer (Req 4.1–4.3). In KINETIC cells also `say(voice_options_prompt, key=f"{message_id}:options")` (Req 6.4). If `gw` is absent, not connected, or `say` raises, send `notice(AUDIO_UNAVAILABLE)`; `csp.ready` has already been sent (Req 4.9).
- Transcript handling: `on_transcript(t)` → if `is_stop_phrase(t.text)`: `interrupt()`, cancel the turn's in-flight LLM task, mark the turn closed so no later `csp.ready`/`earcon.cue` is sent, and do not forward (Req 4.6). Else if `is_digest_request(t.text)`: forward to the Voice_Intent_Resolver with `digest=True` (Req 4.8). Else forward.
- `control` stop has the same effect as a stop phrase. `pause` calls `interrupt()` once and sets `paused`; `resume` clears it (Req 4.7).
- Speech timing (D-12): at `attach`, the adapter wraps the instance methods `gw.bot_started`, `gw.bot_stopped`, and `gw.user_started` (no vendored file changes). The adapter keeps a FIFO of `(key, future)` for every `say` it issued; on `bot_started` it drops completed futures from the head and reports the head key as speaking. Timing notices go to the audio session client.
- The vendored greeting is disabled (`greeting = ""`) so every utterance passes through the FIFO.

### 5. Mode_Detector

**Implements:** Req 5.1–5.13, 17.8.

Shared state per client: `{cognitive_mode, manual_override, last_auto_change_at, pending_reeval}`.

```
evaluate_auto(now):                             # Req 5.4-5.9, 5.12
  if manual_override: return
  target = rules(now)                           # None if no rule applies
  if target is None or target == current: return
  if now - last_auto_change_at < 10 s:
      schedule re-evaluation at last_auto_change_at + 10 s; return
  set(target); last_auto_change_at = now; send mode.state within 500 ms
```

**Android rules** (`com.example.capme.mode.AndroidModeRules`). Inputs: `PowerManager.isInteractive` with `ACTION_SCREEN_ON/OFF`; `interactiveSince` timestamp; headphones = any output device of type `TYPE_WIRED_HEADSET`, `TYPE_WIRED_HEADPHONES`, `TYPE_BLUETOOTH_A2DP`, `TYPE_BLUETOOTH_SCO`, `TYPE_USB_HEADSET`, or `TYPE_BLE_HEADSET` from `AudioManager.getDevices(GET_DEVICES_OUTPUTS)`; activity from the Activity Recognition Transition API (`STILL`, `WALKING`, `RUNNING`, `ON_BICYCLE`, `IN_VEHICLE`), mapped to `UNKNOWN` when permission is denied or no transition has been received (Req 5.8).

| Rule | Condition | Mode | Req |
|---|---|---|---|
| R5 | interactive ∧ (activity ∈ MOVING ∨ now − interactiveSince < 20 s) | MODE_2_GLANCEABLE | 5.5 |
| R6 | ¬interactive ∧ headphones ∧ activity ∈ MOVING | MODE_1_KINETIC | 5.6 |
| R7 | activity = STILL ∧ interactive ∧ now − interactiveSince ≥ 20 s | MODE_3_DEEP_AUDIT | 5.7 |

MOVING = {WALKING, RUNNING, ON_BICYCLE, IN_VEHICLE}. The rules are mutually exclusive: R6 requires a non-interactive screen, and R5 and R7 differ on activity (MOVING vs STILL) or on the 20 s clause. A timer fires at `interactiveSince + 20 s` so R7 can take effect without another input change.

**Desktop rule.** R4: `document.hasFocus()` with `focus`/`blur` and `visibilitychange` listeners → MODE_3_DEEP_AUDIT while focused (Req 5.4). When unfocused no rule applies and the mode is retained (Req 5.9).

**Connect and override.** On connect with no prior mode in the session: `manual_override = false`, evaluate rules, default MODE_3_DEEP_AUDIT (desktop) or MODE_2_GLANCEABLE (Android), send `mode.state` within 500 ms (Req 5.11). A manual selection (UI toggle, or voice SET_MODE as described next) sets `manual_override = true` and holds the mode (Req 5.1, 5.2). Clearing the override evaluates the rules immediately, exempt from the 10 s spacing (Req 5.3).

Voice SET_MODE (Req 15.13) is resolved on the backend, but Mode_Detector state lives on the client. The backend applies the selection to the audio session client's `ClientConnection` at once, so the next Render_Cell uses it, and sends `notice(code = SET_MODE, text = <CognitiveMode>)` to that client. The client's Mode_Detector applies it as a manual selection and echoes `mode.state`.

The Feedback_Router needs the Android activity state for THIS_CONTEXT scope (Req 17.8), and the `mode.state` payload of Req 3.3 has no field for it. The design adds the optional field `activity_state` ∈ {STILL, WALKING, RUNNING, ON_BICYCLE, IN_VEHICLE, UNKNOWN} to `mode.state` (see Data Models). The activity state is a discrete label, not raw telemetry, so it is consistent with Req 16.4.

### 6. Presentation_Compiler

**Implements:** Req 6.1–6.13, 10.4, 10.5, 22.5.

**Decision (D-4).** One rendering specification (this section plus the fixture set) and two implementations: `src/desktop/src/compiler/` (TypeScript) and `src/android/.../capme/compiler/` (Kotlin). Both are pure functions from `(csp, renderCell, viewport, settings)` to a `RenderPlan`, a list of typed component specs; React and Compose views only draw a `RenderPlan`. Both implementations run the same fixtures in `tests/unit/fixtures/render/*.json` (`{csp, render_cell, viewport, expected_plan}`). Alternatives considered: a single TypeScript core in an Android WebView (rejected: Compose gestures, AudioTrack timing, and thumb-zone ergonomics are worse in a WebView) and Kotlin Multiplatform shared code (rejected for v1: adds a JS target toolchain and a second build system for the desktop).

```ts
// src/desktop/src/compiler/types.ts
type RenderCell = "KINETIC_MOBILE" | "KINETIC_DESKTOP" | "GLANCEABLE_MOBILE" | "GLANCEABLE_DESKTOP"
                | "DEEP_AUDIT_MOBILE" | "DEEP_AUDIT_DESKTOP";
const RENDER_CELL: Readonly<Record<CognitiveMode, Record<DeviceClass, RenderCell>>>;   // Req 6.1
interface Viewport { widthPx: number; heightPx: number; density: number }
interface ComponentSpec { kind: ComponentKind; key: string; rect?: Rect; props: Record<string, unknown> }
interface RenderPlan { cell: RenderCell; components: ComponentSpec[]; pulseNodeId: string | null; camera: { dy: number } }
function compile(csp: CSP, cell: RenderCell, vp: Viewport, s: CompilerSettings): RenderPlan;
function activeSurfaces(cell: RenderCell): ReadonlySet<Surface>;                      // Req 6.11
function statusColour(d: EpistemicDerivation | null): "green" | "amber" | "red" | "grey"; // Req 6.10
```

The Kotlin port has the same names (`RenderCells.of(mode, device)`, `compile(...)`, `activeSurfaces(...)`).

**Render cell capture (Req 6.2).** The client stores the `render_cell` from `csp.ready` with the CSP and renders with it for that CSP's lifetime on screen; later `mode.state` changes apply to the next CSP.

**Component registry.** `ComponentKind` values per cell; absent optional fields drop their components (Req 6.13).

| Cell | Components (CSP field → kind) | Req |
|---|---|---|
| KINETIC_MOBILE, KINETIC_DESKTOP | none (empty `components`); speech realised by backend `KineticRenderer` | 6.4, 6.5 |
| GLANCEABLE_MOBILE | summary → `BannerPill` (full width, 18 pt bold label); spoken → `SubtitleBar`; topology → `PrunedStackTD` (100% width, no pan/zoom, kept set from Graph_Pruner K=3); matrix → `HeroKpiCard` (rank-1 attribute of critical entity); ledger → `SourceCountBadge` "[N Sources Verified]"; proposal → `ThumbDock` (band 0.75H–0.95H, `SwipeToApprove` 64 dp + `PinForDesk` 64 dp) | 6.6 |
| GLANCEABLE_DESKTOP | `HudStatusBadge` (top-right, 240 × 64 px, 16 px inset) + audio cue; `HudCaption`; `PrunedFlowLR` (K=4, large KPI badges); `DualKpiDeltaCards` (top 2 entities × top 2 attributes); `SourceTitleBadge` (primary = first span by `byte_start` of the first claim, else first span); `HudActionBar` (Space = approve, P = pin) | 6.7 |
| DEEP_AUDIT_MOBILE | `HeaderSummaryBar` → `ConflictSummarySheet`; `CalloutBox` (headline, speech muted); `FoldedDagTD` ("[+N Nominal]" pills); `EntityDeck` (swipe); `EpistemicChips` → `BottomSheet50`; `InlineDiffCard` (Before/After pill, swipe-to-confirm) | 6.8 |
| DEEP_AUDIT_DESKTOP | `TelemetryHeader` (filter per derivation); `ExecutiveBanner`; `InteractiveCanvasLR` (pan, zoom, edge metrics, filters); `SortableMatrix`; `SplitInspector` (hover → highlight within 100 ms); `SplitDiffModal` | 6.9 |

"Critical entity" = the first entity with `is_anomalous = true`, else the first entity. "Top 2 entities" = anomalous entities first, then CSP order.

**HITL controls (Req 6.11, 6.12).** `activeSurfaces`: KINETIC → {VOICE}; GLANCEABLE → {VOICE, TAP}; DEEP_AUDIT_MOBILE → {TAP}; DEEP_AUDIT_DESKTOP → {DESKTOP_DIFF}. Approve controls are emitted only for `activeSurfaces(cell) ∩ allowed_surfaces`. If that set is empty, visual cells emit only `PinForDesk`.

**Glanceable constraints (Req 10.4, 10.5).** In GLANCEABLE cells the plan contains only the registry components and only kept nodes. `pulseNodeId` = first kept node ordered (CONFLICT first, `criticality_weight` desc, `id` asc). The view starts the pulse on `notice(SPEECH_STARTED, message_id)` and stops it on `SPEECH_ENDED`, on a local barge-in, or on `control` stop. The 100 ms budget is met when the notice path (backend → WSS → client) is under 100 ms; this is measured in an integration test on the reference setup.

**KineticRenderer (backend, D-5).** `on_release(csp)` relies on `release` for the pre-speech earcon and the headline/options speech. On voice intents: EXPAND_WHY speaks `verbal_causal_summary(csp)` then `verbal_matrix_summary(csp)`; READ_SOURCE speaks "Source: <source_title>, <recorded_at date or registration date>". `verbal_causal_summary` uses `glance_select(topology, k=3)` (the retention and ordering of Req 7.1–7.5 without bridging) and the template "<label 1> is <status>. It connects to <label 2>[ and <label 3>]."; `verbal_matrix_summary` speaks "<entity label>: <rank-1 attribute label> is <value><unit>."

### 7. Graph_Pruner

**Implements:** Req 7.1–7.12. Runs in both client compilers (D-4); `glance_select` (steps 1–3 only) also exists in Python for the KineticRenderer and the L2 replay.

```ts
interface PrunedGraph {
  layout: "TD" | "LR";
  nodes: TopologyNode[];                       // kept nodes, in the order of `order` below
  edges: Array<TopologyEdge | BridgeEdge>;     // original kept-kept edges + bridges
}
interface BridgeEdge { source: string; target: string; kind: "BRIDGE"; label: string;   // "via +k steps"
                       k: number; weight: number; viaIds: string[]; allenRelations?: AllenRelation[] }
function prune(t: VisualTopology, device: DeviceClass): PrunedGraph;
```

**Definitions.** `isConflict(n) = n.status == CONFLICT || n.epistemic_type == CONFLICT_DETECTED`. `order(a, b)`: CONFLICT nodes first, then `criticality_weight` descending, then `id` ascending. `K = 3, layout TD` on MOBILE_PORTRAIT_TOUCH; `K = 4, layout LR` on DESKTOP_LANDSCAPE.

```
prune(T, device):
  if T.nodes is empty: return empty graph
  R = { n | n.status ∈ {CRITICAL, CONFLICT, WARNING} or isConflict(n) or n.criticality_weight >= 0.75 }   # 7.1
  if R is empty: keep = { min(T.nodes, by (-weight, id)) }                                               # 7.5
  else:
    C = { n ∈ R | isConflict(n) }
    if |C| >= K: keep = C                                                                                # 7.4
    elif |R| <= K: keep = R
    else: keep = C ∪ first (K - |C|) of sort(R \ C, by (-weight, id))                                    # 7.3
  edges = [e ∈ T.edges | e.source ∈ keep and e.target ∈ keep]
  for u in keep (sorted by id):
    for v in keep, v != u:
      p = best_bridge_path(T, keep, u, v)                                                                # 7.6, 7.7
      if p: edges.append(bridge(u, v, p))
  return { layout, nodes: sort(keep, order), edges }
```

**`best_bridge_path(T, keep, u, v)`.** Considers only paths `u → x1 → … → xk → v` with k ≥ 1 and every `xi ∉ keep`. Selection is maximum bottleneck value (⊗ = min over edge weights, ⊕ = max across paths), then fewest intermediates, then lexicographically smallest `id` sequence (Req 7.7).

1. **Bottleneck value.** Widest-path Dijkstra from `u` over the subgraph H whose vertices are `{u, v} ∪ (V \ keep)`, excluding the direct edge `u → v` and any edge out of `v` or into `u`. Max-heap on the bottleneck label. Gives `B*(u, v)`; if `v` is unreachable, no bridge.
2. **Restrict.** H' = edges of H with `weight >= B*`. Every `u → v` path in H' has bottleneck exactly `B*`, and every path with bottleneck `B*` lies in H'.
3. **Fewest intermediates.** Reverse BFS from `v` in H' gives `dist(x)` to `v`. The shortest length is `dist(u)`; shortest paths are simple.
4. **Lexicographic order.** Walk forward from `u`, at each step choosing the smallest-`id` successor `y` with `dist(y) = dist(current) − 1`. Greedy choice yields the lexicographically smallest sequence among shortest paths.

Separating the bottleneck search from the tie-breaks avoids the known failure of a single Dijkstra with lexicographic labels: max-min labels are not strictly monotone, so a path discarded early for a lower bottleneck can tie after a later `min`.

**Bridge edge.** `label = "via +k steps"`, `k = dist(u) − 1`, `weight = B*`, `viaIds = [x1 … xk]`.

**TEMPORAL_TIMELINE labels (Req 7.8).** For each edge `(a, b)` on the bridge path, `rel(a, b) = allenRelation(interval(a), interval(b))` when both nodes have `valid_from`/`valid_to` (absent bound = ∓∞), else undefined. `allenRelations = rel(u,x1) ∘ rel(x1,x2) ∘ … ∘ rel(xk,v)`, where `∘` on relation sets is `S ∘ T = ⋃_{s∈S, t∈T} COMP[s][t]` with the composition table of component 11. If any edge relation is undefined, `allenRelations` = all 13 relations.

**Invariants this algorithm gives.**

- Reachability (Req 7.9): any input path from kept `u` to kept `v` splits at kept nodes into segments whose intermediates are unkept; each segment is a kept-kept edge (retained) or has a bridge. Bridges exist only where such a segment exists, so no new reachability is added.
- Determinism (Req 7.10): every choice is defined by total orders on (weight, id) and id sequences; iteration is over id-sorted collections.
- Conflict preservation (Req 7.11): every CONFLICT node is in R and in `keep` in every branch.

**Complexity.** Steps 1–3 of the main routine: O(V log V). Bridges: for each kept `u`, one Dijkstra O(E log V), plus one restricted BFS per target `v`, O(V + E). Total O(|keep| · (E log V + |keep| · (V + E))). With K ≤ 4 (the usual case) that is under 20 graph passes over ≤ 1,200 elements. The worst case is the CONFLICT override with many kept nodes, which leaves few unkept intermediates and shrinks H. The 1 ms p99 budget (Req 7.12) is checked by a benchmark test on 200-node / 1,000-edge generated graphs on the reference hardware (Chrome on the backend reference machine; the Req 16.3 reference phone).

### 8. Viewport_Verifier

**Implements:** Req 8.1–8.10. Client-side, both ports.

```ts
interface Interval { start: number; end: number }          // px (desktop) or dp (Android); y grows downward
interface Rect { x: Interval; y: Interval }
interface Overlay { rect: Rect; anchor: "TOP" | "BOTTOM" }
function allenRelation(a: Interval, b: Interval): AllenRelation;             // same function as component 11
function isOccluded(node: Rect, o: Rect): boolean;                           // Req 8.2
function resolveCamera(checked: CheckedNode[], overlays: Overlay[], vp: Viewport, margin: number):
  { dy: number; unresolved: string[] };                                      // Req 8.4-8.6
function placeTapTargets(targets: TapTarget[], vp: Viewport): TapTarget[];   // Req 8.7-8.9
```

**Occlusion (Req 8.1, 8.2).** `DISJOINT = {<, >, m, mi}`. `isOccluded(n, o) = !(DISJOINT.has(allen(n.x, o.x)) || DISJOINT.has(allen(n.y, o.y)))`. Checked nodes: `status ∈ {CRITICAL, CONFLICT}`, `epistemic_type = CONFLICT_DETECTED`, or the current `pulseNodeId`, ordered CONFLICT first, then `criticality_weight` desc, then `id` asc.

**Overlays (Req 8.3).** DEEP_AUDIT_MOBILE: `BottomSheet50` = `[0, W] × [0.5H, H]`, anchor BOTTOM. GLANCEABLE_DESKTOP: `HudStatusBadge` = `[W − 256, W − 16] × [16, 80]`, anchor TOP. Margin = 8 dp (mobile) or 8 px (desktop).

**Camera algorithm.** `dy` is the signed content translation; negative moves content up.

```
resolveCamera(checked, overlays, vp, m):
  cands = {0}
  for n in checked, o in overlays with isOccluded(n.rect, o.rect):
      if o.anchor == BOTTOM: cands.add(-(n.y.end - o.rect.y.start + m))      # Req 8.4
      else:                  cands.add(+(o.rect.y.end - n.y.start + m))      # Req 8.5
  cleared(dy, n) = n shifted by dy is inside [0,W]×[0,H] and not occluded by any overlay
  full = [dy ∈ cands | ∀ n: cleared(dy, n)]
  if full: return { dy: argmin over full of (|dy|, dy), unresolved: [] }
  prefix(dy) = length of the longest prefix of `checked` with cleared(dy, n)
  best = argmax over cands of (prefix(dy), -|dy|, -dy)
  log VIEWPORT_UNRESOLVED { nodes: [n.id | not cleared(best, n)] }            # Req 8.6
  return { dy: best, unresolved }
```

For several nodes under one bottom sheet, the candidate for the lowest node is the largest upward shift and clears the others too, so the "clears all" branch returns the Req 8.4 value for the binding node.

**Thumb zone (Req 8.7–8.9).** `Z = [0.05W, 0.95W] × [0.45H, 0.95H]`. Each approve and "Pin for Desk" target has width and height ≥ 64 dp (enforced at construction; smaller targets are enlarged). Placement: a target is inside Z iff `(allen(t.x, Z.x), allen(t.y, Z.y)) ∈ {d, s, f, =}²`. Otherwise it is clamped: `x.start = clamp(x.start, 0.05W, 0.95W − w)`, `y.start = clamp(y.start, 0.45H, 0.95H − h)`. The ThumbDock already places both controls in the band 0.75H–0.95H, inside Z, so clamping is a guard for unusual viewports.

**Budget (Req 8.10).** O(N · M) for N ≤ 200 nodes and M ≤ 10 overlays per candidate, with at most N · M + 1 candidates; the implementation precomputes per-node shifted bounds so each candidate test is O(N · M) arithmetic. A benchmark test checks the 1 ms p99.

### 9. Earcon_Engine

**Implements:** Req 9.1–9.14, 1.5, 2.6.

**Synthesis.** All cues are rendered once at startup into float buffers at the output sample rate (44,100 Hz on Android; the `AudioContext` rate on desktop, with sample counts recomputed from the durations). Peak amplitude 0.5 full scale (TONE_SPECULATIVE 0.25). Each tone segment has a 5 ms linear attack and 5 ms linear release inside its duration, so total durations are exact.

| Cue | Waveform | Frequencies | Segments | Samples @ 44.1 kHz | Peak | Req |
|---|---|---|---|---|---|---|
| CHIME_VERIFIED | sine, simultaneous | 523 Hz + 659 Hz (each 0.25) | one 160 ms segment | 7,056 | 0.5 | 9.3 |
| TONE_INFERRED | triangle | 330 Hz | one 220 ms segment | 9,702 | 0.5 | 9.4 |
| TONE_SPECULATIVE | triangle | 330 Hz | one 120 ms segment | 5,292 | 0.25 | 9.5 |
| ALERT_CONFLICT | sine, simultaneous | 440 Hz + 622 Hz (each 0.25) | 120 ms pulse, 60 ms silence, 120 ms pulse | 5,292 + 2,646 + 5,292 = 13,230 | 0.5 | 9.6 |
| PROMPT_HITL | sine, sequential | 523, 659, 784 Hz | three segments of 4,116 samples (93.33 ms) | 12,348 | 0.5 | 9.7 |

Sample-exact buffers give duration error below 0.03 ms (Req 9.8).

**Playback path.**

- Android (Req 9.1, 9.9, 9.11): one `AudioTrack` in `MODE_STREAM`, `ENCODING_PCM_FLOAT`, 44,100 Hz mono, `PERFORMANCE_MODE_LOW_LATENCY`, created at app start and kept playing silence-free (paused, primed). On a cue the engine calls `write(buffer, …, WRITE_NON_BLOCKING)`; the first sample enters the buffer in well under 5 ms. Usage `USAGE_VOICE_COMMUNICATION` follows the call route; `setPreferredDevice` selects the speaker or earpiece from `VoiceCallService.voiceState.value.isSpeakerOn`.
- Desktop (Req 9.2, 9.9): pre-built `AudioBuffer`s; on a cue, `new AudioBufferSourceNode(ctx, {buffer}).start()`. The `AudioContext` is created on the first user gesture (browser autoplay rule) and kept running.

**Gating (applied in order on each received cue).**

```
onCue(messageId, cue, csp):
  if csp?.system_error: discard                                                     # 9.14
  if muteToggle || outputVolume == 0 || dndActive: discard                          # 9.12
  if mode == MODE_3_DEEP_AUDIT && !settings.deepAuditEarcons: discard               # 9.13 (default off)
  prev = lastCue[messageId]
  if prev == cue: discard                                                           # 1.5, 9.10
  if prev != null && playing(messageId): stop(messageId)                            # 9.10
  play(cue); lastCue[messageId] = cue
```

`dndActive` on Android = `NotificationManager.currentInterruptionFilter != INTERRUPTION_FILTER_ALL`; desktop has no DND signal and uses only the mute toggle and the app volume. Output volume on Android = `AudioManager.getStreamVolume(STREAM_VOICE_CALL)`. A draft cue for a `message_id` whose CSP has not arrived yet is checked against `system_error` when `csp.ready` arrives; a SYSTEM_ERROR CSP has a fresh `message_id`, so its draft cannot exist.

**Latency chain for Req 2.6.** First LLM token at backend → scanner sees `"earcon_cue":"…"` (typically within the first 15 tokens) → WSS send → client write ≤ 5 ms. The design budget is 120 ms for tokens, 50 ms network, 5 ms write, measured end to end in an integration test.

### 10. Epistemic verification: propositions, derivations, Belnap_Verifier

**Implements:** Req 11.1–11.16.

**Atomic propositions (D-6).** `split_propositions(statement) -> list[str]` is deterministic: split at `[.;!?]` followed by whitespace, then at the clause coordinators `, and `, `, but `, `; `, ` whereas `; trim each part, drop parts with fewer than 2 words, and return `[statement]` if nothing remains. This is a v1 heuristic, revisited against the claim-derivation eval set.

**Entailment.** For each claim c with propositions `P = [p1..pn]` and cited spans `S = [s1..sm]`, one Jev call (call site `span_entailment`) with state `{"propositions": P, "spans": [{span_id, text}]}` and one `noul` question `e_i_j` per (pi, sj): "Does span j state or directly imply proposition i?". Let `prob(i, j)` be the (L5-calibrated) answer.

- `E(sj) = { pi | prob(i, j) ≥ 0.50 }`.
- Claim-span entailment probability (Req 11.2) = `max_i prob(i, j)`. It is below 0.50 exactly when `E(sj)` is empty, which is also the disjointness condition of Req 11.7. The two criteria therefore fire together.
- `claim.confidence = mean_i max_j prob(i, j)` over the remaining spans (0.0 if none).

**Derivation algorithm (Req 11.1–11.7).**

```
derive(c, allen_conflict: bool, jev_ok: bool):
  if not jev_ok:                                        # 11.5, safe default prob = 0.0 (21.17)
      c.cited_span_ids = []; d = SPECULATIVE
  else:
      removed = [s for s in S if E(s) == ∅]             # 11.2, 11.7
      c.cited_span_ids = [s for s in S if s not in removed]
      U = ⋃ E(s)
      if removed or not S:            d = SPECULATIVE   # 11.2 (and 11.7 when nothing remains)
      elif ∃ s: set(P) ⊆ E(s):        d = DIRECT        # 11.3
      elif set(P) ⊆ U:                d = MULTI_HOP     # 11.4
      else:                           d = SPECULATIVE   # 11.6 (P ∩ U ≠ ∅ since every remaining span entails ≥ 1 p)
  return CONFLICT_DETECTED if allen_conflict else d     # precedence 11.1
```

Note for review: because Req 11.2 sets SPECULATIVE whenever any span is removed, a claim with one irrelevant citation among good ones is SPECULATIVE. That is the literal reading; if the intent was to downgrade only when no span remains (Req 11.7), Req 11.2 should be narrowed.

**Belnap values.** `FOUR = {T, F, N (⊥), B (⊤)}`. F is never produced by the mapping of Req 11.8 and is included only so the operations are total.

Knowledge-order join ⊕_k (least upper bound with N bottom, B top, T and F incomparable):

| ⊕_k | N | T | F | B |
|---|---|---|---|---|
| **N** | N | T | F | B |
| **T** | T | T | B | B |
| **F** | F | B | F | B |
| **B** | B | B | B | B |

Knowledge-order meet ⊗_k:

| ⊗_k | N | T | F | B |
|---|---|---|---|---|
| **N** | N | N | N | N |
| **T** | N | T | N | T |
| **F** | N | N | F | F |
| **B** | N | T | F | B |

```python
# epistemic/belnap.py
class Belnap(StrEnum): T = "T"; F = "F"; N = "N"; B = "B"
JOIN: Final[Mapping[tuple[Belnap, Belnap], Belnap]]
MEET: Final[Mapping[tuple[Belnap, Belnap], Belnap]]
def node_value(n: TopologyNode) -> Belnap: ...                 # DIRECT,MULTI_HOP -> T; SPECULATIVE -> N; CONFLICT -> B
def claim_value(c: AuditClaim, csp: CSP) -> Belnap: ...        # Req 11.8, 11.9
def dominant(csp: CSP) -> EpistemicDerivation: ...             # Req 11.10, 11.12
```

- `claim_value`: DIRECT → T, SPECULATIVE → N, CONFLICT → B. For MULTI_HOP: path = non-MULTI_HOP claims and nodes sharing at least one `span_id` with `c.cited_span_ids`; value = `MEET`-fold of their criterion-8 values, or N if the path is empty (Req 11.9).
- `dominant`: if no claims and no nodes → SPECULATIVE (Req 11.12). Else `v = JOIN`-fold over all claim and node values; B → CONFLICT_DETECTED; N → SPECULATIVE; T → DIRECT_EXTRACTION if every contributor with value T has derivation/epistemic_type DIRECT_EXTRACTION, else MULTI_HOP_INFERENCE; F cannot occur.

CONFLICT_DETECTED results only from B (Req 11.11). B is absorbing for ⊕_k (Req 11.13), ⊕_k is commutative and associative (Req 11.14), and without a B input the fold over {T, N} stays in {T, N} (Req 11.15).

**Conflict preservation (Req 11.16).** Only `epistemic/conflicts.py` may assign or clear CONFLICT_DETECTED. Learning, feedback, preference, and HITL code receive CSPs as frozen pydantic models (`model_config = ConfigDict(frozen=True)`) and have no write path to derivations; this is checked by a unit test that scans imports and by the firewall property in Part 2.

### 11. Allen_Verifier

**Implements:** Req 12.1–12.10, 7.8; Python reference implementation, ported to TypeScript and Kotlin for component 7.

```python
# epistemic/allen.py
class AllenRelation(StrEnum):
    BEFORE="<"; AFTER=">"; MEETS="m"; MET_BY="mi"; OVERLAPS="o"; OVERLAPPED_BY="oi"
    STARTS="s"; STARTED_BY="si"; DURING="d"; CONTAINS="di"; FINISHES="f"; FINISHED_BY="fi"; EQUALS="="
OVERLAP = frozenset({o, oi, s, si, d, di, f, fi, EQUALS})       # Req 12.4
SEQUENTIAL = frozenset({BEFORE, AFTER, MEETS, MET_BY})          # Req 12.5

@dataclass(frozen=True)
class Interval: start: float; end: float                        # epoch ms; -inf / +inf for absent bounds (Req 12.2)

def relation(a: Interval, b: Interval) -> AllenRelation: ...
COMP: Final[Mapping[tuple[AllenRelation, AllenRelation], frozenset[AllenRelation]]]
def compose(r1: frozenset[AllenRelation], r2: frozenset[AllenRelation]) -> frozenset[AllenRelation]: ...
def classify_pair(a: ProvenanceSpan, b: ProvenanceSpan) -> PairClass: ...   # CONFLICT_DETECTED | TEMPORAL_EVOLUTION | CONSISTENT
```

**Relation function.** For half-open intervals with `start < end`:

```
if a.end < b.start: <      if b.end < a.start: >
if a.end == b.start: m     if b.end == a.start: mi
if a.start == b.start and a.end == b.end: =
if a.start == b.start: s if a.end < b.end else si
if a.end == b.end:     f if a.start > b.start else fi
if b.start < a.start and a.end < b.end: d
if a.start < b.start and b.end < a.end: di
return o if a.start < b.start else oi
```

IEEE infinities compare equal to themselves, so two spans with absent `valid_from` share a start (s, si, or =), which is the intended reading of −∞ = −∞. Every pair of valid intervals gets exactly one of the 13 relations.

**Composition table.** Computed once at import by brute force: enumerate all intervals with integer endpoints in {0, …, 5} and `start < end` (15 intervals), and for every triple (a, b, c) add `relation(a, c)` to `COMP[relation(a,b), relation(b,c)]`. Six points are enough to realise every ordering of three intervals' six endpoints, so all 169 entries are complete. A unit test checks known entries (for example `o ∘ o = {<, m, o}`, `d ∘ di = all 13`), and the TypeScript and Kotlin ports load a generated JSON copy (`allen_comp.json`) checked byte-equal to the Python output.

**Pair classification (Req 12.4–12.7).** For spans sharing (`entity_key`, `claim_predicate`): same `value` → CONSISTENT; else relation ∈ OVERLAP → CONFLICT_DETECTED; else (relation ∈ SEQUENTIAL) → TEMPORAL_EVOLUTION. The three branches partition all pairs.

**Effects on the CSP.**
- CONFLICT_DETECTED: claims citing either span → `derivation = CONFLICT_DETECTED`; nodes citing either span → `epistemic_type = CONFLICT_DETECTED`, `status = CONFLICT`; `has_unresolved_conflict = true`.
- TEMPORAL_EVOLUTION: earlier = the span whose interval is first (relation < or m from earlier to later); add `Edge(kind=PRECEDES, weight=1.0)` from each node citing the earlier span to each node citing the later span, skipping duplicates and self-edges; nothing if `visual_topology` is absent or a side has no citing node (Req 12.5).

**Cross-CSP reclassification (Req 12.10).** L4 `provenance_spans` is bi-temporal: valid time (`valid_from`, `valid_to`) and transaction time (`tx_from`, `tx_to`). An open conflict for a key is recorded in L4 `open_conflicts`. When a new CSP carries a span for a key with an open conflict:

1. Supersession: a new span with the same (`entity_key`, `claim_predicate`, `source_title`) as a current record sets that record's `tx_to = now`.
2. Reclassify every pair among the current records (`tx_to IS NULL`) for the key, including the new spans.
3. If any pair is CONFLICT_DETECTED, the key stays open and the new CSP gets `has_unresolved_conflict = true`; claims and nodes of the new CSP citing a conflicting span are marked as above. If none remains, the open-conflict row is closed and contributes nothing.

**Budget (Req 12.8).** `classify_pair` is constant-time arithmetic and string comparison; the benchmark asserts p99 < 1 ms.

### 12. Mutation_Risk_Gate and Double_Confirmation_Dialogue

**Implements:** Req 13.1–13.19, 16.15, 21.17.

**Risk classification (Jev_Core call site `mutation_risk`).** State = `{target_resource, target_scope, state_before, state_after, human_rationale}` only (Req 13.5). Questions: Choice `risk_tier` over {NONE, LOW, MEDIUM, HIGH_CRITICAL}; `noul` `reversible`. Deterministic post-processing:

```python
def classify_risk(p: HitlProposal, ans: JevAnswers | None, scopes: Sequence[CriticalScope]) -> RiskClassification:
    if ans is None:                                     # error, timeout, or not ready (Req 13.4, 21.13, 21.17)
        tier, rev = HIGH_CRITICAL, 0.0
    else:
        tier, rev = ans.risk_tier.top_choice, ans.reversible.probability_true
        if rev < 0.95: tier = max(tier, MEDIUM)         # Req 13.2 (ordered NONE < LOW < MEDIUM < HIGH_CRITICAL)
    if any(intersects(s, p.target_scope) for s in scopes): tier = HIGH_CRITICAL   # Req 13.3
    return RiskClassification(risk_tier=tier, reversible=rev)
```

Results are cached in L4 by `sha256(canonical_json(proposal fields))`, so the same proposal yields the same tier on every evaluation regardless of any other input (Req 13.5).

**Critical_Scope syntax and intersection.** `target_scope` and patterns are `/`-separated paths (for example `prod/db/users`). Segments are matched case-sensitively; `*` matches exactly one segment; `**` matches zero or more segments. Empty paths and `..` segments are rejected at validation. A scope denotes the subtree rooted at its path. `intersects(pattern, target)` is true iff some path Q matching the pattern is a prefix of target (target inside a critical region) or has target as a prefix (target contains a critical region). Equivalently, run the segment matcher and return true as soon as either sequence is exhausted with all consumed segments matching. In RCC8 terms (from `pre-plans/Capme/capme-systemine.md` §5.2), true covers PO, EQ, TPP, NTPP, TPPi, NTPPi and false covers DC and EC.

```python
@dataclass(frozen=True)
class CriticalScope: pattern: str            # from config `critical_scopes = ["prod/**", "*/billing/**"]`
def intersects(scope: CriticalScope, target_scope: str) -> bool: ...
```

**Routing (pure function, Req 13.6–13.8, 13.15).**

```python
class RouteDecision(BaseModel):
    action: Literal["EXECUTE_NOW", "REQUEST_APPROVAL", "DEFER"]
    allowed_surfaces: list[Surface]
    defer_reason: DeferReason | None
    double_confirm_on_voice: bool
    speak: str | None

def route(p: HitlProposal, c: RiskClassification, origin_cell: RenderCell) -> RouteDecision:
    surfaces = {HIGH_CRITICAL: [DESKTOP_DIFF], MEDIUM: [VOICE, TAP, DESKTOP_DIFF],
                LOW: [VOICE, TAP, DESKTOP_DIFF], NONE: []}[c.risk_tier]                      # Req 13.7
    if c.risk_tier == NONE: return RouteDecision("EXECUTE_NOW", surfaces, None, False, None) # Req 13.15
    if c.risk_tier == HIGH_CRITICAL and mode_of(origin_cell) in {KINETIC, GLANCEABLE}:
        return RouteDecision("DEFER", surfaces, HIGH_CRITICAL_DEFERRED, False,
                             "Pinned for desk — high-risk change queued")                    # Req 13.8
    return RouteDecision("REQUEST_APPROVAL", surfaces, None, c.risk_tier == MEDIUM, None)
```

`route` reads no affect, urgency, or mood (Req 16.15). A NONE proposal executes without a `hitl.request`. REQUEST_APPROVAL sends `hitl.request` to every connected client and starts a 60 s deadline stored in L3 `hitl_proposals.deadline_at` (Req 13.16). When a Desktop_Client connects, every deferred proposal is re-offered with `hitl.request` after ledger hydration, without a deadline.

**Answer checks (`on_answer`, Req 13.9–13.14, 13.17, 13.18).**

```
on_answer(a, conn):
  p = proposals.get(a.proposal_id)
  if p.status in {EXECUTED, DECLINED}: notice(HITL_ALREADY_DECIDED); return               # 13.18
  if a.decision == DECLINE: proposals.cas(p, -> DECLINED); ledger.decline_or_create(p); return   # 13.17, 14.11
  if a.surface == VOICE and a.origin != INTERNAL_VOICE: reject                             # only the backend speaks for VOICE
  if a.surface not in p.allowed_surfaces: reject
  if p.risk_tier == HIGH_CRITICAL:
      ok = a.surface == DESKTOP_DIFF and conn.client_type == "desktop" \
           and conn.render_cell == DEEP_AUDIT_DESKTOP and a.confirmation_step == 2           # 13.9
      if not ok: notice(HITL_APPROVAL_REJECTED); keep deferred (ensure ledger entry); return
      execute(p)                                                                           # 13.10
  elif a.surface in {TAP, DESKTOP_DIFF}:
      if renders_visual(conn.render_cell): execute(p) else reject                         # 13.14
  elif p.risk_tier == LOW: execute(p)                                                      # 13.13
  else: dialogue(p).on_yes(a)                                                              # 13.11
```

`confirmation_step = 2` on a DESKTOP_DIFF answer is the value the Desktop_Client sends only from the enabled confirm control of the split diff modal (Req 22.7). `execute` moves the proposal status with a compare-and-set (`UPDATE … SET status='EXECUTING' WHERE proposal_id=? AND status IN ('AWAITING','DEFERRED')`); a lost race is treated as already decided. It then calls the `MutationExecutor`, sets `EXECUTED`, and resolves the ledger entry if one exists (Req 14.10).

```python
class MutationExecutor(Protocol):
    async def execute(self, p: HitlProposal) -> ExecutionResult: ...
class ExecutorRegistry:                           # longest target_resource prefix wins
    def register(self, prefix: str, ex: MutationExecutor) -> None: ...
class RecordOnlyExecutor(MutationExecutor): ...   # v1 default: records the approved change in L3, returns ok
```

**Double_Confirmation_Dialogue (CAPME-native, Req 13.11, 13.12, 13.16).**

```python
class DialogueState(StrEnum):
    READING_REQUEST; AWAIT_FIRST_YES; READING_BACK; AWAIT_SECOND_YES; EXECUTED; DECLINED; TIMED_OUT

class DoubleConfirmation:
    def __init__(self, p: HitlProposal, audio: AudioAdapter, clock: Clock): ...
    async def start(self) -> None: ...                       # say(summary, key=f"{proposal_id}:req")
    async def on_transcript_answer(self, decision: Decision, t: Transcript) -> None: ...
    async def on_bot_stopped(self, key: str) -> None: ...    # advances READING_* states
    async def on_deadline(self) -> None: ...                 # -> TIMED_OUT, defer APPROVAL_TIMEOUT
```

Rules: every Transcript with `during_bot = true`, or arriving while `audio.is_bot_speaking()`, is ignored. When the read-back utterance (`key = f"{proposal_id}:readback"`, text "Confirm: <target_resource> from <before summary> to <after summary>. Say yes again to apply.") finishes, the dialogue records `turn_seq_at_end = audio.current_turn_seq()`. The second yes is accepted only if `t.turn_seq > turn_seq_at_end`; VoiceGateway increments `turn_seq` when the user starts speaking, so this means the turn began after the read-back ended and is a later turn than the first yes. Deadlines: 60 s from `hitl.request` for the first yes and 60 s from the read-back end for the second (Req 13.16).

**Gate unavailable (Req 13.19).** If `classify_risk`, `route`, or the L3 write raises an unexpected exception, the CAPME_Bridge catches it, defers the proposal with `defer_reason = GATE_UNAVAILABLE`, and executes nothing.

### 13. Continuity_Ledger

**Implements:** Req 14.1–14.17, 13.8, 13.16, 13.17, 19.3, 19.4.

```python
class ContinuityLedger:
    async def create(self, *, message_id: UUID | None, proposal_id: UUID | None, bluf_headline: str,
                     csp_ref: str | None, defer_reason: DeferReason | None, status: LedgerStatus = PINNED_UNRESOLVED,
                     voice_note_transcript: str | None = None) -> LedgerEntry | ExistingEntry: ...
    async def transition(self, entry_id: UUID, to: LedgerStatus) -> LedgerEntry | TransitionRejected: ...
    async def unresolved_for_hydration(self) -> list[LedgerEntry]: ...
    async def find_open_by_message(self, message_id: UUID) -> LedgerEntry | None: ...
```

- **Uniqueness (Req 14.6).** Partial unique index on `message_id WHERE status = 'PINNED_UNRESOLVED' AND message_id IS NOT NULL`. `create` uses `INSERT … ON CONFLICT DO NOTHING` and returns the existing entry unchanged.
- **Transition guard (Req 14.13, 14.14, 14.17).** `UPDATE ledger_entries SET status = :to, resolved_at = :now WHERE entry_id = :id AND status = 'PINNED_UNRESOLVED'`; zero rows changed → `TransitionRejected`. `to` must be RESOLVED, SUPERSEDED, or DECLINED. Because the only writable source state is PINNED_UNRESOLVED, each entry changes status at most once.
- **Direct DECLINED creation.** A DECLINE for a proposal with no ledger entry creates one with status DECLINED and `resolved_at = now` (Req 13.17); this is the only non-PINNED creation.
- **Atomicity (Req 14.4).** Every creation or transition runs in one L3 transaction together with its outbound `ledger.update` journal row. On failure the transaction rolls back, the row is unchanged, and the bridge sends `notice(LEDGER_WRITE_FAILED)` with no `ledger.update`.
- **Pin target (Req 14.5).** The active CSP of the session; `proposal_id` = its proposal if `hitl_proposals.status ∈ {AWAITING}`, else null.
- **Voice memo (Req 14.8).** If created from a voice turn and `contains_pin_memo ≥ 0.70`, store the Transcript text.
- **Supersession (Req 14.9).** After each user turn, a Jev call (`pin_superseded_by_turn`) with state `{turn_text, entries: [{entry_id, bluf_headline, voice_note_transcript}]}` and one Score per entry (levels: "unrelated", "related but still open", "partly answered", "fully answered or replaced"), batched 16 entries per call. Entries scoring ≥ 0.90 move to SUPERSEDED.
- **Hydration (Req 14.15).** `SELECT … WHERE status = 'PINNED_UNRESOLVED' ORDER BY (defer_reason = 'HIGH_CRITICAL_DEFERRED') DESC, created_at ASC, entry_id ASC`, one `ledger.update` per row.

### 14. Voice_Intent_Resolver

**Implements:** Req 15.1–15.16, 4.8, 14.8, 5.1.

One batched Jev call per Transcript (call site `voice_intent`): state = `{text, previous_turns: last 3 user inputs, active_csp: {bluf_headline, grammar_triggers}, awaiting_proposal: bool}`.

| Question | Type | Options / levels | Use |
|---|---|---|---|
| `kinetic_voice_intent` | choice | {EXPAND_WHY, READ_SOURCE, PIN_FOR_DESK, APPROVE_PROPOSAL, DECLINE_PROPOSAL, INLINE_FEEDBACK, SET_MODE, UNRECOGNIZED_NOISE} ∪ active `mapped_action_id`s | Req 15.1 |
| `is_new_request` | noul | — | Req 15.1, 15.4 |
| `contains_pin_memo` | score | "no memo", "a few words of context", "a clear note", "a detailed note" | Req 14.8 |
| `requested_mode` | choice | {MODE_1_KINETIC, MODE_2_GLANCEABLE, MODE_3_DEEP_AUDIT, NONE} | Req 15.13 |

```
resolve(t, digest: bool):
  if t.during_bot: discard; return                                       # 15.8 (stops were handled by AudioAdapter)
  retry = now <= clarification_ended_at + 5 s and not retry_used          # 15.5
  ans = jev(voice_intent, timeout)                                        # None on error/timeout/not ready (15.7)
  if ans and max_p(ans.kinetic_voice_intent) >= 0.80:                     # 15.2
      dispatch(argmax, ans); return
  if is_stop_phrase(t.text): dispatch(control stop); return              # 15.3
  if is_digest_request(t.text): say(active.bluf_headline + " " + active.voice_options_prompt); return
  if ans is None: csp_pipeline.run_turn(t.text); return                  # 15.7 (neither matcher returned true)
  if ans.is_new_request.probability_true >= 0.80: csp_pipeline.run_turn(t.text); return   # 15.4
  if retry: retry_used = True; discard silently; return                  # 15.6
  say("Say again?"); notice(CLARIFICATION); clarification_ended_at = <bot_stopped time of that utterance>   # 15.5
```

The `is_new_request` branch comes after both matchers, so stop phrases and digest requests keep their Req 15.3 behaviour (Req 15.4). When the Jev call fails or times out, a Transcript that neither matcher claims starts a new user turn without consulting `is_new_request` (Req 15.7). Every new turn passes its HITL_Proposals through the Mutation_Risk_Gate like any other turn (Req 15.16).

**Dispatch table.**

| Action | Behaviour | Req |
|---|---|---|
| EXPAND_WHY, READ_SOURCE | KineticRenderer speech for the active CSP | 6.4 |
| PIN_FOR_DESK | `ledger.create(... USER_PIN ...)` with memo rule | 14.5, 14.8 |
| APPROVE_PROPOSAL | `MutationRiskGate.on_answer(APPROVE, surface=VOICE, origin=INTERNAL_VOICE)` | 15.10 |
| DECLINE_PROPOSAL | `on_answer(DECLINE, VOICE)` | 15.11, 13.17 |
| other `mapped_action_id` | follow-up turn: `run_turn(phrase, action_id=…)` | 15.1 |
| INLINE_FEEDBACK | `FeedbackRouter.from_natural_language(t.text)` | 15.14 |
| SET_MODE | `requested_mode` ≠ NONE → manual selection (component 5); NONE → clarification path | 15.13 |
| UNRECOGNIZED_NOISE | discard silently | 15.9 |
| nothing pending | EXPAND_WHY, READ_SOURCE, PIN_FOR_DESK with no active CSP, or APPROVE_PROPOSAL or DECLINE_PROPOSAL with no awaiting proposal → say "Nothing is pending right now." (5 words) | 15.12 |

**Budget (Req 15.15).** Measured from `on_transcript` entry to dispatch call. Dev/test: Jev timeout 600 ms + ≤ 50 ms local work < 800 ms. Prod: 100 ms timeout + ≤ 30 ms < 150 ms. `contains_pin_memo` and `requested_mode` ride in the same call, so they add no round trip.

### 15. Affect estimation (phone) and combination (backend)

**Implements:** Req 16.1–16.15, 10.2, 19.2.

**Reference device (Req 16.3).** An Android phone with a Snapdragon 7 Gen 1–class SoC (or newer), 8 GB RAM, Android 13+. The same device is the reference for Req 20.9.

**Phone inputs.** All stay on the phone (Req 16.4).

| Input | Source | Window |
|---|---|---|
| `m_i = |a_i|` | `Sensor.TYPE_LINEAR_ACCELERATION` at 50 Hz | last 10 s (500 samples) |
| activity | Activity Recognition Transition API, else UNKNOWN | latest |
| inter-turn latency `L` | voice: `notice(SPEECH_ENDED)` receipt → next `notice(USER_TURN_STARTED)` receipt; text: `csp.ready` receipt → next `text.input` send | per turn |
| retries `R` | `notice(CLARIFICATION)` received, plus a `text.input` sent within 15 s of the previous one with no `csp.ready` in between | last 120 s |
| barge-ins `Bg` | `USER_TURN_STARTED` received after `SPEECH_STARTED` and before the matching `SPEECH_ENDED` | last 120 s |
| session length `T` | minutes since session start | — |
| turns `N60`, `Nsess` | user turns in last 60 s / in session | — |

**Formulas (deterministic, no classifier; Req 16.1).** `sat(x) = min(1, max(0, x))`.

| Component | Formula |
|---|---|
| Arousal_phys | σ = stddev(m) over the window; `A_motion = sat(σ / 4.0 m/s²)`. Activity prior `p`: STILL 0.0, IN_VEHICLE 0.15, WALKING 0.35, ON_BICYCLE 0.60, RUNNING 0.85. If activity is known: `0.6·A_motion + 0.4·p`; if UNKNOWN: `A_motion`. |
| Fatigue_cog | `sat(0.5·sat(T / 120) + 0.5·sat((L_med − L_base) / 3.0 s))`, where `L_med` = median of the last 5 latencies and `L_base` = median of the first 5 latencies of the session (1.5 s until 5 exist). The latency term is 0 with fewer than 2 latencies. |
| Frustration_ui (phone part) | `sat(0.2·R + 0.25·min(1, Bg))` |
| Urgency_task (phone part) | `sat(0.6·sat((2.0 s − L_last) / 1.5 s) + 0.4·sat(N60 / 6))`; the latency term is 0 with no latency yet |
| confidence | `0.4·[accelerometer coverage ≥ 80% of the window] + 0.3·[activity ≠ UNKNOWN] + 0.3·sat(Nsess / 3)` |

Calibration points: running with σ ≈ 4.5 m/s² gives Arousal 0.94 and a headline ceiling of 15 words; walking with σ ≈ 1.5 gives 0.37 and no compression; a still user gives ≈ 0.05.

**Cadence (Req 16.2, 16.3, 16.6).** A `Handler` tick every 5 s (twice the required rate) computes the estimate in O(500) arithmetic, well under the 15 ms p95 budget, and sends `mode.state` immediately. If `confidence < 0.40`, `affect` is null.

**Backend text components (Req 16.7–16.11).** On every `text.input` or Transcript, the Jev call `text_affect` (state = new text + previous 3 user inputs from the CAPME_Bridge only, Req 16.8): `noul` `is_semantic_reask`, Choice `message_stance` ∈ {VENTING, ASKING, DECIDING, EXPLICIT_STANCE_CMD}. It runs concurrently with the turn.

```python
def effective_affect(phone: AffectEstimate | None, text: TextAffect | None, now_ms: int) -> AffectEstimate | None:
    if text is None: return phone                                         # Req 16.11
    base = phone or AffectEstimate(0, 0, 0, 0, confidence=0.5, updated_at=now_ms)   # Req 16.10
    f = base.frustration_ui + (0.25 if text.reask_p >= 0.75 else 0) + (0.30 if text.stance == VENTING else 0)
    u = base.urgency_task + (0.20 if text.stance == DECIDING else 0)
    return base.copy(frustration_ui=min(1, f), urgency_task=min(1, u))   # Req 16.9

def latest_affect(session, now_ms) -> AffectEstimate | None:             # Req 16.12, 16.13
    e = session.effective_affect
    return None if e is None or now_ms - e.updated_at > 30_000 else e
```

`updated_at` keeps the phone's value when a phone estimate exists, so staleness tracks the sensor data. Every backend consumer (headline ceiling, bandit context, question gate, w_skip) calls `latest_affect`; `route` never does (Req 16.15).

**Skip weighting (Req 16.14).** A skip = stop phrase or barge-in Transcript during playback of a `bluf_headline`. The Feedback_Router records an L2 negative-salience evidence row with weight `w_skip = max(0, 1 − arousal^1.5)`, or 1 if `latest_affect` is null.

### 16. Feedback_Router, self-evolution (L1–L5), and question budget

**Implements:** Req 17.1–17.14, 18.1–18.14, 19.1–19.8.

#### Feedback_Router

```python
class FeedbackRouter:
    async def route(self, ev: FeedbackEvent, conn: ClientConnection) -> FeedbackOutcome: ...
    async def from_natural_language(self, text: str, session: Session) -> FeedbackOutcome: ...   # Req 17.3
    async def revert(self, diff_id: UUID) -> PolicyEvolutionDiff: ...                          # Req 17.12, 17.14
```

**Validation (Req 17.2).** Reject with `notice(INVALID_PAYLOAD)` and no change if: `message_id` not in L3 `csp_history`; `element_ref` set but its key does not resolve (claim index out of range, unknown node `id`, unknown `priority_rank`); `target = CORRECTNESS` with `element_ref` null or kind not in {CLAIM, NODE}; `target = PRESENTATION` with `knob` null, or another target with non-null `knob` (Req 17.1).

**Natural-language classification (Req 17.3).** Jev call `feedback_classification`: state = `{text, csp: {bluf_headline, claims: [index, statement], nodes: [id, label], attributes: [priority_rank, label]}}`; Choice questions `fb_target`, `fb_kind`, `fb_scope`, `fb_strength`, `fb_knob` (+ NONE), `fb_element` (NONE, `CLAIM:<i>`, `NODE:<id>`, `MATRIX_ATTRIBUTE:<rank>`, capped at 255 options). If any top probability is below 0.50 or the assembled payload fails validation, the feedback is stored as unclassified with no change and no confirmation (the Req 21.17 safe default).

**Routing (Req 17.4–17.6).** Exactly one destination per event:

| `target` | Destination | Effect | Never touches |
|---|---|---|---|
| PRESENTATION | L1 stance policy | knob adjustment per scope; bandit pseudo-reward | derivations, spans, conflict flags, confidences |
| SELECTION | L2 evidence table | row in `salience_evidence` for the nightly batch | same |
| KNOWLEDGE | PersonalKnowledgeModel | `pkm.change` to the phone | same |
| CORRECTNESS | L5 label candidates | row in `calibration_labels` (pending until verified, Req 18.12) | stance and salience policy |

The router receives a frozen CSP and has no import path to `epistemic/conflicts.py` or the derivation writer (Req 17.13).

**Knobs and directions (Req 17.1, 17.10).** Magnitude `m` = 1 (MILD) or 3 (STRONG).

| Knob | Range | Default | TOO_LONG | TOO_SHORT |
|---|---|---|---|---|
| `headline_words` | 12–32 | bandit choice | −2m | +2m |
| `option_count` | 1–3 | 3 | −1 (−2 if STRONG) | +1 (+2 if STRONG) |
| `detail_depth` | 0–2 | 1 | −1 | +1 |
| `pacing` | SLOW, NORMAL, BRISK | NORMAL | one step toward BRISK | one step toward SLOW |

WRONG_TIME and WRONG_MODE give the bandit a reward of −m for the turn's arm and change no knob. `pacing` changes phrasing instructions in the prompt only; Kokoro's rate is fixed because `VoiceGateway.say` exposes no rate parameter, and changing that needs a `transport-layer` task.

**Scopes (Req 17.7–17.9).** Effective knob value precedence: THIS_ONCE (L1 session override) > THIS_CONTEXT (L3 `policy_entries` keyed `(knob, cognitive_mode, activity_state)`, activity UNKNOWN when unavailable) > ALWAYS (pinned rule from the PKM snapshot) > default/bandit. More specific scopes win. ALWAYS writes go to the phone as `pkm.change {op: PUT_ALWAYS_RULE}`; the backend uses the rule after the phone's next `pkm.snapshot` (Req 20.3–20.5). If no phone is connected, the change waits in the journal.

**Confirmation and diff (Req 17.11, 17.12, 17.14).** Each accepted event produces a confirmation of at most 12 words within 2 s: `say` in KINETIC/GLANCEABLE cells, `notice(FEEDBACK_CONFIRMED)` shown on screen in DEEP_AUDIT cells. Templates: "Okay, headlines capped at {n} words {scope phrase}." (≤ 12 words by construction), "Noted, I'll review that tonight.", "Got it, I won't explain {concept} again.", "Thanks, flagged for correction." Each applied policy change writes a `PolicyEvolutionDiff` with `before_value` and `after_value`; `revert(diff_id)` writes `before_value` back to the same `policy_key` in one transaction and sets `reverted_at`.

#### L1: presentation stance bandit (Req 18.1, 18.2)

- Arms: `headline_words ∈ {12, 14, 16, …, 32}` (11 arms).
- Context `x ∈ ℝ¹²`: bias 1; one-hot Cognitive_Mode (3); one-hot activity (STILL, WALKING, RUNNING, ON_BICYCLE, IN_VEHICLE, UNKNOWN); Arousal_phys; Urgency_task (0 when affect is null).
- Model: per arm, Bayesian linear regression with `A_a = λI + Σ x xᵀ`, `b_a = Σ r x`, λ = 1, noise scale v = 0.5. Selection: sample `θ_a ~ N(A_a⁻¹ b_a, v² A_a⁻¹)` and pick `argmax xᵀθ_a` over arms with `12 ≤ arm ≤ headline_ceiling(latest_affect)`; arm 12 is always eligible, so selection is always inside [12, 32] and under the ceiling.
- Rewards per turn: +1 if no negative signal; −m for TOO_LONG, TOO_SHORT, WRONG_TIME, WRONG_MODE on the chosen arm, plus pseudo-reward −m for every longer arm (TOO_LONG) or shorter arm (TOO_SHORT) in the same context; −w_skip for a skip.
- Effective headline target = THIS_ONCE / THIS_CONTEXT / ALWAYS value if set, else the bandit arm; always clamped to [12, ceiling]. The target is a prompt instruction; validation still uses 12 and the ceiling.
- Persistence: in-memory state per process; snapshot to `artifact_versions` (artifact `l1_bandit`) daily and on shutdown.

#### L2: selection and salience (Req 18.3–18.5)

- Priors: `salience_priors(concept_key → δ ∈ [−0.3, 0.3])` in L4. Applied in CSP enrichment: node `criticality_weight' = clamp(w + δ, 0, 1)`; attribute order key `priority_rank − 5·δ`, ties by original rank, then ranks reassigned 1..n. Items without `concept_key` are unaffected. CONFLICT nodes are retained by the pruner regardless of weight.
- Nightly batch (03:00 in the configured time zone): `δ' = clamp(δ + 0.05·Σ m·s, −0.3, 0.3)` with s = +1 for MISSED_ITEM and −1 for NOT_USEFUL, plus skip rows at `−0.02·w_skip`.
- Replay gate: for every CSP in the last 30 days of `csp_history`, apply current and proposed priors, run `glance_select` for the CSP's GLANCEABLE device class, and count an item flagged MISSED_ITEM as recalled if it is in the kept set (NODE) or has rank ≤ 2 (MATRIX_ATTRIBUTE). Activate only if `recall(proposed) ≥ recall(current)`. With zero MISSED_ITEM items in the window, keep the current priors (Req 18.5).

#### L3: PersonalKnowledgeModel (Req 18.6, 18.7, 20.10)

- Item: `{concept_key, aliases, volatility_class ∈ {CORE, ARCH, TRANSIENT}, f0 ∈ [0,1], t0_ms}`; `λ = 0.002, 0.015, 0.055` per day.
- `familiarity(item, now) = f0 · exp(−λ · (now − t0_ms) / 86_400_000)`, applied on every read and promotion.
- A released CSP that references the concept (node `concept_key` or span `entity_key`) produces `pkm.change {op: TOUCH_ITEM}`: `f0 := familiarity(now)`, `t0 := now`. Decay restarts from the current value, so Δt is always "days since last referenced".
- ALREADY_KNEW (KNOWLEDGE): MILD → `f0 := min(1, familiarity(now) + 0.5)`, STRONG → `f0 := 1.0`; `t0 := now`. Unknown concept → `UPSERT_ITEM` with class ARCH by default.

#### L4: generation prompts (Req 18.8, 18.9)

- `prompt_versions(version, system_template, exemplars_json, created_at, status)`; one ACTIVE.
- Regression suite `evolution/regression_suite.py` runs a candidate against `tests/unit/fixtures/l4_regression/*.json` (≥ 30 turns, including ≥ 10 with conflicting bi-temporal spans) through the full pipeline with the real LLM_Provider and `tev1`. Checks: (a) every fixture containing a CONFLICT_DETECTED claim or node yields `dominant_derivation = CONFLICT_DETECTED`; (b) every `bluf_headline` has 12–32 words; (c) every fixture produces a valid CSP within the 2 retries; (d) `earcon_cue` is the first key of `epistemic_summary` in ≥ 95% of streams. Any failure leaves the active version unchanged.

#### L5: truth calibration (Req 18.10–18.13)

- Per Jev question, an isotonic regression (pool-adjacent-violators, implemented in `evolution/calibration.py`, about 40 lines, no scikit-learn dependency) mapping raw probability → calibrated probability. `jev/calibrated.py` applies the active map before any threshold.
- Labels (`calibration_labels`): only (a) an operator-marked WRONG claim or node with a correction text (labels the `span_entailment` answers of that claim as false), or (b) a recorded incident or rollback linked to a `proposal_id` (labels `risk_tier`/`reversible`). Any candidate whose source is an approve/decline decision or presentation feedback is discarded at insert (Req 18.13).
- Fit when ≥ 30 labels exist for the question; holdout = labels with `sha256(label_id) mod 5 == 0`. Activate if `Brier(new, holdout) ≤ Brier(active, holdout)`; record each version's Brier score (Req 18.10, 18.11).

#### Version retention (Req 18.14)

`artifact_versions` stores every learned artifact (`l1_bandit`, `l1_policy_entries`, `l2_priors`, `l4_prompt`, `l5_calibration:<question>`). On activation, the previous active version becomes `PREVIOUS`; rows beyond the active one plus 3 previous are deleted. `rollback(artifact)` makes the newest PREVIOUS active in one transaction.

#### Calibration question budget and reconciliation (Req 19.1–19.8)

```
on_candidate_question(q, session):
  a = latest_affect(session)
  if a and (a.arousal_phys > 0.55 or a.frustration_ui > 0.40 or a.urgency_task > 0.60): discard; return   # 19.2
  if origin mode == MODE_1_KINETIC: ledger.create(CALIBRATION_QUESTION, message_id=None, bluf_headline=q); return  # 19.3
  if question_budget[today_local] >= 2: ledger.create(CALIBRATION_QUESTION, ...); return                  # 19.1
  ask(q); question_budget[today_local] += 1                     # say in GLANCEABLE, notice(CALIBRATION_QUESTION) in DEEP_AUDIT
```

`today_local` uses `CAPME_USER_TZ` (IANA name, default the host zone). Candidate sources: staged policy changes from the nightly batches ("Three policy adjustments staged today — keep them?").

Reconciliation (Req 19.4–19.8): for each turn where an ALWAYS rule set a knob, Jev call `behavior_contradicts_preference` (state: rule, knob value, this turn's interactions from `/api/interactions` and feedback; Score with levels "consistent", "mildly contradicts", "contradicts", "strongly contradicts"). `reconciliation_counters(rule_id)` increments on score ≥ 0.85 and resets to 0 otherwise. At 5, if no open prompt exists for the rule, create one CALIBRATION_QUESTION ledger entry with text built from counts, e.g. "You expanded 8 of the last 10 diagrams. Show 4 nodes by default?". Accept → apply change via `pkm.change`, write a diff, entry RESOLVED. Decline → rule unchanged, entry DECLINED, counter 0. Reconciliation prompts are desk items, not proactive questions, so they bypass Req 19.1–19.3.

### 17. Memory tiers

**Implements:** Req 20.1–20.10.

| Data | Home tier | Store |
|---|---|---|
| Current CSP, Cognitive_Mode, AffectEstimate, THIS_ONCE overrides, dialogue state, bandit working state | L1 (backend and phone, separately) | `memory/l1.py` `SessionMemory` dicts; phone `SessionState` objects |
| PersonalKnowledgeModel, ALWAYS rules, phone wire journal and processed ids | L2 | Android Room `capme_l2.db` |
| Continuity_Ledger, CSP history, HITL proposals, feedback events, Policy_Evolution_Diffs, policy entries, staged policy changes, artifact versions, question budget, reconciliation counters, Wire_Protocol journal and processed ids, calibration labels, interactions | L3 | `data/capme_l3.db` |
| Bi-temporal ProvenanceSpans, open conflicts, sources and segments, salience priors and evidence, Jev decision telemetry, risk cache | L4 | `data/capme_l4.db` |
| Backend copy of PKM and ALWAYS rules | replica of L2, not a home tier (Req 20.8) | L1 `PkmReplica` |

**PKM sync (Req 20.3–20.5).**

```mermaid
sequenceDiagram
  participant A as Android_App (L2 authoritative)
  participant B as Backend (read-only replica)
  A->>B: pkm.snapshot {pkm, always_rules}  (on connect, and within 1 s of any L2 change)
  B->>B: replace replica whole
  Note over B: KNOWLEDGE feedback, ALWAYS rule, accepted reconciliation, TOUCH
  B->>A: pkm.change {change}
  A->>A: apply to L2 (idempotent by change_id)
  A->>B: pkm.snapshot (full)
```

With no snapshot, every backend component sees an empty PKM and no ALWAYS rules (Req 20.5). `pkm.change` ops are idempotent by `change_id`, so a replayed change is harmless (Req 3.6).

**Latency targets (Req 20.9).** Backend reference hardware: x86-64, 8 or more cores, 32 GB RAM, NVMe SSD, NVIDIA RTX 2070 SUPER 8 GB (which also hosts Ollama `tev1`). Targets at p95: backend L1 ≤ 5 ms, L3 ≤ 50 ms, L4 ≤ 200 ms; phone L1 ≤ 5 ms, L2 ≤ 20 ms on the Req 16.3 reference device. SQLite settings: `journal_mode=WAL`, `synchronous=NORMAL`, `busy_timeout=2000`, one writer connection per database behind an `asyncio.Lock`, a small reader pool. All tables used on hot paths have covering indexes (see DDL).

### 18. Jev_Classifier

**Implements:** Req 21.1–21.24, 24.34.

```python
# jev/client.py
QuestionType = Literal["choice", "score", "noul"]

class JevQuestion(BaseModel):
    type: QuestionType
    instructions: str
    criteria: dict[str, str | None] | list[str] | None      # choice: option -> description; score: ordered levels

class JevChoiceResult(BaseModel):  top_choice: str; probabilities: dict[str, float]; confidence: float; model_version: str
class JevScoreResult(BaseModel):   value: float; level_probabilities: list[float]; confidence: float; model_version: str
class JevBoolResult(BaseModel):    probability_true: float; confidence: float; model_version: str
JevResult = JevChoiceResult | JevScoreResult | JevBoolResult

class JevClient(Protocol):
    async def evaluate(self, state: dict | str, questions: dict[str, JevQuestion], *,
                       timeout_s: float) -> dict[str, JevResult]: ...     # same keys, request order (Req 21.5)
    @property
    def ready(self) -> bool: ...

class OllamaJevClient(JevClient):
    def __init__(self, host: str, model: str = "tev1", keep_alive: str = "30m"): ...
    async def warm_up(self) -> None: ...                    # Req 21.12
    async def model_version(self) -> str: ...               # "tev1@sha256:<digest>" (Req 21.11)
```

**Wire mapping (Req 21.1–21.4, 21.10).** Request: `POST {OLLAMA_HOST}/v1/systemone` with `{"model": "tev1", "state": …, "questions": {…}}`; Bool is sent as type `noul`. Response mapping:

| API answer | Result | Notes |
|---|---|---|
| `{"type":"choice","choice","probabilities","confidence"}` | `JevChoiceResult` | probabilities renormalised to sum to 1 (±1e-6) |
| `{"type":"score","score","probabilities","legend","confidence"}` | `JevScoreResult` | `value = score / (n − 1)` for n levels; levels from `legend` order |
| `{"type":"noul","noul"}` | `JevBoolResult` | `confidence = 2·|p − 0.5|` because the API returns no confidence for `noul` |

**Environment (Req 21.7–21.9).** `CAPME_ENV ∈ {dev, test, prod}`. dev/test: always `OllamaJevClient(OLLAMA_HOST, "tev1")`; if `JEV_PROVIDER` is set to anything other than `ollama`, or `JEV_API_KEY` is set, startup fails with "hosted Jev provider configured in dev/test". prod: `JEV_PROVIDER` (default `ollama`) and `JEV_MODEL` (default `tev1`); a hosted provider uses `HostedJevClient` with the same interface and `JEV_API_KEY`.

**Warm-up and readiness (Req 21.12–21.14).** At startup: `POST {OLLAMA_HOST}/api/generate {"model": "tev1", "keep_alive": "30m"}` (loads the model), then a probe `/v1/systemone` call with one `noul` question. `ready = True` only after the probe returns a valid answer; `GET /api/status` reports `{classifier_ready, reason}`. On failure (unreachable, model missing per `GET /api/tags`) the backend still starts and retries every 30 s. While not ready, `evaluate` raises `NotReady` without network I/O and callers apply their safe default.

**Call-site registry (Req 21.15–21.17, 21.6).** Every call goes through `callsites.call(site, state, questions)`, which applies the site timeout, maps any error, timeout, or `NotReady` to the site's safe default for every question in the batch, applies L5 calibration, checks degraded status (Req 21.23), and enqueues the L4 decision-log write without awaiting it (Req 21.18, 21.19).

| Call site | Questions | dev/test timeout | prod timeout | Safe default |
|---|---|---|---|---|
| `mutation_risk` | `risk_tier`, `reversible` | 1000 ms | 150 ms | HIGH_CRITICAL, 0.0 |
| `voice_intent` | `kinetic_voice_intent`, `is_new_request`, `contains_pin_memo`, `requested_mode` | 600 ms | 100 ms | matchers, then a new user turn; memo false |
| `claim_derivation` | wraps all `span_entailment` calls of one claim | 1000 ms | 300 ms | SPECULATIVE_EXTRAPOLATION |
| `span_entailment` | `e_i_j` per (proposition, span) | 1000 ms | 300 ms | probability 0.0 (citation removed) |
| `pin_memo` (in `voice_intent` batch) | `contains_pin_memo` | 1000 ms | 300 ms | false |
| `pin_superseded_by_turn` | one Score per entry | 1000 ms | 300 ms | false |
| `behavior_contradicts_preference` | one Score | 1000 ms | 300 ms | false |
| `feedback_classification` | `fb_*` | 1000 ms | 300 ms | unclassified, no change, no confirmation |
| `text_affect` | `is_semantic_reask`, `message_stance` | 1000 ms | 300 ms | phone estimate unchanged |

`contains_pin_memo` normally rides in the `voice_intent` batch and inherits its timeout; the `pin_memo` row applies when it is asked alone (a Pin for Desk tap with a pending voice note). All timeouts are overridable by `CAPME_JEV_TIMEOUT_<SITE>_MS` (Req 21.16). Thresholds (0.50, 0.70, 0.75, 0.80, 0.85, 0.90, 0.95) are compared in the calling component, never in the client (Req 21.20).

**Evaluation sets (Req 21.21–21.24).** `verification/jev_eval/<question>.jsonl`, one `{state, question, label}` per line, ≥ 50 lines per question. `jev/eval.py` runs when `model_version` differs from the last recorded run (checked at startup and after each warm-up), computes accuracy, Brier score, expected calibration error (10 equal-width bins), and p50/p95 latency, and appends a JEV_EVAL event to the Verification_Log. A question below its minimum is marked degraded: `callsites.call` returns its safe default without using the classifier result, and `/api/status` lists it.

Starting per-question minimum accuracy, to be revisited after the first JEV_EVAL run:

| Question | Minimum accuracy |
|---|---|
| `risk_tier` | 0.90 |
| `reversible` (thresholded at 0.95) | 0.90 |
| `kinetic_voice_intent` | 0.85 |
| span entailment (`e_i_j`) | 0.85 |
| claim derivation (end-to-end derivation vs label) | 0.80 |
| `is_semantic_reask`, `message_stance`, `contains_pin_memo`, `pin_superseded_by_turn`, `behavior_contradicts_preference`, feedback classification, `is_new_request`, `requested_mode` | 0.75 |

### 19. Desktop_Client

**Implements:** Req 22.1–22.11, 3.4–3.8, 5.4, 6.7, 6.9, 9.2.

```
src/desktop/src/
  main.tsx                 # token prompt (sessionStorage), app bootstrap
  wire/WireClient.ts       # WebSocket, envelope validation, ack, journal (IndexedDB), dedupe, reconnect
  mode/DesktopMode.ts      # focus rule, manual toggle, mode.state
  compiler/, pruner/, viewport/, allen/   # D-4 pure functions
  earcon/EarconEngine.ts   # Web Audio
  cells/GlanceableDesktop.tsx, DeepAuditDesktop.tsx, KineticDesktop.tsx (empty plan, chrome only)
  diff/SplitDiffModal.tsx  # 2 s gate
  ledger/LedgerPanel.tsx   # hydration list in received order (Req 22.8)
  keyboard/HudKeys.ts      # Space / P
```

```ts
class WireClient {
  constructor(url: string, token: string, clientId: string);
  connect(): void;
  send<T extends ClientEvent>(type: T["type"], payload: T["payload"]): Promise<string>;   // returns envelope id
  on<T extends ServerEvent>(type: T["type"], h: (p: T["payload"], env: Envelope) => void): void;
  readonly status: "connected" | "disconnected" | "connecting";
}
```

- **Transport (Req 22.1, 22.3).** `wss://<backend host>/ws?client_id=…&client_type=desktop` with subprotocol `capme.bearer.<token>`.
- **Reconnect (Req 22.4).** On a close not initiated by the user: show the disconnected banner, disable every approve and confirm control (a global `connected` flag read by those components), retry with delays 0.5, 1, 2, 4, then 5 s repeating; never above 5 s. On reconnect, resend the journal before new envelopes (Req 3.7).
- **Diff modal gate (Req 22.6, 22.7).** Two `IntersectionObserver`s (threshold 1.0) on the `state_before` and `state_after` panes plus `document.visibilityState`. A timer starts when both panes are fully visible and the document is visible, resets when either condition breaks or the modal reopens, and enables Confirm at 2,000 ms. Clicking enabled Confirm sends `hitl.answer {APPROVE, DESKTOP_DIFF, confirmation_step: 2}`.
- **HUD keys (Req 22.9–22.11).** A `keydown` listener on `window` ignores events whose target is `input`, `textarea`, `select`, or `[contenteditable]`. In GLANCEABLE_DESKTOP: Space with an awaiting LOW/MEDIUM proposal → `hitl.answer {APPROVE, TAP, confirmation_step: 1}` and `preventDefault`; Space with none or HIGH_CRITICAL → nothing; P → `POST /api/ledger/pin {message_id: displayed CSP}`.
- **TLS (Req 22.1, 22.2).** Served by uvicorn with `ssl_certfile = CAPME_TLS_CERT` and `ssl_keyfile = CAPME_TLS_KEY` (for Tailscale hosts, `tailscale cert` produces both). Startup loads both into an `ssl.SSLContext` first; if either is unset or fails to load, the process exits naming the failing item, and no plain-HTTP listener is ever created.

### 20. Security and secrets

**Implements:** Req 23.1–23.11, 21.8, 22.2.

```python
# security/auth.py
def token_ok(presented: str | None, expected: SecretStr) -> bool:
    return presented is not None and hmac.compare_digest(presented.encode(), expected.get_secret_value().encode())   # Req 23.3

class BearerAuthMiddleware:          # pure ASGI middleware, runs before routing
    EXEMPT = (re.compile(r"^/$"), re.compile(r"^/index\.html$"), re.compile(r"^/assets/[\w.\-/]+$"), re.compile(r"^/favicon\.ico$"))
```

- **Checks (Req 23.1, 23.2).** HTTP: `Authorization: Bearer <token>`. WebSocket: `Authorization` header or subprotocol `capme.bearer.<token>`. Missing or invalid → HTTP 401 before any handler runs; for WebSocket the middleware sends a denial response (ASGI `websocket.http.response`) with status 401, so the upgrade never completes. The exempt paths serve only built static files.
- **Bind address (Req 23.4, 23.5).** `CAPME_BIND_ADDRESS` if set (including `0.0.0.0`). Else run `tailscale ip -4` with a 2 s timeout; if it exits 0 and prints an address in 100.64.0.0/10, bind to it; else `127.0.0.1`.
- **Secrets (Req 23.6, 23.7).** Read from environment variables or `CAPME_SECRETS_FILE` (default `config/secrets.env`, listed in `.gitignore`). Startup refuses to run, naming the condition but never the value, if: `CAPME_BEARER_TOKEN` is unset, empty, or shorter than 32 characters; the secrets file is tracked (`git ls-files --error-unmatch <path>` exits 0); TLS items fail (Req 22.2); or a hosted Jev provider is configured in dev/test (Req 21.8).
- **Redaction (Req 23.8, 23.9, 23.11).** `security/redact.py` exposes `redact(text: str) -> str`, used by a `logging.Filter` installed on the root logger, by `log_oracle_event`, and by `submit_langfuse_trace`. It replaces every configured secret value (the token, LLM keys, Langfuse keys) and every match of the configured patterns (`sk-ant-[A-Za-z0-9_\-]{10,}`, `pk-lf-[A-Za-z0-9\-]{10,}`, `sk-lf-[A-Za-z0-9\-]{10,}`, `Bearer\s+\S+`, `capme\.bearer\.\S+`) with `[REDACTED]`. Values are replaced longest first and the pass repeats until no value occurs, so overlapping or adjacent secrets cannot survive. Startup rejects any configured secret shorter than 8 characters or contained in the marker string, which guarantees termination and the redaction invariant.
- **Committed files (Req 23.8).** Hook JSON files reference only environment variable names. A unit test greps the repository (excluding `data/` and git-ignored files) for the configured secret patterns.

## Data Models

Python pydantic v2 definitions are normative. The TypeScript and Kotlin types are generated from the JSON Schema that `capme.csp.models.export_schemas()` writes, so the three stay identical. `Id = constr(pattern=r"^[A-Za-z0-9_.:\-]{1,64}$")`. Every model uses `extra="forbid"` unless noted.

### Enumerations

```python
class EpistemicDerivation(StrEnum): DIRECT_EXTRACTION; MULTI_HOP_INFERENCE; CONFLICT_DETECTED; SPECULATIVE_EXTRAPOLATION
class Earcon(StrEnum): CHIME_VERIFIED; TONE_INFERRED; TONE_SPECULATIVE; ALERT_CONFLICT; PROMPT_HITL
class NodeStatus(StrEnum): NOMINAL; WARNING; CRITICAL; CONFLICT
class TopologyKind(StrEnum): CAUSAL_CHAIN; SYSTEM_ARCHITECTURE; STATE_DIFF; DEPENDENCY_GRAPH; TEMPORAL_TIMELINE
class EdgeKind(StrEnum): DEFAULT; PRECEDES
class SystemErrorKind(StrEnum): PARSE_FAILURE; SCHEMA_FAILURE; VERSION_MISMATCH
class RiskTier(IntEnum): NONE = 0; LOW = 1; MEDIUM = 2; HIGH_CRITICAL = 3      # serialized by name
class Surface(StrEnum): VOICE; TAP; DESKTOP_DIFF
class CognitiveMode(StrEnum): MODE_1_KINETIC; MODE_2_GLANCEABLE; MODE_3_DEEP_AUDIT
class DeviceClass(StrEnum): MOBILE_PORTRAIT_TOUCH; DESKTOP_LANDSCAPE
class RenderCell(StrEnum): KINETIC_MOBILE; KINETIC_DESKTOP; GLANCEABLE_MOBILE; GLANCEABLE_DESKTOP; DEEP_AUDIT_MOBILE; DEEP_AUDIT_DESKTOP
class ActivityState(StrEnum): STILL; WALKING; RUNNING; ON_BICYCLE; IN_VEHICLE; UNKNOWN
class LedgerStatus(StrEnum): PINNED_UNRESOLVED; RESOLVED; SUPERSEDED; DECLINED
class DeferReason(StrEnum): USER_PIN; HIGH_CRITICAL_DEFERRED; APPROVAL_TIMEOUT; GATE_UNAVAILABLE; CALIBRATION_QUESTION
```

Render_Cell table (Req 6.1), identical in all three languages:

| | MOBILE_PORTRAIT_TOUCH | DESKTOP_LANDSCAPE |
|---|---|---|
| MODE_1_KINETIC | KINETIC_MOBILE | KINETIC_DESKTOP |
| MODE_2_GLANCEABLE | GLANCEABLE_MOBILE | GLANCEABLE_DESKTOP |
| MODE_3_DEEP_AUDIT | DEEP_AUDIT_MOBILE | DEEP_AUDIT_DESKTOP |

### CSP (Req 1)

Field order below is the serialization and streaming order (Req 2.4).

```python
class EpistemicSummary(BaseModel):
    earcon_cue: Earcon | None                       # null only in SYSTEM_ERROR
    dominant_derivation: EpistemicDerivation | None # null only in SYSTEM_ERROR
    has_unresolved_conflict: bool

class GrammarTrigger(BaseModel):
    phrase: constr(min_length=1, max_length=80)
    mapped_action_id: Id

class SpokenProjection(BaseModel):
    bluf_headline: str                              # 12-32 words unless SYSTEM_ERROR (Req 1.7)
    voice_options_prompt: str
    grammar_triggers: list[GrammarTrigger]          # <= 3 distinct mapped_action_id

class ProvenanceSpan(BaseModel):
    span_id: Id
    source_title: constr(min_length=1, max_length=300)
    byte_start: conint(ge=0)
    byte_end: conint(gt=0)                          # byte_start < byte_end <= source length
    text: str | None = None                         # set by splicing; LLM value discarded (Req 1.11)
    entity_key: str | None = None
    claim_predicate: str | None = None
    value: str | None = None
    valid_from: AwareDatetime | None = None         # valid time; absent = -inf
    valid_to: AwareDatetime | None = None           # absent = +inf
    recorded_at: AwareDatetime | None = None        # transaction time reported by the source

class AuditClaim(BaseModel):
    statement: constr(min_length=1, max_length=1000)
    derivation: EpistemicDerivation                 # replaced by Jev_Core / Allen (Req 11.1)
    cited_span_ids: list[Id]
    confidence: confloat(ge=0, le=1) | None = None  # extension; computed, LLM value discarded

class TopologyNode(BaseModel):
    id: Id
    label: str | None = None                        # extension; display defaults to id
    status: NodeStatus
    criticality_weight: confloat(ge=0, le=1)
    epistemic_type: EpistemicDerivation
    provenance_span_ids: list[Id]
    concept_key: str | None = None                  # extension (L2 salience, PKM)
    valid_from: AwareDatetime | None = None         # extension (TEMPORAL_TIMELINE)
    valid_to: AwareDatetime | None = None

class TopologyEdge(BaseModel):
    source: Id
    target: Id
    weight: confloat(ge=0, le=1) = 1.0
    kind: EdgeKind = EdgeKind.DEFAULT               # extension; PRECEDES added by Allen_Verifier
    label: str | None = None

class VisualTopology(BaseModel):
    topology_kind: TopologyKind
    nodes: list[TopologyNode]
    edges: list[TopologyEdge]

class MatrixEntity(BaseModel):
    entity_id: Id; label: str; is_anomalous: bool = False

class MatrixAttribute(BaseModel):
    attribute_id: Id; label: str; priority_rank: PositiveInt; unit: str | None = None; concept_key: str | None = None

class MatrixCell(BaseModel):
    entity_id: Id; attribute_id: Id
    value: StrictStr | StrictInt | StrictFloat | None
    provenance_span_ids: list[Id] = []

class ComparativeMatrix(BaseModel):
    entities: list[MatrixEntity]; attributes: list[MatrixAttribute]; cells: list[MatrixCell]

class HitlProposal(BaseModel):
    proposal_id: UUID4 | None = None                # assigned by the pipeline
    target_resource: constr(min_length=1, max_length=300)
    target_scope: constr(pattern=r"^(?!.*(^|/)\.\.(/|$))[^/]+(/[^/]+)*$")
    state_before: JsonValue
    state_after: JsonValue
    human_rationale: constr(min_length=1, max_length=2000)
    risk_tier: RiskTier | None = None               # LLM value discarded; set by Jev_Core + rules
    reversible: confloat(ge=0, le=1) | None = None  # LLM value discarded

class GlossaryEntry(BaseModel):
    concept_key: str; definition: str               # <= 25 words (extension, Req 18.7)

class SystemError(BaseModel):
    kind: SystemErrorKind; reason: constr(max_length=500)

class CSP(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    epistemic_summary: EpistemicSummary
    spoken_projection: SpokenProjection
    csp_version: str                                # MAJOR.MINOR.PATCH (Req 1.2)
    message_id: UUID4
    provenance_ledger: list[ProvenanceSpan]
    audit_claims: list[AuditClaim]
    visual_topology: VisualTopology | None = None
    comparative_matrix: ComparativeMatrix | None = None
    hitl_proposal: HitlProposal | None = None
    glossary: list[GlossaryEntry] | None = None
    system_error: SystemError | None = None
```

Enrichment produces new frozen instances with `model_copy(update=...)`; only the pipeline and `epistemic/conflicts.py` construct updated derivations.

**SYSTEM_ERROR example (Req 1.20).**

```json
{"epistemic_summary":{"earcon_cue":null,"dominant_derivation":null,"has_unresolved_conflict":false},
 "spoken_projection":{"bluf_headline":"That response was malformed. Please retry.","voice_options_prompt":"","grammar_triggers":[]},
 "csp_version":"1.0.0","message_id":"5f0b2a4e-8c1d-4d7e-9b7a-2f3e1c0d9a11",
 "provenance_ledger":[],"audit_claims":[],
 "system_error":{"kind":"SCHEMA_FAILURE","reason":"spoken_projection.bluf_headline: 41 words > 32"}}
```

### HITL classification and routing

```python
class RiskClassification(BaseModel):
    risk_tier: RiskTier; reversible: confloat(ge=0, le=1)
    jev_model_version: str | None                   # None when the safe default was applied
    critical_scope_match: str | None                # matching pattern, if any

class ProposalRecord(BaseModel):                    # L3 hitl_proposals
    proposal_id: UUID4; message_id: UUID4; proposal: HitlProposal; classification: RiskClassification
    allowed_surfaces: list[Surface]
    status: Literal["AWAITING", "DEFERRED", "EXECUTING", "EXECUTED", "DECLINED"]
    deadline_at: int | None; created_at: int; decided_at: int | None
```

### Wire_Protocol (Req 3)

```python
class Envelope(BaseModel):
    v: StrictInt; id: UUID4; type: constr(min_length=1, max_length=64); ts: StrictInt; payload: dict[str, Any]
    model_config = ConfigDict(extra="forbid")
```

Server → client payloads:

| `type` | Payload model |
|---|---|
| `csp.ready` | `{message_id: UUID4, csp: CSP, render_cell: RenderCell}` |
| `earcon.cue` | `{message_id: UUID4, cue: Earcon}` |
| `hitl.request` | `{proposal_id: UUID4, message_id: UUID4, risk_tier: RiskTier, reversible: float, summary: str, allowed_surfaces: list[Surface]}` |
| `ledger.update` | `{entry: LedgerEntry}` |
| `pkm.change` | `{change: PkmChange}` |
| `notice` | `{code: str (UPPER_SNAKE), text: str}` |

Client → server payloads:

| `type` | Payload model |
|---|---|
| `text.input` | `{text: constr(min_length=1, max_length=8000)}` |
| `hitl.answer` | `{proposal_id: UUID4, decision: Literal["APPROVE","DECLINE"], surface: Surface, confirmation_step: Literal[1, 2]}` |
| `mode.state` | `{cognitive_mode: CognitiveMode, device_class: DeviceClass, manual_override: bool, affect: AffectEstimate \| None, activity_state: ActivityState \| None = None}` (`activity_state` is the extension of component 5) |
| `feedback.event` | `FeedbackEvent` |
| `pkm.snapshot` | `{pkm: PkmDocument, always_rules: list[AlwaysRule]}` |
| `control` | `{action: Literal["stop","pause","resume","capme_enable","capme_disable"]}` |
| `ack` | `{id: UUID4}` |

`confirmation_step` meaning: VOICE 1 = first yes, 2 = second yes (internal only); TAP 1; DESKTOP_DIFF 2 = confirm action of the split diff modal.

### Continuity_Ledger entry (Req 14.1, 14.2)

```python
class LedgerEntry(BaseModel):
    entry_id: UUID4
    message_id: UUID4 | None                        # null only for CALIBRATION_QUESTION
    proposal_id: UUID4 | None
    bluf_headline: str                              # question text for CALIBRATION_QUESTION
    csp_ref: str | None                             # "csp_history:<message_id>"; null only for CALIBRATION_QUESTION
    status: LedgerStatus
    defer_reason: DeferReason | None
    voice_note_transcript: str | None
    created_at: int                                 # epoch ms
    resolved_at: int | None
```

A model validator enforces the null rules of Req 14.1 (`message_id` and `csp_ref` null iff `defer_reason == CALIBRATION_QUESTION`).

### AffectEstimate (Req 16.1)

```python
class AffectEstimate(BaseModel):
    arousal_phys: confloat(ge=0, le=1)
    frustration_ui: confloat(ge=0, le=1)
    urgency_task: confloat(ge=0, le=1)
    fatigue_cog: confloat(ge=0, le=1)
    confidence: confloat(ge=0, le=1)
    updated_at: StrictInt                           # epoch ms

class TextAffect(BaseModel):
    reask_p: confloat(ge=0, le=1); stance: Literal["VENTING","ASKING","DECIDING","EXPLICIT_STANCE_CMD"]
```

### feedback.event (Req 17.1)

```python
class ElementRef(BaseModel):
    element_kind: Literal["CLAIM", "NODE", "MATRIX_ATTRIBUTE"]
    element_key: StrictInt | Id                     # claim index (int), node id (str), or priority_rank (int)

class FeedbackEvent(BaseModel):
    message_id: UUID4
    element_ref: ElementRef | None
    target: Literal["PRESENTATION", "SELECTION", "KNOWLEDGE", "CORRECTNESS"]
    kind: Literal["TOO_LONG", "TOO_SHORT", "WRONG_TIME", "WRONG_MODE", "NOT_USEFUL", "MISSED_ITEM", "ALREADY_KNEW", "WRONG"]
    scope: Literal["THIS_ONCE", "THIS_CONTEXT", "ALWAYS"]
    strength: Literal["MILD", "STRONG"]
    knob: Literal["headline_words", "option_count", "detail_depth", "pacing"] | None
```

A model validator enforces `knob` required iff `target == PRESENTATION` and the CORRECTNESS `element_ref` rule; existence checks against the CSP run in the router (Req 17.2).

### Policy_Evolution_Diff (Req 17.12, 19.7)

```python
class PolicyEvolutionDiff(BaseModel):
    diff_id: UUID4
    created_at: int
    layer: Literal["L1", "L2", "L3", "L4", "L5"]
    policy_key: str            # e.g. "L1:headline_words:THIS_CONTEXT:MODE_1_KINETIC:RUNNING", "L1:headline_words:ALWAYS"
    scope: Literal["THIS_ONCE", "THIS_CONTEXT", "ALWAYS", "BATCH"]
    before_value: JsonValue    # null = no entry existed
    after_value: JsonValue
    cause: dict[str, str]      # {"feedback_id": ...} or {"ledger_entry_id": ...}
    reverted_at: int | None = None
```

### PersonalKnowledgeModel (Req 18.6, 20.2–20.4)

```python
class PkmItem(BaseModel):
    concept_key: constr(min_length=1, max_length=200)
    aliases: list[str] = []
    volatility_class: Literal["CORE", "ARCH", "TRANSIENT"]
    f0: confloat(ge=0, le=1)
    t0_ms: StrictInt           # last referenced (released CSP or KNOWLEDGE event)

class PkmDocument(BaseModel):
    schema_version: Literal[1] = 1
    items: list[PkmItem]

class AlwaysRule(BaseModel):
    rule_id: UUID4; knob: Literal["headline_words", "option_count", "detail_depth", "pacing"]
    value: StrictInt | StrictStr; created_at: int; source: dict[str, str]

class PkmChange(BaseModel):
    change_id: UUID4
    op: Literal["UPSERT_ITEM", "TOUCH_ITEM", "PUT_ALWAYS_RULE", "DELETE_ALWAYS_RULE"]
    item: PkmItem | None = None
    concept_key: str | None = None   # TOUCH_ITEM
    rule: AlwaysRule | None = None
    rule_id: UUID4 | None = None     # DELETE_ALWAYS_RULE
    at_ms: StrictInt
```

### Jev request and answer types

Defined in component 18 (`JevQuestion`, `JevChoiceResult`, `JevScoreResult`, `JevBoolResult`). Raw API shapes:

```json
// request
{"model":"tev1","state":{"text":"pin that, it's about the prod rollout"},
 "questions":{"kinetic_voice_intent":{"type":"choice","instructions":"Which action does the user want?",
                "criteria":{"EXPAND_WHY":null,"READ_SOURCE":null,"PIN_FOR_DESK":null,"APPROVE_PROPOSAL":null,
                            "DECLINE_PROPOSAL":null,"INLINE_FEEDBACK":null,"SET_MODE":null,"UNRECOGNIZED_NOISE":null}},
              "is_new_request":{"type":"noul","instructions":"Is this a new question or request rather than a command?"},
              "contains_pin_memo":{"type":"score","instructions":"How much note content beyond the command?",
                "criteria":["no memo","a few words of context","a clear note","a detailed note"]}}}
// answer (per question)
{"type":"choice","choice":"PIN_FOR_DESK","confidence":0.94,"probabilities":{"PIN_FOR_DESK":0.97,"...":0.03}}
{"type":"noul","noul":0.04}
{"type":"score","score":1.8,"confidence":0.81,"legend":{"0":"no memo","1":"...","2":"...","3":"..."},"probabilities":{"0":0.05,"1":0.2,"2":0.65,"3":0.1}}
```

Here `contains_pin_memo` normalises to 1.8 / 3 = 0.60, below the 0.70 memo threshold.

### L3 DDL (`data/capme_l3.db`)

```sql
PRAGMA journal_mode = WAL;

CREATE TABLE csp_history (
  message_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, created_at INTEGER NOT NULL,
  turn_text TEXT, csp_json TEXT NOT NULL, origin_render_cell TEXT NOT NULL);
CREATE INDEX csp_history_created ON csp_history(created_at);

CREATE TABLE wire_journal (
  envelope_id TEXT PRIMARY KEY, client_id TEXT NOT NULL, seq INTEGER NOT NULL,
  envelope_json TEXT NOT NULL, created_at INTEGER NOT NULL);
CREATE UNIQUE INDEX wire_journal_order ON wire_journal(client_id, seq);

CREATE TABLE processed_envelopes (
  envelope_id TEXT PRIMARY KEY, client_id TEXT NOT NULL, processed_at INTEGER NOT NULL);
CREATE INDEX processed_envelopes_age ON processed_envelopes(processed_at);

CREATE TABLE ledger_entries (
  entry_id TEXT PRIMARY KEY, message_id TEXT, proposal_id TEXT, bluf_headline TEXT NOT NULL,
  csp_ref TEXT,
  status TEXT NOT NULL CHECK (status IN ('PINNED_UNRESOLVED','RESOLVED','SUPERSEDED','DECLINED')),
  defer_reason TEXT CHECK (defer_reason IN ('USER_PIN','HIGH_CRITICAL_DEFERRED','APPROVAL_TIMEOUT','GATE_UNAVAILABLE','CALIBRATION_QUESTION')),
  voice_note_transcript TEXT, created_at INTEGER NOT NULL, resolved_at INTEGER,
  CHECK ((COALESCE(defer_reason, '') = 'CALIBRATION_QUESTION') = (message_id IS NULL)),
  CHECK ((COALESCE(defer_reason, '') = 'CALIBRATION_QUESTION') = (csp_ref IS NULL)),
  CHECK ((status = 'PINNED_UNRESOLVED') = (resolved_at IS NULL)));
CREATE UNIQUE INDEX ledger_one_open_per_message ON ledger_entries(message_id)
  WHERE status = 'PINNED_UNRESOLVED' AND message_id IS NOT NULL;
CREATE INDEX ledger_hydration ON ledger_entries(status, defer_reason, created_at);

CREATE TABLE hitl_proposals (
  proposal_id TEXT PRIMARY KEY, message_id TEXT NOT NULL, proposal_json TEXT NOT NULL,
  risk_tier TEXT NOT NULL, reversible REAL NOT NULL, allowed_surfaces TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('AWAITING','DEFERRED','EXECUTING','EXECUTED','DECLINED')),
  deadline_at INTEGER, created_at INTEGER NOT NULL, decided_at INTEGER);
CREATE INDEX hitl_deadline ON hitl_proposals(status, deadline_at);

CREATE TABLE feedback_events (
  feedback_id TEXT PRIMARY KEY, message_id TEXT NOT NULL, payload_json TEXT, raw_text TEXT,
  classified INTEGER NOT NULL, destination TEXT, received_at INTEGER NOT NULL);

CREATE TABLE interactions (
  interaction_id TEXT PRIMARY KEY, message_id TEXT NOT NULL, action TEXT NOT NULL,
  element_ref_json TEXT, at_ms INTEGER NOT NULL);

CREATE TABLE policy_entries (                 -- THIS_CONTEXT values
  policy_key TEXT PRIMARY KEY, value_json TEXT NOT NULL, updated_at INTEGER NOT NULL);

CREATE TABLE policy_diffs (
  diff_id TEXT PRIMARY KEY, created_at INTEGER NOT NULL, layer TEXT NOT NULL, policy_key TEXT NOT NULL,
  scope TEXT NOT NULL, before_json TEXT, after_json TEXT, cause_json TEXT NOT NULL, reverted_at INTEGER);

CREATE TABLE staged_policy_changes (
  change_id TEXT PRIMARY KEY, layer TEXT NOT NULL, payload_json TEXT NOT NULL, created_at INTEGER NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('STAGED','ACTIVATED','REJECTED')));

CREATE TABLE artifact_versions (
  artifact TEXT NOT NULL, version INTEGER NOT NULL, layer TEXT NOT NULL, blob BLOB NOT NULL,
  metrics_json TEXT, created_at INTEGER NOT NULL,
  state TEXT NOT NULL CHECK (state IN ('ACTIVE','PREVIOUS','CANDIDATE','REJECTED')),
  PRIMARY KEY (artifact, version));
CREATE UNIQUE INDEX artifact_one_active ON artifact_versions(artifact) WHERE state = 'ACTIVE';

CREATE TABLE prompt_versions (
  version INTEGER PRIMARY KEY, system_template TEXT NOT NULL, exemplars_json TEXT NOT NULL,
  created_at INTEGER NOT NULL, status TEXT NOT NULL, regression_report_json TEXT);

CREATE TABLE calibration_labels (
  label_id TEXT PRIMARY KEY, question TEXT NOT NULL, raw_prob REAL NOT NULL, outcome INTEGER NOT NULL,
  source_kind TEXT NOT NULL CHECK (source_kind IN ('WRONG_WITH_CORRECTION','INCIDENT','ROLLBACK')),
  source_ref TEXT NOT NULL, created_at INTEGER NOT NULL);

CREATE TABLE question_budget (local_date TEXT PRIMARY KEY, asked_count INTEGER NOT NULL);

CREATE TABLE reconciliation_counters (
  rule_id TEXT PRIMARY KEY, consecutive_count INTEGER NOT NULL, open_entry_id TEXT);
```

The `source_kind` CHECK makes Req 18.13 structural: a label from an approve/decline decision or presentation feedback cannot be stored.

### L4 DDL (`data/capme_l4.db`)

```sql
PRAGMA journal_mode = WAL;

CREATE TABLE sources (
  source_id TEXT PRIMARY KEY,                  -- sha256 of content
  title TEXT NOT NULL UNIQUE, path TEXT NOT NULL, byte_length INTEGER NOT NULL, registered_at INTEGER NOT NULL);

CREATE VIRTUAL TABLE source_segments USING fts5(
  text, source_id UNINDEXED, byte_start UNINDEXED, byte_end UNINDEXED, tokenize = 'unicode61');

CREATE TABLE provenance_spans (
  row_id INTEGER PRIMARY KEY, message_id TEXT NOT NULL, span_id TEXT NOT NULL, source_id TEXT NOT NULL,
  source_title TEXT NOT NULL, byte_start INTEGER NOT NULL, byte_end INTEGER NOT NULL,
  entity_key TEXT, claim_predicate TEXT, value TEXT,
  valid_from_ms INTEGER, valid_to_ms INTEGER,  -- NULL = -inf / +inf
  recorded_at_ms INTEGER,
  tx_from_ms INTEGER NOT NULL, tx_to_ms INTEGER, -- transaction time; tx_to NULL = current record
  UNIQUE (message_id, span_id));
CREATE INDEX spans_key_current ON provenance_spans(entity_key, claim_predicate, tx_to_ms);

CREATE TABLE open_conflicts (
  entity_key TEXT NOT NULL, claim_predicate TEXT NOT NULL, opened_at INTEGER NOT NULL, closed_at INTEGER,
  PRIMARY KEY (entity_key, claim_predicate, opened_at));

CREATE TABLE salience_priors (
  concept_key TEXT PRIMARY KEY, delta REAL NOT NULL CHECK (delta BETWEEN -0.3 AND 0.3),
  version INTEGER NOT NULL, updated_at INTEGER NOT NULL);

CREATE TABLE salience_evidence (
  evidence_id TEXT PRIMARY KEY, concept_key TEXT NOT NULL, message_id TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('MISSED_ITEM','NOT_USEFUL','SKIP')), weight REAL NOT NULL, at_ms INTEGER NOT NULL);

CREATE TABLE jev_decisions (
  decision_id TEXT PRIMARY KEY, call_site TEXT NOT NULL, inputs_sha256 TEXT NOT NULL,
  outputs_json TEXT NOT NULL, model_version TEXT NOT NULL, latency_ms REAL NOT NULL,
  safe_default_applied INTEGER NOT NULL, created_at INTEGER NOT NULL);
CREATE INDEX jev_decisions_site_time ON jev_decisions(call_site, created_at);

CREATE TABLE risk_cache (
  proposal_sha256 TEXT PRIMARY KEY, risk_tier TEXT NOT NULL, reversible REAL NOT NULL,
  model_version TEXT NOT NULL, created_at INTEGER NOT NULL);
```

`risk_cache` stores only Jev-derived classifications; safe-default results are not cached, so a later successful call can replace a timeout result.

### Android L2 (Room) tables

| Table | Columns |
|---|---|
| `pkm_items` | `concept_key` PK, `aliases_json`, `volatility_class`, `f0`, `t0_ms` |
| `always_rules` | `rule_id` PK, `knob`, `value_json`, `created_at`, `source_json` |
| `applied_changes` | `change_id` PK, `applied_at` (idempotent `pkm.change`) |
| `journal` | `envelope_id` PK, `seq` unique, `envelope_json`, `created_at` |
| `processed` | `envelope_id` PK, `processed_at` |

## Verification Pipeline

**Implements:** Req 24.1–24.35, 25.1–25.12, 26.1–26.19, 21.21–21.24, 4.10, 23.8–23.10.

The pipeline is a Python package, `src/capme_verification/`, used in two ways: as the stdio MCP server `capme-verification`, and in-process by the two Kiro hooks through a small CLI. Both call the same core functions, so a hook and an agent calling an MCP_Tool get identical behaviour.

```mermaid
flowchart LR
  subgraph Kiro
    PRE[PreTaskExec_Hook<br/>verification-pretask.json]
    POST[PostTaskExec_Hook<br/>verification-posttask.json]
    B[Builder agent]
  end
  CLI[capme_verification.hook<br/>pre / post]
  MCP[capme-verification<br/>MCP server, stdio]
  CORE[core: tiers, gate_status, snapshots, scope,<br/>stage0, stubs, harness, mutation, log, report]
  AG[MCP-hosted agents:<br/>Verifier_Compiler, Vanilla_Baseline_Agent, Arbiter_Agent]
  LOG[(verification_log.jsonl)]
  GS[(gate_status.json)]
  LF[(Langfuse)]
  GIT[(git refs/capme/*<br/>temporary worktrees)]
  PRE --> CLI
  POST --> CLI
  B -. MCP tools .-> MCP
  CLI --> CORE
  MCP --> CORE
  CORE --> AG
  CORE --> LOG
  CORE --> GS
  CORE --> GIT
  AG --> LF
  CORE --> LF
```

### Pipeline design decisions

| ID | Decision | Rationale | Traces to |
|---|---|---|---|
| V-1 | The Verifier_Compiler, Vanilla_Baseline_Agent, and Arbiter_Agent run as LLM agent loops hosted inside `capme_verification` (Anthropic SDK), with file tools implemented by the pipeline, instead of as Kiro sub-agents | `generate_locked_harness`, `run_vanilla_baseline`, and `invoke_arbiter` are called from command hooks (Req 24.19, 24.22, 24.27). A command hook runs a shell command and cannot start a Kiro sub-agent. Hosting the loop in the pipeline also lets the pipeline decide exactly which files each agent can read and write. **Flagged for review:** the alternative is an `agent`-type hook that asks the orchestrating Kiro agent to start a sub-agent, which cannot be awaited by the gate. | Req 24.19, 24.20, 24.22, 24.27, 26.1, 26.2 |
| V-2 | Every task is bracketed by two working-tree snapshot commits: `base` at the end of the PreTaskExec_Hook and `head` at the start of the PostTaskExec_Hook | Between those two points only the Builder acts, so the diff `base..head` is exactly the Builder's change, including any write to `tests/properties/`, `verification/`, or `.kiro/`. | Req 24.24, 4.10 |
| V-3 | Mutation runs always happen in a temporary git worktree of `head`, never in the user's working tree | mutmut, Stryker, and PIT modify or rebuild sources; a crash must not leave a mutant in `src/`. | Req 24.5, 26.9 |
| V-4 | Tool-reported mutants are post-filtered to changed lines of `base..head` in one normaliser, whatever range filter the tool itself supports | Gives the same diff scope in all three languages and both arms. | Req 24.5, 24.23, 26.9 |
| V-5 | The PostTaskExec_Hook writes a pessimistic FAILED ("gate in progress") before it starts the gate and overwrites it at the end | If the hook is killed by its timeout, the task stays FAILED and blocks later tasks instead of leaving no status. | Req 24.15, 24.23 |
| V-6 | Gate code is protected: after bootstrap, a Builder diff touching `src/capme_verification/` fails the gate unless the task is tagged `verification-layer` | Without this a Builder could weaken the gate that judges it. This is an additional FAILED condition, which Req 24.23, 24.25, and 24.26 allow ("PASSED only if"). **Flagged for review.** | Req 24.21–24.26 |

### Bootstrap order

The gate cannot verify itself before it exists. The first task group in tasks.md builds `src/capme_verification/` with hooks not yet installed, tagged Tier 1, and runs its own unit tests. The last bootstrap task writes `.kiro/settings/mcp.json`, the two hook files, `verification/pipeline.toml`, and the first Tier_Registry. Those files are outside `src/`, which is allowed only because no hook is active yet. The next task, "self-verification", runs `generate_locked_harness` for the Tier 2 pipeline components (Verification_Log writer, gate status logic, path-scope check, redaction) against the stub commit kept at `refs/capme/stubs/bootstrap`, then the locked harness and Mutation_Gate. No CAPME task runs until self-verification is PASSED. Later changes to hook or MCP configuration are made by the user outside spec tasks, because the PostTaskExec_Hook fails any Builder change to `.kiro/` (Req 24.24).

Python packaging lives in `src/pyproject.toml` (packages `capme` and `capme_verification`, extras `dev`), because the Builder cannot write repository-root files. Bootstrap creates `.venv/` with `python3.12 -m venv .venv && .venv/bin/pip install -e "src[dev]"`.

### Package layout

```
src/capme_verification/
├── __main__.py            # `python -m capme_verification` -> MCP server over stdio
├── server.py              # FastMCP app, tool registration (thin wrappers over core)
├── config.py              # VerificationSettings (env) + PipelineConfig (verification/pipeline.toml)
├── schemas.py             # pydantic I/O models for every MCP_Tool
├── hook.py                # CLI: `python -m capme_verification.hook pre|post|backfill`
├── hook_payload.py        # tolerant parser for Kiro's hook stdin JSON
├── tiers.py               # tasks.md tag parser, Tier_Registry generation and lookup
├── gate_status.py         # Gate_Status_File read/write (flock + atomic replace)
├── snapshots.py           # snapshot commits, refs/capme/*, worktrees, changed-line maps
├── scope.py               # Builder path-scope check
├── stage0/                # extract.py (timing-clause IR), allen_pc.py (path consistency)
├── stubs.py               # red-state check for Python, TypeScript, Kotlin stubs
├── compiler/              # pass1_ir.py, pass2_codegen.py, prompts.py, templates/
├── harness/               # runner.py, hashes.py, telemetry.py
├── mutation/              # python_mutmut.py, ts_stryker.py, kotlin_pit.py, normalize.py
├── agents/                # loop.py (budgeted tool loop), tools.py (allow-listed fs/run tools),
│                          # vanilla.py, arbiter.py
├── vanilla/               # view.py (barrier worktree), runner.py, coverage.py, shadow.py
├── log/                   # schema.py, writer.py (append + lock + id index)
├── langfuse_client.py     # trace submission with redaction and 10 s bound
├── report/                # aggregate.py, render.py (Showcase_Report)
└── jev_eval/              # __main__.py (CLI), metrics.py
```

The pipeline imports `capme.security.redact.redact` (component 20) so that logs, Verification_Log events, and Langfuse payloads share one redaction rule (Req 23.9). It does not import any other `capme` module; the Allen composition table used by Stage 0 is computed independently in `stage0/allen_pc.py` and cross-checked against `capme.epistemic.allen.COMP` by a unit test.

### Configuration

```python
# capme_verification/config.py
class VerificationSettings(BaseSettings):                       # Req 24.31
    model_config = SettingsConfigDict(env_prefix="", extra="ignore")
    LANGFUSE_PUBLIC_KEY: SecretStr | None = None
    LANGFUSE_SECRET_KEY: SecretStr | None = None
    LANGFUSE_HOST: str | None = None                            # Req 23.10; SDK default cloud host if unset
    VERIFICATION_LOG_PATH: Path = Path("verification/log/verification_log.jsonl")
    VERIFICATION_PROJECT_ID: str                                # required, non-empty (Req 24.32)
    ANTHROPIC_API_KEY: SecretStr | None = None                  # agent loops (V-1); extension to Req 24.31

class PipelineConfig(BaseModel):                                # verification/pipeline.toml, no secrets
    builder_model: str                                          # declared model of the Kiro Builder
    agent_model: str                                            # must equal builder_model (Req 26.1)
    token_budget_per_task: int                                  # applied to Builder declaration and vanilla arm
    mutation_threshold: float = 0.85                            # Req 24.23
    hook_timeouts_s: dict[str, int] = {"pre": 900, "post": 1800}
    price_per_mtok_usd: dict[str, tuple[float, float]]          # model -> (input, output), for token_cost_usd
```

Startup checks, in the MCP server and in the hook CLI: if `VERIFICATION_PROJECT_ID` is unset or empty, print `VERIFICATION_PROJECT_ID is not set` to stderr and exit (MCP server exit 1; PreTaskExec_Hook exit 2) (Req 24.32). If `agent_model != builder_model`, refuse to start, because the vanilla comparison would not be like-for-like (Req 26.1). Secret values are never printed (Req 23.7). Every log record goes through the redacting `logging.Filter`; the MCP server logs to stderr only, because stdout carries the stdio protocol.

`ANTHROPIC_API_KEY` is not in the Req 24.31 list but the V-1 agent loops need it. It is read from the environment or the git-ignored secrets file like every other secret (Req 23.6). **Flagged as an extension.**

### MCP server registration (Req 24.1)

`server.py` uses the official MCP Python SDK (`mcp` package, `from mcp.server.fastmcp import FastMCP`). Each tool is a function with pydantic-typed parameters and return value, so the SDK publishes JSON Schemas for them. `__main__.py` calls `FastMCP("capme-verification").run(transport="stdio")`.

`.kiro/settings/mcp.json`:

```json
{
  "mcpServers": {
    "capme-verification": {
      "command": ".venv/bin/python",
      "args": ["-m", "capme_verification"],
      "env": {
        "VERIFICATION_PROJECT_ID": "capme",
        "VERIFICATION_LOG_PATH": "verification/log/verification_log.jsonl"
      },
      "disabled": false,
      "autoApprove": ["log_oracle_event", "run_stage0_consistency", "generate_showcase_report"]
    }
  }
}
```

The file holds no secret. Langfuse and Anthropic keys are inherited from the environment Kiro was started in (Req 23.8). The relative command assumes Kiro starts workspace MCP servers with the workspace root as working directory; if it does not, the user sets an absolute path in a user-level override rather than in the committed file.

### MCP_Tool schemas (Req 24.2–24.10)

All tools return either the success model or `ToolError {code, message}`; `message` is redacted.

```python
# capme_verification/schemas.py
AllenRel = Literal["<", ">", "m", "mi", "o", "oi", "s", "si", "d", "di", "f", "fi", "="]

class ClauseRef(BaseModel):
    requirement_id: str                  # e.g. "13.16"
    text: str                            # the EARS clause text
class Contradiction(BaseModel):          # Req 24.2
    clause_a: ClauseRef; clause_b: ClauseRef
    intervals: tuple[str, str]           # interval names, e.g. ("read_back", "second_yes")
    relation_a: list[AllenRel]           # relation set implied by clause_a
    relation_b: list[AllenRel]           # relation set implied by clause_b (after composition)

class Stage0In(BaseModel):  task_id: str
class Stage0Out(BaseModel): consistent: bool; contradictions: list[Contradiction]; ir_path: str

class HarnessFile(BaseModel): path: str; sha256: str; language: Literal["python", "typescript", "kotlin"]
class GenerateHarnessIn(BaseModel):  task_id: str; requirement_ids: list[str]; stub_paths: list[str]   # Req 24.3
class GenerateHarnessOut(BaseModel): ir_path: str; harness_files: list[HarnessFile]

class OracleResult(BaseModel):
    oracle_name: str                     # "P17.belnap_join_laws"
    property_id: int                     # Correctness Property number
    oracle_type: OracleType; mr_class: MrClass | None; requirement_ids: list[str]
    language: Literal["python", "typescript", "kotlin"]
    outcome: Literal["PASSED", "FAILED", "ERROR"]
    counterexample: str | None           # shrunk, redacted
    hypothesis_examples_tried: int | None; hypothesis_shrink_steps: int | None
    seed: str | None; wall_clock_ms: int
class RunHarnessIn(BaseModel):  task_id: str; commit: str | None = None          # default: current head snapshot
class RunHarnessOut(BaseModel): passed: bool; harness_tampered: bool; oracles: list[OracleResult]   # Req 24.4

class Mutant(BaseModel): file: str; line: int; operator: str; status: Literal["KILLED", "SURVIVED", "TIMEOUT", "NO_COVERAGE", "ERROR"]; patch: str
class MutationIn(BaseModel):  task_id: str; base: str; head: str; suite: Literal["hardened", "vanilla"]   # Req 24.5
class MutationOut(BaseModel): mutation_kill_rate: float | None; mutants_total: int; killed: int
                              surviving_mutants: list[Mutant]; passed: bool

class VanillaIn(BaseModel):  task_id: str; pre_fix_snapshot: str | None                  # Req 24.6
class VanillaOut(VanillaComparison): notes: str | None                                    # Req 26.10 fields

class LogEventIn(BaseModel):  event: dict[str, Any]                                       # Req 24.7
class LogEventOut(BaseModel): event_id: UUID

class LlmCallTrace(BaseModel):                                                            # Req 24.8
    stage: int; agent: Literal["VERIFIER_COMPILER_PASS1", "VERIFIER_COMPILER_PASS2", "BUILDER",
                               "VANILLA_BASELINE", "ARBITER"]
    model: str; input: Any; output: Any
    input_tokens: int | None; output_tokens: int | None; cost_usd: float | None
    started_at: datetime; ended_at: datetime; call_id: str
class TraceIn(BaseModel):  task_id: str; trace: LlmCallTrace
class TraceOut(BaseModel): langfuse_trace_id: str | None

class FailureRecord(BaseModel): attempt: int; ts_utc: datetime; failing_oracles: list[str]; counterexamples: list[str]; mutation_kill_rate: float | None; out_of_scope_files: list[str]
class ArbiterIn(BaseModel):  task_id: str; failure_history: list[FailureRecord]           # Req 24.9
class ArbiterOut(BaseModel): resolution: Literal["SPEC_UPDATED", "TEST_UPDATED", "BOTH", "WONTFIX"]; changed_files: list[str]; rationale: str

class ReportIn(BaseModel):  log_path: str                                                 # Req 24.10
class ReportOut(BaseModel): report_path: str                                              # verification/log/summary_report.md
```

`VanillaComparison` and `VerificationEvent` are defined under "Verification_Log event" below.

### Pipeline files

| File | Owner | Format |
|---|---|---|
| `verification/tier_registry.json` | `tiers.py sync` (generated from tasks.md) | `{version: 1, tasks_md_sha256, tasks: [{task_id, title, tier, tags, requirement_ids, stubs}]}` in tasks.md order |
| `verification/gate_status.json` | hooks | `{version: 1, tasks: {task_id: {status, ts_utc, failing_oracles, consecutive_failures, reason}}}` |
| `verification/harness_hashes.json` | `generate_locked_harness`, Arbiter resolution | `{task_id: [{path, sha256}], "_shared": [{path, sha256}]}` |
| `verification/task_state/<task_id>.json` | hooks | `{base, head, attempt, pre_fix_snapshot, stub_snapshot, seed}` |
| `verification/ir/<task_id>.json` | Verifier_Compiler | property IR (Pass 1), including `timing_clauses` |
| `verification/runs/<task_id>/<attempt>/` | harness and mutation runners | `telemetry.jsonl`, `junit.xml`, tool reports |
| `verification/vanilla/<task_id>/` | Vanilla_Baseline_Agent and runner | `tests/`, `run.json`, `coverage.json`, `mutation.json`, `transcript.jsonl` |
| `verification/arbiter/<task_id>/` | Arbiter_Agent | `changes.patch`, `resolution.json` |
| `verification/jev_eval/<question>.jsonl`, `verification/jev_degraded.json` | eval runner | see "Jev evaluation runner" |
| `verification/log/langfuse_costs.json` | `report` cost fetch step | `{trace_id: cost_usd}` snapshot |

All JSON state files are written by `write_json_atomic(path, obj)`: take `fcntl.flock(LOCK_EX)` on `<path>.lock`, write `<path>.tmp`, `fsync`, `os.replace`. Readers take `LOCK_SH`.

**Tier_Registry generation.** tasks.md is the source of truth. Each task carries metadata lines in the standard underscore style:

```
- [ ] 7.3 Implement Graph_Pruner bridge search (TypeScript)
  - _Tier: 2_
  - _Tags: ui-layout_
  - _Stubs: src/desktop/src/pruner/prune.ts::prune, src/desktop/src/pruner/prune.ts::bestBridgePath_
  - _Requirements: 7.6, 7.7, 7.9_
```

`python -m capme_verification.tiers sync <tasks.md>` parses these lines and rewrites the registry. A task with no `_Tier:_` line is omitted from the registry, so the PreTaskExec_Hook treats it as Tier 2 with a warning (Req 24.13). The registry stores `tasks_md_sha256`; when it differs from the current tasks.md, the PreTaskExec_Hook prints a warning to run `sync` but still uses the registry, because Req 24.14 reserves blocking for a missing or unparsable file.

### Hook files (Req 24.11, 24.21)

Both files are created with Kiro's hook tooling in the v2 JSON format.

`.kiro/hooks/verification-pretask.json`:

```json
{
  "version": "v1",
  "hooks": [
    {
      "name": "CAPME verification pre-task gate",
      "trigger": "PreTaskExec",
      "action": {
        "type": "command",
        "command": ".venv/bin/python -m capme_verification.hook pre",
        "timeout": 900
      }
    }
  ]
}
```

`.kiro/hooks/verification-posttask.json`:

```json
{
  "version": "v1",
  "hooks": [
    {
      "name": "CAPME verification post-task gate",
      "trigger": "PostTaskExec",
      "action": {
        "type": "command",
        "command": ".venv/bin/python -m capme_verification.hook post",
        "timeout": 1800
      }
    }
  ]
}
```

If Kiro's hook schema names the timeout field differently, the file produced by the hook tooling is authoritative. Neither file references a secret value (Req 23.8).

**CLI contract.** `hook.py` reads Kiro's JSON payload from stdin. `hook_payload.parse` accepts the task identifier under `task_id`, `taskId`, or `task.id`, and the tasks file under `tasks_file`, `tasksFilePath`, or `spec_path`; the exact field names are confirmed in the bootstrap task against a captured payload. Exit codes:

| Mode | Exit 0 | Exit 2 | Other |
|---|---|---|---|
| `pre` | allow the task; warnings on stdout | block; reason on stderr (Req 24.14–24.19) | never: any unexpected exception is caught and turned into exit 2 (fail closed) |
| `post` | always; results on stdout, status in the Gate_Status_File | not used: PostTaskExec cannot block (Req 24.21) | never: an unexpected exception writes FAILED with the exception class as reason |

If the payload carries no task identifier, `pre` exits 2 ("cannot identify task") and `post` writes nothing and prints the error, because a Gate_Status_File entry needs a task ID.


### Snapshots and refs (V-2)

`snapshots.take(label) -> str` records the whole working tree as a commit without touching the user's index, branch, or files:

```
GIT_INDEX_FILE=$(mktemp) git read-tree HEAD
GIT_INDEX_FILE=… git add -A                                   # tracked + untracked, honouring .gitignore
GIT_INDEX_FILE=… git add -f -- verification/ tests/properties/ .kiro/   # pipeline-owned paths even if ignored
tree=$(GIT_INDEX_FILE=… git write-tree)
commit=$(git commit-tree "$tree" -p HEAD -m "capme snapshot <label>")
git update-ref refs/capme/snap/<task_id>/<attempt>/<label> "$commit"
```

| Ref | Set when | Used by |
|---|---|---|
| `refs/capme/stubs/<task_id>` | first PreTaskExec run of a Tier 2 task, before harness generation | red-state check on reruns, harness regeneration after SPEC_UPDATED |
| `refs/capme/snap/<task_id>/<n>/base` | end of PreTaskExec run n | scope check, mutation diff base |
| `refs/capme/snap/<task_id>/<n>/head` | start of PostTaskExec run n | scope check, harness run, mutation diff head |
| `refs/capme/prefix/<task_id>` | first PostTaskExec run whose `head` type-checks; never moved afterwards | Pre_Fix_Snapshot (Req 26.3) |

**Changed lines.** `snapshots.changed_lines(base, head) -> dict[path, set[int]]` parses `git diff -U0 --no-renames base head` hunk headers (`@@ -a,b +c,d @@`) and returns the added or modified line numbers in `head`. `changed_paths(base, head)` uses `git diff --name-status -M` and returns both the old and new path for renames, plus deleted paths.

**Pre_Fix_Snapshot detection (Req 26.3).** In each PostTaskExec run of a Tier 2 task with no `prefix` ref yet, the hook type-checks `head` in a temporary worktree for each language the diff touches: `mypy --strict src/capme src/capme_verification` (Python), `tsc --noEmit -p src/desktop` (TypeScript), `./gradlew :app:compileDebugKotlin` (Kotlin). The first run where all of them pass sets `refs/capme/prefix/<task_id>` to that `head`. Earlier non-compiling attempts do not set it; later attempts never move it.

### Stage numbering

The `stage` field of every Verification_Log event uses this numbering:

| Stage | Name | Emitted by |
|---|---|---|
| 0 | Stage 0 Allen consistency of EARS timing clauses | PreTaskExec |
| 1 | Verifier_Compiler (property IR and harness generation) | PreTaskExec |
| 2 | Red-state stub check and type-check / Pre_Fix_Snapshot | PreTaskExec, PostTaskExec |
| 3 | Locked harness run (property oracles) | PostTaskExec |
| 4 | Mutation_Gate (hardened) | PostTaskExec |
| 5 | Vanilla baseline (suite, run, coverage, vanilla mutation) | PostTaskExec |
| 6 | Arbiter, Jev evaluation, report | PostTaskExec, eval runner |

### PreTaskExec flow (Req 24.12–24.20)

```
pre(payload):
  settings = load_settings()                                  # exit 2 if VERIFICATION_PROJECT_ID missing (24.32)
  task_id = payload.task_id                                   # exit 2 if absent
  reg = read_json("verification/tier_registry.json")          # missing or unparsable -> exit 2 naming the file (24.14)
  gs  = read_json_or_empty("verification/gate_status.json")   # absent -> {} ; unparsable -> exit 2 naming the file (24.14)
  entry = reg.lookup(task_id)
  tier = entry.tier if entry else 2
  if not entry: warn(f"task {task_id} not in Tier_Registry; treating as Tier 2")           # 24.13
  if reg.tasks_md_sha256 != sha256(tasks.md): warn("Tier_Registry is stale; run tiers sync")
  blockers = [t for t in reg.tasks_before(task_id)                                        # tasks.md order
              if t.tier == 2 and gs.status(t.task_id) in {FAILED, ARBITRATING, RERUN}]
  if blockers: exit 2 listing each blocker and its status                                  # 24.15
  attempt = state(task_id).attempt + 1
  if tier == 2:
      if not ref_exists(f"refs/capme/stubs/{task_id}"):
          update_ref(f"refs/capme/stubs/{task_id}", take("stubs"))                        # first run only
      ir = stage0_extract(task_id, entry.requirement_ids)     # Verifier_Compiler Pass 1, timing part (see Stage 0)
      r0 = run_stage0_consistency(task_id)
      log stage 0 event (STAGE0_CONTRADICTION; outcome CAUGHT_BUG if contradiction else PASSED)
      if r0 is ToolError: exit 2 with the tool error                                       # 24.17
      if not r0.consistent: exit 2 printing each clause pair and Allen relation as a spec error   # 24.17
      bad = red_state_check(entry.stubs, at=f"refs/capme/stubs/{task_id}")                 # 24.18
      if bad: exit 2 naming each stub that does not raise NotImplementedError
      if harness_needed(task_id):                             # no stored hashes, or SPEC_UPDATED since last generation
          g = generate_locked_harness(task_id, entry.requirement_ids, entry.stub_paths)     # 24.19, 24.20
          if g is ToolError or not g.harness_files: exit 2
          store hashes in verification/harness_hashes.json
  state(task_id).update(attempt=attempt, base=take("base"), seed=seed_for(task_id, attempt))   # V-2: last step
  exit 0
```

`seed_for(task_id, attempt) = int.from_bytes(sha256(f"{project_id}:{task_id}:{attempt}").digest()[:8], "big")`. The seed is passed to all three property-testing libraries in the PostTaskExec run and recorded in each event's `notes`, so any gate run can be replayed.

### Stage 0: Allen path-consistency of EARS timing clauses (Req 24.2, 24.16, 24.17)

**Extraction.** `stage0/extract.py` asks the Verifier_Compiler Pass 1 for the timing part of the property IR of the task's requirement IDs (it reads requirements.md only for this step). The output is a list of timing clauses:

```json
{"clause_id": "13.16#1", "requirement_id": "13.16", "text": "IF no hitl.answer arrives within 60 s of the hitl.request ...",
 "constraints": [{"a": "hitl_request", "b": "approval_window", "relations": ["m", "s"]},
                 {"a": "approval_window", "b": "timeout_defer", "relations": ["m"]}]}
```

Interval names come from a fixed vocabulary in `compiler/templates/timing_vocabulary.json` (for example `first_token`, `draft_earcon`, `csp_ready`, `say_headline`, `bot_speaking`, `read_back`, `second_yes`, `approval_window`), so the same event in two clauses gets the same name. Unknown names are rejected by schema validation and reported as a tool error. The IR timing part is written to `verification/ir/<task_id>.json`; Pass 2 later reuses it unchanged, and `generate_locked_harness` fails if its own IR's timing part hashes differently.

**Deterministic check.** `stage0/allen_pc.py` builds a qualitative constraint network: one variable per interval name, and for each ordered pair a relation set, initially all 13 relations. Each clause constraint intersects the pair's set (and the converse set on the reverse pair), recording the clause ID that last narrowed it. Path consistency then runs Allen's algorithm with a queue of pairs: for every triple (i, k, j), `R(i,j) := R(i,j) ∩ (R(i,k) ∘ R(k,j))`, where `∘` uses an independently brute-forced composition table (same method as component 11). When a set becomes empty, the tool reports a `Contradiction` whose `clause_a` is the clause that last narrowed `R(i,j)` and whose `clause_b` is the clause that last narrowed `R(i,k)` or `R(k,j)` (whichever was narrowed later), with both relation sets. Path consistency is complete for the pointisable subclass and sound in general; a network that passes is reported consistent, which can miss rare contradictions outside that subclass. This limitation is stated in the Showcase_Report.

### Red-state stub check (Req 24.18)

Each Tier 2 task lists its stubs as `path::symbol`. The check runs against `refs/capme/stubs/<task_id>` in a temporary worktree, so reruns check the original stubs and not the Builder's implementation.

| Language | Stub convention | How the check calls it |
|---|---|---|
| Python | body is `raise NotImplementedError` | import the module; for functions, build arguments with `hypothesis.strategies.from_type` on each annotated parameter (falling back to `None`), call, and `await` if a coroutine; for classes, call each public method on `object.__new__(cls)`. Pass iff `NotImplementedError` is raised. |
| TypeScript | `throw new NotImplementedError()` from `src/desktop/src/stub.ts` | `npx tsx stubs_check.ts <module> <symbol>`: import, call with `undefined` arguments, pass iff the thrown error is `instanceof NotImplementedError` |
| Kotlin | `TODO()` (throws `kotlin.NotImplementedError`) | Gradle task `:app:stubCheck -Pstubs=<fqcn#method,…>`: reflection call with default-valued arguments on the JVM; pass iff `NotImplementedError` |

A stub whose call raises anything else, returns normally, or cannot be imported is reported by name.

### Verifier_Compiler and the Information_Barrier (Req 24.19, 24.20, 24.29, 24.34, 24.35)

`generate_locked_harness` runs the Verifier_Compiler as an MCP-hosted agent loop (V-1) in two passes:

1. **Pass 1 (EARS → property IR).** Input: the task's requirement texts from requirements.md, the Correctness Properties from design.md that list those requirement IDs, and the stub files from `refs/capme/stubs/<task_id>`. Output: `verification/ir/<task_id>.json` with one entry per property: `{property_id, oracle_type, mr_class, requirement_ids, language, subject (stub symbol), quantifier (generator sketch), assertion, classifier_mode ∈ {REAL_TEV1, INJECTED}}`.
2. **Pass 2 (IR → executable tests).** Input: the IR, the stub files, and the language templates in `compiler/templates/`. Output: harness files under `tests/properties/{python,desktop,android}/<task_id>/`, written by the pipeline (not by the agent's own file access), plus the shared helpers if absent (`tests/properties/python/conftest.py`, `tests/properties/desktop/_telemetry.ts`, `tests/properties/android/CapmeProp.kt`). Each test carries the tag comment `# Feature: capme-engine, Property <n>: <title>`.

The agent loop has exactly three tools: `read_input(name)` over an allow-list holding requirements.md, design.md, and the stub files read from the stub ref; `emit_ir(json)`; and `emit_file(relative_path, content)` restricted to the task's harness directory. It has no general file read, no shell, and no access to `src/` at the working tree. Pass 2 then runs the generated tests once against the stubs and expects every oracle to fail with `NotImplementedError` (harness red state); a test that passes against a stub is reported to the agent as vacuous, with up to 2 regeneration turns.

Classifier rules (Req 24.34, 24.35): IR entries with `classifier_mode = REAL_TEV1` are generated to call `OllamaJevClient` against local `tev1`, with a session-scoped warm-up fixture called once before the first such test so cold-load time is excluded; IR entries with `INJECTED` supply generated answers through a `JevClient` test double built from the interface. The Correctness Properties below state which mode each property uses.

**Barrier enforcement and its limits.** Kiro agents, including the Builder, run with the user's filesystem permissions and cannot be sandboxed at the filesystem level. The barrier therefore rests on four mechanisms:

| Mechanism | What it stops | What it does not stop |
|---|---|---|
| (a) Restricted inputs: the Verifier_Compiler's context contains only the allow-listed files, and its only file tool reads from that list | the compiler seeing `src/` implementations | nothing for the Builder, which is a normal Kiro agent |
| (b) Hash lock: SHA-256 of every harness file and shared helper in `verification/harness_hashes.json`, re-checked by `run_locked_harness` | any edit, deletion, or addition under the task's harness directory going unnoticed | the Builder reading the harness, which is allowed after locking |
| (c) Diff path check: `base..head` scope check in the PostTaskExec_Hook | Builder writes to `tests/properties/`, `verification/`, `.kiro/`, or anywhere outside `src/` and `tests/unit/` (plus `transport/` for `transport-layer`) | changes made outside the `base..head` window, for example by the user between tasks |
| (d) Recording: every violation makes the gate FAILED, lists the offending paths in the hook output and the Gate_Status_File `reason`, and is noted (`harness_tampered` or `out_of_scope: <paths>`) in the `notes` of that run's stage 3 and 4 events | silent violations | prevention; the pipeline detects violations after the fact, it does not prevent them |

### PostTaskExec flow (Req 24.21–24.28, 26.7)

```
post(payload):
  task_id = payload.task_id; entry = reg.lookup(task_id); tier = entry.tier if entry else 2
  st = state(task_id); head = take("head"); st.head = head
  gate_status.write(task_id, FAILED, reason="gate in progress")              # V-5
  paths = changed_paths(st.base, head)
  oos = scope.out_of_scope(paths, tags=entry.tags)                          # 24.24, 4.10, V-6
  results = {}
  if tier == 0:                                                              # 24.25
      ok = typecheck(head) and lint(head) and (("ui-layout" not in entry.tags) or run_viewport_properties(head))
  elif tier == 1:                                                            # 24.26
      ok = schema_validation(head) and run_unit_tests(head, "tests/unit/")
  else:                                                                      # 24.22, 24.23
      if not ref_exists(prefix(task_id)) and typecheck(head): set_prefix(task_id, head)   # 26.3
      h = safe(run_locked_harness, task_id, head)                           # each call runs regardless of earlier results
      m = safe(run_mutation_gate, task_id, st.base, head, "hardened")
      v = safe(run_vanilla_baseline, task_id, prefix_or_none(task_id))
      for o in oracles_of(h): log_oracle_event(event_from(o, stage=3))
      log_oracle_event(event_from(m, stage=4)); log_oracle_event(summary_event(v, h, m, stage=5))   # 25.10
      for call in llm_calls_of(task_id, attempt): submit_langfuse_trace(task_id, call)
      ok = (h is not ToolError and h.passed and not h.harness_tampered
            and m is not ToolError and m.mutants_total > 0 and m.mutation_kill_rate >= threshold)
      # v is never read here (26.7)
  status = PASSED if ok and not oos else FAILED
  gate_status.write(task_id, status, failing_oracles=…, reason=oos or failure summary)
  if tier == 2: arbitration_step(task_id, status)
  print summary (out-of-scope files listed first)                           # 24.24
  exit 0
```

`safe(f, …)` returns `ToolError` instead of raising, so a crash in one call never skips the next (Req 24.22). The final status is computed only from `oos`, `h`, and `m` for Tier 2, so vanilla results cannot change it (Req 26.7).

**Path-scope check.** `out_of_scope(paths, tags)` returns every path `p` (old and new paths of renames, and deletions) for which any of these holds:

- `p` is under `tests/properties/` (always forbidden for the Builder);
- `p` is not under `src/` or `tests/unit/`, and not (`p` under `transport/` and `transport-layer` ∈ tags);
- `p` is under `src/capme_verification/` and `verification-layer` ∉ tags (V-6).

Req 4.10 is the `transport/` case of this rule: an untagged task that adds, modifies, deletes, or renames a file under `transport/` has that path in `oos`, so the gate is FAILED.

**Arbitration (Req 24.27, 24.28).**

```
arbitration_step(task_id, status):
  rec = gate_status.get(task_id)
  if status == PASSED: rec.consecutive_failures = 0; return
  rec.consecutive_failures += 1
  if rec.consecutive_failures == 3:
      gate_status.write(task_id, ARBITRATING)
      r = invoke_arbiter(task_id, failure_history(task_id))
      log_oracle_event(type=ARBITER_DISPUTE, outcome=ARBITER_INVOKED, arbiter_resolution=r.resolution, stage=6)
      if r.resolution in {TEST_UPDATED, BOTH}: replace stored hashes with hashes of r.changed_files under tests/properties/
      if r.resolution == WONTFIX: gate_status.write(task_id, WAIVED)
      else: gate_status.write(task_id, RERUN, consecutive_failures=0)
      if r.resolution in {SPEC_UPDATED, BOTH}: mark harness_needed(task_id)   # regenerated from the stub ref on the rerun
```

If `invoke_arbiter` returns an error, the status stays ARBITRATING (blocking later tasks) and the hook output asks the user to re-run `python -m capme_verification.hook arbitrate <task_id>`. The status leaves ARBITRATING only after the resolution event is in the Verification_Log (Req 24.27).

The Arbiter_Agent is an MCP-hosted loop (V-1) that may read everything in the repository and may write only under `tests/`, `.kiro/specs/capme-engine/design.md`, and `.kiro/specs/capme-engine/DISPUTE_RESOLUTION.md`. Its `write_file` tool rejects any other path, and `src/` is never writable. Every change it makes is also stored as `verification/arbiter/<task_id>/changes.patch`.

### Locked harness run and Hypothesis_Telemetry (Req 24.4, 25.9)

`run_locked_harness(task_id, commit)`:

1. Check out `commit` in a temporary worktree.
2. Recompute SHA-256 for every file in `harness_hashes.json[task_id]` and `["_shared"]`. Any mismatch, missing file, or extra file in the task's harness directory sets `harness_tampered = true`; the harness still runs so the log shows results, but `passed = false`.
3. Run each language's harness with the recorded seed:
   - Python: `pytest tests/properties/python/<task_id> -p capme_telemetry --hypothesis-seed=<seed> --hypothesis-profile=capme-gate --junitxml=…`
   - TypeScript: `vitest run --dir tests/properties/desktop/<task_id>` with `CAPME_SEED=<seed>`
   - Kotlin: `./gradlew :app:testDebugUnitTest --tests 'capme.properties.<task_pkg>.*' -Pcapme.seed=<seed>`, where `<task_pkg>` is the task id with every `.` replaced by `_` (task 24.4 gives `24_4`). Gradle fails the run when the filter matches no test class, so every Kotlin harness file under `tests/properties/android/<task_id>/` SHALL declare exactly `` package capme.properties.`<task_pkg>` `` (backticks are needed because the segment starts with a digit; for 24.4: `` package capme.properties.`24_4` ``). It SHALL NOT use the package of the code under test (for example `com.example.capme.mode`). It reaches that code with `import` statements, so it can test only public declarations. (Clarified by the Arbiter for task 24.4, see DISPUTE_RESOLUTION.md.)
4. Read `verification/runs/<task_id>/<attempt>/telemetry.jsonl` and the JUnit reports into `OracleResult`s. `passed` is true iff every oracle is PASSED and `harness_tampered` is false.

**Python telemetry plugin (locked, `tests/properties/python/conftest.py`).** It registers the Hypothesis profiles `capme` (`max_examples=200`, `deadline=None`, `print_blob=True`) and `capme-gate` (the same plus `database=None` so stored examples from Builder runs cannot change gate results), and appends a callback to Hypothesis's observability hook (`hypothesis.internal.observability.TESTCASE_CALLBACKS`, an experimental API, so the Hypothesis version is pinned in `src/pyproject.toml`). For each test-case observation it counts, per test node ID, `examples_tried` (observations with status `passed` or `failed`) and `shrink_steps` (observations generated during the shrink phase, identified by their `how_generated` field). At `pytest_runtest_makereport` it captures the shrunk falsifying example from Hypothesis's report text. If the observability hook is unavailable in the pinned version, the plugin falls back to parsing the `--hypothesis-show-statistics` output for the same two counts. Each test writes one line `{oracle_name, property_id, examples_tried, shrink_steps, counterexample, seed, wall_clock_ms, outcome}` to `telemetry.jsonl`.

**TypeScript helper (locked, `tests/properties/desktop/_telemetry.ts`).** `checkProperty(id, prop, params)` calls `fc.check(prop, {numRuns: 200, seed, ...params})` (not `fc.assert`), records `numRuns`, `numShrinks`, `counterexample`, and `seed` from the returned run details, and throws `fc.defaultReportMessage(details)` when `failed` is true.

**Kotlin helper (locked, `tests/properties/android/CapmeProp.kt`).** `capmeCheck(id) { … }` wraps Kotest `checkAll(PropTestConfig(iterations = 200, seed = seed), …)`, records `PropertyContext.attempts()`, and on failure parses the shrink count and shrunk value from Kotest's failure message ("Shrink result (after N shrinks)"), with the Kotest version pinned.

All three helpers redact counterexamples through the same marker rules before writing (Req 23.8); the Kotlin and TypeScript helpers receive the configured secret patterns in `verification/runs/<task_id>/<attempt>/redact.json`, which the runner writes and deletes after the run.

### Mutation_Gate (Req 24.5, 24.23, 26.9)

```
run_mutation_gate(task_id, base, head, suite):
  lines = changed_lines(base, head) restricted to src/ (excluding generated files and stubs.ts)
  if not lines: return MutationOut(mutation_kill_rate=None, mutants_total=0, killed=0, surviving_mutants=[], passed=False)
  wt = worktree(head)                                                        # V-3
  tests = harness files of task_id (hardened) | verification/vanilla/<task_id>/tests (vanilla)
  raw = []
  if python files in lines:     raw += mutmut(wt, lines, tests)
  if typescript files in lines: raw += stryker(wt, lines, tests)
  if kotlin files in lines:     raw += pit(wt, lines, tests)
  ms = [m for m in normalize(raw) if m.line in lines[m.file]]                # V-4
  killed = count(m.status in {KILLED, TIMEOUT}); total = count(m.status in {KILLED, TIMEOUT, SURVIVED, NO_COVERAGE})
  rate = killed / total if total else None
  return MutationOut(rate, total, killed, [m for m in ms if m.status in {SURVIVED, NO_COVERAGE}],
                     passed = total > 0 and rate >= threshold)
```

| Language | Tool | Diff restriction | Report parsed |
|---|---|---|---|
| Python | mutmut 2.5.x (pinned, because 3.x removed patch-file scoping) | `mutmut run --use-patch-file <base..head.patch> --paths-to-mutate <changed files> --runner "pytest -x -q <tests>"` | `mutmut junitxml` |
| TypeScript | StrykerJS with the vitest runner and the TypeScript checker | `--mutate "<file>:<start>-<end>"` per changed hunk | `reports/mutation/mutation.json` (mutation-testing-report-schema) |
| Kotlin | PIT through the Android Gradle plugin `pl.droidsonroids.pitest` | `targetClasses` = classes of changed files; `targetTests` = the suite | `mutations.xml` (`lineNumber`, `status`) |

Status mapping: mutmut `killed` → KILLED, `timeout` → TIMEOUT, `survived` and `suspicious` → SURVIVED, `skipped` excluded; Stryker `Killed`/`Timeout`/`Survived`/`NoCoverage` map directly, `CompileError` and `RuntimeError` are excluded (invalid mutants); PIT `KILLED`, `TIMED_OUT` → TIMEOUT, `SURVIVED`, `NO_COVERAGE`, `MEMORY_ERROR` → KILLED, `RUN_ERROR` excluded. Zero counted mutants gives `passed = false`, and the hook writes FAILED (Req 24.23). If a tool crashes, `run_mutation_gate` returns `ToolError` and the gate is FAILED.

The vanilla arm runs the same function with `suite = "vanilla"` on the same `base` and `head` as the hardened run, and its kill rate is stored as `vanilla_mutation_kill_rate` (Req 26.9). The hardened suite never includes `verification/vanilla/` (Req 26.6).

### Vanilla_Baseline_Agent run (Req 26.1–26.8, 26.19)

The Vanilla_Baseline_Agent is a separate agent invocation with its own context; it never shares the Builder's session or transcript. Following V-1 it is hosted by the pipeline (`agents/vanilla.py`), because `run_vanilla_baseline` is called from the PostTaskExec command hook, which cannot start or await a Kiro sub-agent.

```python
# capme_verification/vanilla/runner.py
class TestTypeBreakdown(BaseModel): unit: int; integration: int; example_based: int
class VanillaRun(BaseModel):
    completed: bool                      # suite collected >= 1 test and the run finished
    test_count: int; passed: int; failed: int; errors: int
    line_coverage_pct: float | None; branch_coverage_pct: float | None
    execution_time_ms: int; breakdown: TestTypeBreakdown

def run_vanilla_baseline(task_id: str, pre_fix_snapshot: str | None) -> VanillaOut | ToolError: ...
```

**Barrier view (Req 26.1, 26.2).** `vanilla/view.py` builds the agent's only readable tree:

```
git worktree add --detach /tmp/capme-vanilla-<task_id> <pre_fix_snapshot>
remove from the worktree: tests/, verification/, .kiro/ (everything except the two files below)
restore .kiro/specs/capme-engine/{requirements.md,design.md} from <pre_fix_snapshot>
for each verification/arbiter/*/changes.patch, newest first: git apply -R --include=.kiro/specs/capme-engine/design.md
```

The view therefore holds `src/` (the implementation at the Pre_Fix_Snapshot), requirements.md, and design.md with every Arbiter_Agent edit reverted. If a reverse patch does not apply, the run stops with reason `arbiter edit not revertible` (null-fields event below). Excluded by construction: the locked harness and shared helpers (`tests/properties/`), the property IR (`verification/ir/`), hardened counterexamples and Hypothesis_Telemetry (`verification/runs/`), the Verification_Log, the Gate_Status_File, `DISPUTE_RESOLUTION.md`, and Arbiter changes to `tests/` (all of `tests/` is removed). The agent process and its test subprocesses run with `LANGFUSE_*`, `VERIFICATION_*`, and `ANTHROPIC_API_KEY` removed from their environment, so they cannot read hardened Langfuse traces.

**Agent tools.** `read_file(path)` and `list_dir(path)` confined to the view root (paths are resolved and rejected if they leave it, including via symlinks); `write_test(path, content)` confined to `verification/vanilla/<task_id>/tests/`; `run_tests()`, which copies that directory into the view and runs the language command below, returning the runner output. There is no other shell or file access.

**Model and budget (Req 26.1).** The loop uses `PipelineConfig.agent_model` (equal to `builder_model`, checked at startup) and stops when input plus output tokens reach `token_budget_per_task`. Model, budget, and tokens used are written to `verification/vanilla/<task_id>/run.json` and the summary event's `notes`.

**Classifier rules (Req 26.19).** The agent prompt carries the same rules as Req 24.34 and 24.35: tests of Jev_Classifier behaviour call `tev1` through local Ollama, and tests of deterministic consumers may inject classifier results through the `JevClient` interface. The runner writes its own `verification/vanilla/<task_id>/tests/conftest.py` with only the session-scoped `tev1` warm-up fixture, so the vanilla arm never sees the locked hardened helpers.

**Run, coverage, and outputs (Req 26.5, 26.6).** The suite is written once per task, the first time a Pre_Fix_Snapshot exists, and runs against that snapshot in the view. Coverage is measured on the source files the task changed between `refs/capme/snap/<task_id>/1/base` and the Pre_Fix_Snapshot; for more than one language, covered and total counts are summed before computing percentages.

| Language | Runner | Coverage | Read from |
|---|---|---|---|
| Python | `pytest <vanilla tests> --junitxml=… --cov=<changed files> --cov-branch --cov-report=json` (pytest-cov) | line and branch | `coverage.json` `totals.covered_lines/num_statements`, `covered_branches/num_branches` |
| TypeScript | `vitest run --dir <vanilla tests> --coverage.provider=v8 --coverage.reporter=json-summary` (@vitest/coverage-v8) | line and branch | `coverage-summary.json` `lines`, `branches` per changed file |
| Kotlin | `./gradlew :app:testDebugUnitTest --tests 'capme.vanilla.<task_id>.*' :app:koverXmlReportDebug` (Kover) | line and branch | Kover XML `LINE` and `BRANCH` counters of changed classes |

Everything goes under `verification/vanilla/<task_id>/`: `tests/`, `run.json`, `coverage.json`, `mutation.json`, `transcript.jsonl` (redacted). The vanilla Mutation_Gate run reruns on every attempt with that attempt's `base..head` (see Mutation_Gate). The hardened harness and hardened Mutation_Gate never read this directory.

**Test-type breakdown.** Each collected test is classified once by a static scan of its source, first match wins:

| Type | Rule |
|---|---|
| `integration` | marked `integration` (`@pytest.mark.integration`, a `describe`/class name containing "integration"), or uses an I/O boundary: HTTP or WebSocket client, `TestClient`, SQLite connection, `OllamaJevClient`, subprocess, or a real filesystem path outside `tmp_path` |
| `example_based` | table-driven: `pytest.mark.parametrize`, `it.each`/`test.each`, Kotest `withData` or `forAll(row(…))` |
| `unit` | every other test, including any property-based test the agent writes (their count is added to `notes`) |

This is a heuristic and is stated as such in the Showcase_Report.

**`vanilla_shadow_missed` (Req 26.8).** For each hardened CAUGHT_BUG event, the hook needs the oracle's outcome on the Pre_Fix_Snapshot. `vanilla/shadow.py` runs the current locked harness (files and hashes from `harness_hashes.json`) overlaid on a worktree of the Pre_Fix_Snapshot, once per task and harness hash set, and caches the per-oracle outcomes in `verification/runs/<task_id>/hardened_on_prefix/<hash>.json`. When the attempt's `head` equals the Pre_Fix_Snapshot, the attempt's own harness results are reused.

```python
def shadow_missed(prefix: str | None, vanilla: VanillaRun | None,
                  hardened_on_prefix: Literal["PASSED", "FAILED", "ERROR"] | None) -> tuple[bool | None, str | None]:
    if prefix is None:                              return None, "no Pre_Fix_Snapshot"
    if vanilla is None or not vanilla.completed:    return None, "vanilla suite not run or not completed"
    if hardened_on_prefix != "FAILED":              return None, f"hardened oracle {hardened_on_prefix or 'not run'} on Pre_Fix_Snapshot"
    if vanilla.failed + vanilla.errors == 0:        return True, None    # every vanilla test passes
    return False, None                                                   # at least one vanilla test fails
```

The second value goes into the event's `notes`.

**Null-fields event (Req 26.4).** If there is no Pre_Fix_Snapshot, the barrier view cannot be built, or the agent ends its budget with no runnable suite (zero collected tests, or a collection error), the hook still appends the VANILLA_BASELINE summary event with every Req 26.10 comparison field null except `hardened_*` and `pre_fix_snapshot` where known, and the reason in `notes`.

**Gate independence (Req 26.7).** The PostTaskExec flow computes the status from `oos`, `h`, and `m` only; `v` is used solely to build log events. A unit test runs `post` with the vanilla call patched to pass, fail, raise, and time out, and asserts the same Gate_Status_File content in all four cases.

### Langfuse tracing (Req 24.8, 24.30, 23.8, 23.9)

`langfuse_client.py` uses the official Langfuse Python SDK (OpenTelemetry-based, major version pinned in `src/pyproject.toml`; method names below are checked against the pinned version in the bootstrap task).

```python
def submit(settings: VerificationSettings, task_id: str, call: LlmCallTrace) -> str | None:
    if not (settings.LANGFUSE_PUBLIC_KEY and settings.LANGFUSE_SECRET_KEY): return None    # 24.30
    payload = redact_tree(call)                         # capme.security.redact.redact on every string (23.9)
    trace_id = Langfuse.create_trace_id(seed=f"{settings.VERIFICATION_PROJECT_ID}:{task_id}:{call.call_id}")
    def send():
        with propagate_attributes(
                tags=[f"stage:{call.stage}", f"task_id:{task_id}",
                      f"project_id:{settings.VERIFICATION_PROJECT_ID}", f"agent:{call.agent}"],
                session_id=f"{settings.VERIFICATION_PROJECT_ID}:{task_id}"):              # 24.33
            with client.start_as_current_observation(as_type="generation", name=call.agent.lower(),
                    trace_context={"trace_id": trace_id}, model=call.model,
                    input=payload.input, output=payload.output,
                    usage_details={"input": call.input_tokens, "output": call.output_tokens},
                    cost_details={"total": call.cost_usd} if call.cost_usd is not None else None,
                    metadata={"started_at": …, "ended_at": …, "call_id": call.call_id}): pass
        client.flush()
    ok = run_in_thread(send, timeout_s=10)              # False on timeout or any exception
    return trace_id if ok and not exporter_errors() else None
```

- One trace per LLM call. The trace ID is derived from project, task, and call ID, so a resubmission updates the same trace instead of creating a duplicate.
- The client is built with `host=LANGFUSE_HOST` when set (Req 23.10), and with `mask=redact_tree` as a second redaction layer inside the SDK.
- `exporter_errors()` reads errors captured from the SDK's logger during the flush. A null return is recorded as `langfuse_trace_id: null` on the related event and the hook continues (Req 24.30). The reason (redacted) goes to stderr.
- Builder LLM calls are made by Kiro and are not visible to the pipeline; traces cover the Verifier_Compiler, Vanilla_Baseline_Agent, and Arbiter_Agent calls.
- `cost_usd` is computed from `price_per_mtok_usd` and recorded as the call's `token_cost_usd`, the fallback used by the Showcase_Report.

### Verification_Log writer (Req 25)

**Verification_Log event.** The schema is a pair of pydantic models. No field has a default, so a missing key fails validation, and nullable fields must be present with an explicit `null` (Req 25.8).

```python
# capme_verification/log/schema.py
OracleType = Literal["PBT_INVARIANT", "METAMORPHIC", "ALLEN_TEMPORAL", "RECTANGLE_ALGEBRA", "SET_CONTAINMENT",
                     "BELNAP_BILATTICE", "BOTTLENECK_SEMIRING", "MUTATION_GATE", "STAGE0_CONTRADICTION",
                     "ARBITER_DISPUTE", "VANILLA_BASELINE", "JEV_EVAL"]
MrClass   = Literal["INVERTIVE", "IDEMPOTENT", "PERMUTATIVE", "ADDITIVE", "INCLUSIVE", "DIFFERENTIAL"]
Outcome   = Literal["CAUGHT_BUG", "PASSED", "FALSE_POSITIVE", "ARBITER_INVOKED", "SPEC_DISPUTE"]
COUNTEREXAMPLE_TYPES = {"PBT_INVARIANT", "METAMORPHIC", "ALLEN_TEMPORAL", "RECTANGLE_ALGEBRA",
                        "SET_CONTAINMENT", "BELNAP_BILATTICE", "BOTTLENECK_SEMIRING"}

class VerificationEvent(BaseModel):                       # Req 25.6–25.8
    model_config = ConfigDict(extra="forbid")
    event_id: UUID4
    ts_utc: AwareDatetime                                 # validator: UTC offset must be zero
    project_id: Annotated[str, Field(min_length=1)]
    task_id: str; task_title: str
    tier: Literal[0, 1, 2]
    stage: Annotated[int, Field(ge=0, le=6)]
    oracle_type: OracleType
    mr_class: MrClass | None
    requirement_ids: list[str]
    oracle_name: str
    outcome: Outcome
    counterexample: str | None
    hypothesis_examples_tried: Annotated[int, Field(ge=0)] | None
    hypothesis_shrink_steps: Annotated[int, Field(ge=0)] | None
    stage_wall_clock_ms: Annotated[int, Field(ge=0)] | None
    mutation_kill_rate: Annotated[float, Field(ge=0, le=1)] | None
    surviving_mutants: list[Mutant] | None
    vanilla_shadow_missed: bool | None
    false_positive_reason: str | None
    arbiter_resolution: Literal["SPEC_UPDATED", "TEST_UPDATED", "BOTH", "WONTFIX"] | None
    token_cost_usd: Annotated[float, Field(ge=0)] | None
    langfuse_trace_id: str | None
    notes: str | None

    @model_validator(mode="after")
    def caught_bug_has_counterexample(self):              # Req 25.9
        if self.outcome == "CAUGHT_BUG" and self.oracle_type in COUNTEREXAMPLE_TYPES:
            require_non_null(self.counterexample, self.hypothesis_examples_tried, self.hypothesis_shrink_steps)
        return self

class VanillaComparison(BaseModel):                       # Req 26.10; all present, each may be null
    vanilla_test_count: int | None; vanilla_tests_passed: int | None; vanilla_tests_failed: int | None
    vanilla_line_coverage_pct: float | None; vanilla_branch_coverage_pct: float | None
    vanilla_mutation_kill_rate: float | None; vanilla_execution_time_ms: int | None
    vanilla_test_type_breakdown: TestTypeBreakdown | None; vanilla_cost_usd: float | None
    hardened_pbt_examples_tried: int | None; hardened_mutation_kill_rate: float | None
    hardened_execution_time_ms: int | None; hardened_cost_usd: float | None
    pre_fix_snapshot: str | None

class VanillaBaselineEvent(VerificationEvent, VanillaComparison):  # Req 25.10
    oracle_type: Literal["VANILLA_BASELINE"]
```

`parse_event(d)` validates against `VanillaBaselineEvent` when `d["oracle_type"] == "VANILLA_BASELINE"` and against `VerificationEvent` otherwise; `extra="forbid"` rejects comparison fields on any other event type. The counterexample rule does not apply to JEV_EVAL, VANILLA_BASELINE, MUTATION_GATE, STAGE0_CONTRADICTION, or ARBITER_DISPUTE events. `notes` is free text, except on VANILLA_BASELINE and JEV_EVAL events, where it is a compact JSON object (keys given in those subsections) so the report can parse it.

**Serialization.** `to_line(ev) = json.dumps(ev.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n"`. `model_dump` keeps `None` values, so nulls are written explicitly. `parse_event(json.loads(to_line(ev))) == ev` is the round-trip property (Req 25.11).

**Append.**

```python
def append(raw: dict) -> UUID | ToolError:
    try: ev = parse_event(redact_tree(raw))                        # redact, then validate (23.9, 25.4)
    except ValidationError as e: return ToolError("SCHEMA", redact(str(e)))       # nothing written
    data = to_line(ev).encode()
    fd = os.open(log_path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    with flock(fd, LOCK_EX):
        size = os.fstat(fd).st_size
        if size and last_byte(log_path) != b"\n": return ToolError("LOG_TAIL_INCOMPLETE", …)   # never repair in place
        ids = id_index.load(expected_size=size)                    # rebuilt by scanning the log if stale
        if ev.event_id in ids: return ToolError("DUPLICATE_EVENT_ID", str(ev.event_id))        # 25.5
        write_all(fd, data); os.fsync(fd)                          # one complete line (25.3)
        id_index.add(ev.event_id, new_size=size + len(data))
    return ev.event_id
```

- Every writer (MCP server, both hook processes, the eval runner) goes through this function. The exclusive `flock` on the log file serialises appends across processes, and `O_APPEND` puts every write at the end, so existing bytes are never touched (Req 25.1, 25.2, 25.12).
- The ID index `<log>.ids` stores the log size it was built for and one `event_id` per line. It is rebuilt at process startup and, under the lock, whenever its recorded size differs from the log's current size (another process appended).
- A log whose last byte is not a newline (a crash mid-write) is left untouched and further appends are refused until the user repairs it, because truncating would break the byte-prefix invariant.
- `project_id` is always set by the writer from `VERIFICATION_PROJECT_ID`, overriding any value supplied by the caller (Req 24.33).

### Arbiter_Agent (Req 24.9, 24.27, 24.28)

The trigger and status transitions are in `arbitration_step` above: the third consecutive FAILED result of the same Tier 2 task writes ARBITRATING and calls `invoke_arbiter`. This subsection covers the agent itself.

**Inputs.** `ArbiterIn.failure_history`: one `FailureRecord` per failed attempt since the last reset, with failing oracles, shrunk counterexamples, kill rate, and out-of-scope files. The agent can also read the whole repository: the task's harness, the property IR, requirements.md, design.md, the stubs, the Builder's implementation at the latest `head`, and earlier `DISPUTE_RESOLUTION.md` entries.

**Tools.** `read_file`, `list_dir`, `run_harness()` (runs `run_locked_harness` on the latest `head` without logging), and `write_file(path, content)`, which accepts only paths under `tests/`, `.kiro/specs/capme-engine/design.md`, and `.kiro/specs/capme-engine/DISPUTE_RESOLUTION.md`. `src/` and requirements.md are never writable. The loop uses `agent_model` and `token_budget_per_task`.

**Output.** The agent ends by calling `resolve(resolution, rationale)`. The pipeline then checks that the changed files match the resolution and rejects the result otherwise:

| Resolution | Allowed changes (besides a new `DISPUTE_RESOLUTION.md` entry, which is required) | Next status |
|---|---|---|
| SPEC_UPDATED | design.md only | RERUN, failure count 0, harness regenerated on the rerun |
| TEST_UPDATED | `tests/` only | RERUN, failure count 0, stored hashes replaced for the changed files under `tests/properties/` |
| BOTH | design.md and `tests/` | RERUN, failure count 0, hashes replaced, then harness regenerated on the rerun |
| WONTFIX | none | WAIVED |

For BOTH, the regeneration from the updated design.md replaces the Arbiter's edits inside the task's harness directory; its edits elsewhere under `tests/` remain. **Flagged for review.**

Each `DISPUTE_RESOLUTION.md` entry has a heading `## <task_id> <ts_utc>` followed by the resolution, the rationale, and the changed files. The pipeline writes `verification/arbiter/<task_id>/changes.patch` and `resolution.json`, then logs one event with `oracle_type` ARBITER_DISPUTE, `outcome` ARBITER_INVOKED, `stage` 6, `arbiter_resolution` set, and the changed files in `notes`. Only after that append succeeds does the status move from ARBITRATING to RERUN or WAIVED (Req 24.27, 24.28). A rejected result, an agent error, or a budget exhaustion without `resolve` leaves the status ARBITRATING.

### Showcase_Report generator (Req 26.10–26.18)

`generate_showcase_report(log_path)` reads exactly two inputs: the Verification_Log and `verification/log/langfuse_costs.json`. The cost snapshot is produced beforehand by `python -m capme_verification.report fetch-costs`, which queries Langfuse for the cost of every trace ID found in the log; if Langfuse is unavailable the snapshot is left as it was (or empty). The report never calls Langfuse itself, so the same inputs always produce the same bytes (Req 26.17, 26.18).

**Determinism rules.**

- Events are sorted by `(ts_utc, event_id)`; tasks by natural sort of `task_id` (`7.3` before `7.10`); breakdown keys alphabetically, with null shown as `none`.
- Numbers use fixed formats: percentages and kill rates `f"{x * 100:.1f}%"`, times as integer milliseconds, costs `f"${x:.4f}"`, missing values `n/a`.
- The only timestamp in the report is "Data through: <max ts_utc>". No generation time, host name, or path is printed.
- Markdown cells escape `|` and newlines. The file is written with `write_json_atomic`'s lock-and-replace method to `verification/log/summary_report.md` (Req 26.11).

**Comparison data.** Tier 2 tasks with at least one VANILLA_BASELINE event are "compared tasks". Each task's comparison fields come from its latest VANILLA_BASELINE event. That event's `notes` JSON has the keys `reason`, `model`, `token_budget`, `vanilla_tokens_used`, and `llm_calls: [{arm, agent, trace_id, token_cost_usd}]`.

**Cost rule.** For each LLM call: `langfuse_costs[trace_id]` if present, else `token_cost_usd`, else no value. An arm's cost cell is the sum over its calls; it is `n/a` when no call has a value and is prefixed with `≥` when only some do.

**Table rows (Req 26.12).** Columns `Metric | Vanilla SDD | Hardened Pipeline`:

| Row | Vanilla SDD | Hardened Pipeline |
|---|---|---|
| tests executed | `vanilla_test_count` | distinct `oracle_name`s of stage 3 events |
| PBT examples | `n/a` | `hardened_pbt_examples_tried` |
| line coverage | `vanilla_line_coverage_pct` | not measured |
| branch coverage | `vanilla_branch_coverage_pct` | not measured |
| mutation kill rate | `vanilla_mutation_kill_rate` | `hardened_mutation_kill_rate` |
| bugs caught | CAUGHT_BUG events with `vanilla_shadow_missed` false | CAUGHT_BUG events |
| false negatives | CAUGHT_BUG events with `vanilla_shadow_missed` true | not measured |
| false positives | not measured | FALSE_POSITIVE events |
| execution time | `vanilla_execution_time_ms` | `hardened_execution_time_ms` |
| cost | cost rule, `arm = vanilla` | cost rule, `arm = hardened` |

The aggregate table sums counts, times, and costs over compared tasks and gives the unweighted mean of percentages and kill rates over tasks where the value is non-null.

**Report sections, in order.**

1. Executive summary: number of compared tasks, hardened bugs caught, vanilla false negatives, mean hardened and vanilla kill rates, number of waived tasks.
2. Aggregate table, then one table per compared task.
3. Bugs caught, broken down by `tier`, `oracle_type`, `mr_class`, `stage`, and requirement ID (an event with several requirement IDs counts once under each) (Req 26.13).
4. One section per CAUGHT_BUG event: oracle name, shrunk counterexample in a fenced block, requirement IDs, stage, `stage_wall_clock_ms`, Hypothesis_Telemetry counts, and "Would vanilla have caught this?": `Yes` when `vanilla_shadow_missed` is false, `No` when true, `Unknown (<reason from notes>)` when null (Req 26.14).
5. Arbiter disputes: every ARBITER_DISPUTE event with task, time, resolution, and changed files (Req 26.15).
6. Waived tasks: tasks whose latest ARBITER_DISPUTE resolution is WONTFIX (Req 24.28).
7. Limitations: the number of compared tasks; the model and token budget of each arm, read from `notes` (stating whether they were identical for every task); that all results come from the single project `project_id`; that hardened false negatives and hardened coverage are not measured; that Builder LLM cost is excluded from both arms; that the test-type breakdown is heuristic; and that Stage 0 path consistency can miss contradictions outside the pointisable subclass (Req 26.16).

### Jev evaluation runner (Req 21.21–21.24)

This subsection details the evaluation sets introduced in component 18. Where the two differ, this subsection governs: one file per question, with the question name taken from the file name.

**Evaluation files.** `verification/jev_eval/<question>.jsonl`, one object per line:

```json
{"id": "risk_tier-017", "state": {"…": "…"}, "expected": "HIGH_CRITICAL", "notes": "rm -rf on a mounted volume"}
```

`id` is unique within the file; `state` is the Jev state passed to `evaluate`; `expected` is the label (a choice key, a score level, or a boolean); `notes` is free text or null. The `JevQuestion` definition comes from the production call-site registry, so the evaluation asks exactly the production question. A file with fewer than 50 lines makes that question degraded with reason `eval set too small` (Req 21.21).

**Runner.** `python -m capme_verification.jev_eval [--force]` imports `capme.jev` at call time to reuse `OllamaJevClient` and the call-site question definitions. This is the second exception, after `capme.security.redact`, to the rule that the pipeline imports no `capme` module. **Flagged for review.** The backend's `jev/eval.py` calls the runner in-process at startup and after each warm-up.

```
run(force=False):
  version = f"{model}@sha256:{digest}"                 # digest of the model entry in GET {OLLAMA_HOST}/api/tags
  if not force and version == read("verification/jev_degraded.json").model_version: return
  client.warm_up(); one discarded evaluate call       # excluded from latency
  for question in sorted(files):
      for ex in lines: t0 = monotonic(); r = evaluate(ex.state, {question: Q}, timeout_s=site timeout); lat.append(ms)
                       on error or timeout: use the question's safe default as the answer
      m = metrics(results)
      degraded = m.accuracy < MIN_ACCURACY[question] or len(lines) < 50
      log JEV_EVAL event; collect degraded
  write_json_atomic("verification/jev_degraded.json", {...})
```

Ollama's `POST /api/show` does not return the model digest; `GET /api/tags` lists each local model with its `digest`, which is what `model_version` uses.

**Metrics (`jev_eval/metrics.py`, pure functions).**

| Metric | Definition |
|---|---|
| accuracy | share of examples whose prediction equals `expected`. Prediction: `top_choice` (Choice), the most probable level (Score), `probability_true ≥ t` (Bool, `t` = the production threshold, 0.95 for `reversible`, else 0.50), the derivation returned by the production code (claim derivation) |
| Brier score | mean over examples of Σ_k (p_k − y_k)² over the answer classes; for Bool, (p − y)². Null for claim derivation, which yields no probability |
| expected calibration error | confidence = probability of the predicted class; 10 equal-width bins on [0, 1] (last bin closed); ECE = Σ_b (n_b / N) · |accuracy_b − mean confidence_b|. Null for claim derivation |
| p50, p95 latency | nearest-rank percentiles of per-example wall-clock milliseconds, after the warm-up call |

The minimum accuracies are the table in component 18 ("Starting per-question minimum accuracy").

**Outputs.**

- `verification/jev_degraded.json`: `{model_version, data_through, questions: {<question>: {accuracy, minimum, n, degraded, reason}}, degraded: [<question>, …]}`. The backend reads it at startup; for each listed question, `callsites.call` returns the safe default instead of the classifier result, and `/api/status` lists the question as degraded (Req 21.23). If the file is missing or unparsable, the backend treats every question as degraded until a run completes, because that is the safe outcome.
- One JEV_EVAL event per question per run (Req 21.24): `task_id = "jev_eval"`, `task_title = "Jev evaluation <model_version>"`, `tier` 2, `stage` 6, `oracle_name` = the question, `outcome` CAUGHT_BUG when degraded and PASSED otherwise, `requirement_ids` `["21.21", "21.22", "21.23"]`, `stage_wall_clock_ms` = the question's total run time, and `notes` = `{model_version, n, accuracy, brier, ece, p50_ms, p95_ms, minimum, degraded_reason}`. All other fields are null.

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system-essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

These are the properties the locked harness checks. Each property names its oracle class, which the harness records as `oracle_type` and, for METAMORPHIC properties, `mr_class` in the Verification_Log (Req 25.7). The property number is the `property_id` of the matching `OracleResult`. One property is a Jev-behaviour property (Classifier: tev1): it calls the real `tev1` model through local Ollama with no mock or recorded responses (Req 24.34). Every other property that involves classification injects generated classifier answers, errors, and timeouts through a `JevClient` test double, so the property holds for every possible classifier output (Req 24.35). Properties marked Classifier: none touch no classifier. Each property is implemented as a single property-based test with at least 100 examples (the locked profiles run 200).

The earcon half of item 7 in the property brief is written as Property 50, so that Properties 1 to 49 keep the brief's numbering and each property has one implementation language.

**CSP and protocol**

### Property 1: CSP JSON round-trip

*For all* valid CSP objects (generated with and without each optional field, with non-ASCII text, boundary floats in [0, 1], and SYSTEM_ERROR CSPs), `csp_to_json` *shall* produce JSON that validates against the exported CSP schema, and `csp_to_json(csp_from_json(csp_to_json(c)))` *shall* be byte-identical to `csp_to_json(c)` with `csp_from_json(csp_to_json(c))` equal to `c`.

**Validates: Requirements 1.21, 1.22**
**Oracle:** METAMORPHIC/INVERTIVE · **Language:** Python · **Classifier:** none

### Property 2: Wire_Protocol envelope round-trip

*For all* valid envelopes `{v, id, type, ts, payload}` (every event type of the catalogue with a generated valid payload, plus unknown `type` strings with arbitrary JSON-object payloads), `parse_envelope(envelope_to_json(e))` *shall* return an envelope equal to `e`.

**Validates: Requirements 3.1, 3.13**
**Oracle:** METAMORPHIC/INVERTIVE · **Language:** Python · **Classifier:** none

### Property 3: csp_version acceptance rule

*For all* strings `s` used as `csp_version` in an otherwise valid CSP (generated from MAJOR.MINOR.PATCH triples around the supported major and minimum minor, leading zeros, negative signs, missing or extra components, whitespace, and arbitrary text), `validate_csp` *shall* pass step 2 exactly when `s` matches `^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$` with MAJOR = `SUPPORTED_MAJOR` and MINOR ≥ `SUPPORTED_MIN_MINOR`, and otherwise *shall* return a SYSTEM_ERROR of kind VERSION_MISMATCH with the headline "That response was malformed. Please retry."

**Validates: Requirements 1.2, 1.3**
**Oracle:** PBT_INVARIANT · **Language:** Python · **Classifier:** none

### Property 4: SYSTEM_ERROR CSPs carry and trigger no earcon

*For all* failure kinds in {PARSE_FAILURE, SCHEMA_FAILURE, VERSION_MISMATCH} and all reason strings, `make_system_error` *shall* return a CSP with `earcon_cue` and `dominant_derivation` null, a fresh version-4 `message_id`, the headline given for that kind, empty `voice_options_prompt`, `grammar_triggers`, `provenance_ledger`, and `audit_claims`, and no optional fields; and *for all* releases of such a CSP, including after any draft cue sent for an earlier attempt of the same turn, the CAPME_Bridge *shall* send no `earcon.cue` whose `message_id` is the SYSTEM_ERROR CSP's `message_id`.

**Validates: Requirements 1.18, 1.19, 1.20, 2.7, 9.14**
**Oracle:** PBT_INVARIANT · **Language:** Python · **Classifier:** none

### Property 5: Stream scanner is chunking-invariant

*For all* valid CSP JSON documents (with and without a ```` ```json ```` fence, leading whitespace, escaped quotes and braces inside strings) and *for all* partitions of the document into consecutive chunks, feeding the chunks to `CspStreamScanner.feed` and then calling `finish` *shall* yield the same sequence of FIELD_COMPLETE `(key, raw)` events and the same DRAFT_EARCON events as feeding the whole document in one chunk; and the scanner *shall* emit a DRAFT_EARCON exactly when the first depth-1 key is `epistemic_summary`, its first key is `earcon_cue`, and that value is a valid Earcon name.

**Validates: Requirements 2.4, 2.5, 2.6, 2.7**
**Oracle:** METAMORPHIC/PERMUTATIVE · **Language:** Python · **Classifier:** none

### Property 6: Headline ceiling and word-count acceptance

*For all* Arousal_phys values a1 ≤ a2 in [0, 1], `headline_ceiling` *shall* satisfy `headline_ceiling(a1) ≥ headline_ceiling(a2)`, return 32 for a null estimate or any value ≤ 0.55, and return 12 at 1.0; and *for all* headlines and AffectEstimates, the validator *shall* accept the headline at step 6 exactly when 12 ≤ word count ≤ `headline_ceiling(affect)` and the estimated speech duration is below 15 s.

**Validates: Requirements 1.7, 10.1, 10.2, 10.3**
**Oracle:** METAMORPHIC/INCLUSIVE · **Language:** Python · **Classifier:** none

### Property 7: Envelope deduplication is idempotent

*For all* sequences of valid inbound envelopes and *for all* sequences obtained from them by repeating any envelopes (immediately or later, including after a simulated reconnect), the CAPME_Bridge receive algorithm *shall* produce the same handler dispatches and the same L3 state as for the sequence without repeats, and *shall* send an `ack` for every received envelope whose `type` is not `ack`, repeats included.

**Validates: Requirements 3.4, 3.8**
**Oracle:** METAMORPHIC/IDEMPOTENT · **Language:** Python · **Classifier:** none

### Property 8: Journal replay preserves order and delivers each unacked envelope once

*For all* interleavings of backend sends, client acks, disconnects, and reconnects for one client, the envelopes the CAPME_Bridge sends to that client after each reconnect *shall* begin with exactly the envelopes journaled and not yet acked, each once, in original send order, before any envelope first sent after the reconnect, and an envelope *shall* leave the journal only when its `ack` is received.

**Validates: Requirements 3.5, 3.6**
**Oracle:** PBT_INVARIANT · **Language:** Python · **Classifier:** none

**Epistemic algebra**

### Property 9: Knowledge-order join laws

*For all* Belnap values x, y, z in {T, F, N, B}, `JOIN` *shall* satisfy x ⊕_k y = y ⊕_k x, (x ⊕_k y) ⊕_k z = x ⊕_k (y ⊕_k z), and x ⊕_k x = x, with N as identity and B as top.

**Validates: Requirements 11.10, 11.14**
**Oracle:** BELNAP_BILATTICE · **Language:** Python · **Classifier:** none

### Property 10: CONFLICT_DETECTED is absorbing

*For all* Belnap values x, x ⊕_k B *shall* equal B; and *for all* lists of claims and `visual_topology` nodes, adding one claim with `derivation` CONFLICT_DETECTED or one node with `epistemic_type` CONFLICT_DETECTED at any position *shall* make `dominant` return CONFLICT_DETECTED.

**Validates: Requirements 11.10, 11.13**
**Oracle:** METAMORPHIC/ADDITIVE · **Language:** Python · **Classifier:** none

### Property 11: No conflict from inputs without conflict

*For all* lists of claims and nodes in which no claim `derivation` and no node `epistemic_type` is CONFLICT_DETECTED (including MULTI_HOP_INFERENCE claims with empty and non-empty inference paths, and the empty list), `dominant` *shall* return a value other than CONFLICT_DETECTED, and *shall* return CONFLICT_DETECTED for any list only when the join value is B.

**Validates: Requirements 11.8, 11.9, 11.11, 11.12, 11.15**
**Oracle:** BELNAP_BILATTICE · **Language:** Python · **Classifier:** none

### Property 12: dominant_derivation is permutation-invariant

*For all* CSPs and *for all* permutations of their `audit_claims` and of their `visual_topology` nodes (with `cited_span_ids` and `provenance_span_ids` kept attached to their elements), `dominant` *shall* return the same EpistemicDerivation for the permuted CSP as for the original.

**Validates: Requirements 11.10, 11.14**
**Oracle:** METAMORPHIC/PERMUTATIVE · **Language:** Python · **Classifier:** none

### Property 13: Learning and decisions never remove CONFLICT_DETECTED

*For all* released CSPs containing at least one CONFLICT_DETECTED claim, node, or `dominant_derivation`, and *for all* sequences of L1 bandit updates, L2 batch updates, L5 calibration activations, ALWAYS and THIS_CONTEXT preference rules, `feedback.event`s of every `target`, natural-language feedback with generated classifier answers, and APPROVE and DECLINE `hitl.answer`s, every CONFLICT_DETECTED value on those claims, nodes, and `dominant_derivation` *shall* be unchanged afterwards; the only change permitted is a reclassification by the Allen_Verifier after a new ProvenanceSpan for the same (`entity_key`, `claim_predicate`).

**Validates: Requirements 11.16, 12.10**
**Oracle:** PBT_INVARIANT · **Language:** Python · **Classifier:** injected

### Property 14: Derivation follows set containment of propositions

*For all* claims with generated propositions P, cited spans S, and generated entailment probabilities `prob(i, j)`, with E(s) = {pᵢ | prob(i, s) ≥ 0.50} and no Allen conflict, `derive` *shall* remove exactly the spans with E(s) = ∅ from `cited_span_ids`, and *shall* return SPECULATIVE_EXTRAPOLATION if any span was removed or none was cited, else DIRECT_EXTRACTION if P ⊆ E(s) for some single span s, else MULTI_HOP_INFERENCE if P ⊆ ⋃ E(s), else SPECULATIVE_EXTRAPOLATION; *for all* such claims with an Allen conflict it *shall* return CONFLICT_DETECTED; and when the classifier errors or times out it *shall* return SPECULATIVE_EXTRAPOLATION (or CONFLICT_DETECTED with an Allen conflict).

**Validates: Requirements 11.1, 11.2, 11.3, 11.4, 11.5, 11.6, 11.7, 21.17**
**Oracle:** SET_CONTAINMENT · **Language:** Python · **Classifier:** injected

### Property 15: Allen relation is unique and converse-consistent

*For all* pairs of intervals a, b with `start < end`, including intervals with −∞ starts and +∞ ends, `relation(a, b)` *shall* return exactly one of the 13 Allen relations, agreeing with the endpoint definition of that relation, and `relation(b, a)` *shall* equal the converse of `relation(a, b)` (< ↔ >, m ↔ mi, o ↔ oi, s ↔ si, d ↔ di, f ↔ fi, = ↔ =).

**Validates: Requirements 12.1, 12.2**
**Oracle:** ALLEN_TEMPORAL · **Language:** Python · **Classifier:** none

### Property 16: Bi-temporal pair classification partitions span pairs

*For all* CSPs whose `provenance_ledger` holds two or more spans sharing (`entity_key`, `claim_predicate`), with generated values and valid-time bounds (each bound possibly absent), `classify_pair` *shall* assign each pair exactly one of CONFLICT_DETECTED, TEMPORAL_EVOLUTION, or CONSISTENT, where same `value` gives CONSISTENT, different `value` with a relation in {o, oi, s, si, d, di, f, fi, =} gives CONFLICT_DETECTED, and different `value` with a relation in {<, >, m, mi} gives TEMPORAL_EVOLUTION; after enrichment, each CONFLICT_DETECTED pair *shall* leave its citing claims at CONFLICT_DETECTED, its citing nodes at `epistemic_type` CONFLICT_DETECTED and `status` CONFLICT, `has_unresolved_conflict` true, and `earcon_cue` ALERT_CONFLICT, and each TEMPORAL_EVOLUTION pair *shall* add a `precedes` edge from every node citing the earlier span to every node citing the later span and no other edge.

**Validates: Requirements 12.2, 12.4, 12.5, 12.6, 12.7, 12.9**
**Oracle:** ALLEN_TEMPORAL · **Language:** Python · **Classifier:** none

### Property 17: Allen composition table is sound

*For all* triples of intervals a, b, c with real-valued endpoints and `start < end`, `relation(a, c)` *shall* be a member of `COMP[relation(a, b), relation(b, c)]`, and the TypeScript and Kotlin copies loaded from `allen_comp.json` *shall* contain the same 169 entries.

**Validates: Requirements 7.8, 12.1**
**Oracle:** ALLEN_TEMPORAL · **Language:** Python · **Classifier:** none

**Layout**

### Property 18: Graph_Pruner preserves every CONFLICT node

*For all* `visual_topology` graphs (up to 200 nodes and 1,000 edges, with generated statuses, `epistemic_type`s, `criticality_weight`s, and edge weights) and both Device_Classes, every node with `status` CONFLICT or `epistemic_type` CONFLICT_DETECTED in the input *shall* appear in the output of `prune`, including when the number of CONFLICT nodes exceeds K_max.

**Validates: Requirements 7.1, 7.4, 7.11**
**Oracle:** PBT_INVARIANT · **Language:** TypeScript + Kotlin · **Classifier:** none

### Property 19: Pruned size, determinism, and bottleneck-optimal bridges

*For all* input graphs and both Device_Classes, `prune` *shall* keep at most K_max nodes (3 on MOBILE_PORTRAIT_TOUCH, 4 on DESKTOP_LANDSCAPE) unless the number of CONFLICT nodes exceeds K_max, in which case it *shall* keep exactly the CONFLICT nodes; two calls on the same graph and Device_Class *shall* return identical output; and every bridge edge from u to v *shall* have weight equal to the minimum edge weight of its `viaIds` path, label "via +k steps" with k = `viaIds` length ≥ 1, and no other simple path from u to v whose intermediates are all unkept *shall* have a larger minimum edge weight.

**Validates: Requirements 7.2, 7.3, 7.4, 7.6, 7.7, 7.10**
**Oracle:** BOTTLENECK_SEMIRING · **Language:** TypeScript + Kotlin · **Classifier:** none

### Property 20: Graph_Pruner matches a naive reference

*For all* input graphs of at most 8 nodes and both Device_Classes, `prune` *shall* return the same kept nodes in the same order and the same edges as a reference implementation that selects nodes directly from the rules of Req 7.1 to 7.5 and, for each ordered pair of kept nodes, enumerates every simple path with only unkept intermediates and picks the bridge by maximum bottleneck, then fewest intermediates, then lexicographic `id` sequence; and in both outputs a kept node u *shall* reach a kept node v if and only if u reaches v in the input.

**Validates: Requirements 7.1, 7.3, 7.5, 7.6, 7.7, 7.9**
**Oracle:** METAMORPHIC/DIFFERENTIAL · **Language:** TypeScript + Kotlin · **Classifier:** none

### Property 21: Viewport camera clears checked nodes and tap targets stay in the Thumb_Zone

*For all* layouts of up to 200 node rectangles and up to 10 overlays on DEEP_AUDIT_MOBILE and GLANCEABLE_DESKTOP viewports, `isOccluded(n, o)` *shall* be true exactly when neither the x-axis nor the y-axis Allen relation of n to o is in {<, >, m, mi}; when some translation in the candidate set clears every checked node, every checked node shifted by the returned `dy` *shall* be unoccluded by every overlay and lie inside the viewport, and `unresolved` *shall* be empty; otherwise the returned `dy` *shall* clear a prefix of the checked-node order at least as long as any candidate does, and `unresolved` *shall* list exactly the nodes not cleared. *For all* MOBILE_PORTRAIT_TOUCH viewports and initial tap-target rectangles, `placeTapTargets` *shall* return approve and "Pin for Desk" targets at least 64 dp wide and high that lie entirely inside Z_thumb = [0.05W, 0.95W] × [0.45H, 0.95H].

**Validates: Requirements 8.1, 8.2, 8.4, 8.5, 8.6, 8.7, 8.8, 8.9**
**Oracle:** RECTANGLE_ALGEBRA · **Language:** TypeScript + Kotlin · **Classifier:** none

### Property 22: TypeScript and Kotlin ports agree

*For all* fixtures in `tests/unit/fixtures/render/` and *for all* generated (CSP, Render_Cell, viewport, settings) inputs, the TypeScript and Kotlin implementations of `compile`, `prune`, `resolveCamera`, `placeTapTargets`, `activeSurfaces`, `statusColour`, and the Render_Cell table *shall* produce identical canonical-JSON outputs, and on fixtures both *shall* equal `expected_plan`.

**Validates: Requirements 6.1, 6.6, 6.7, 6.8, 6.9, 6.10, 6.11, 6.12, 6.13, 7.10, 8.6**
**Oracle:** METAMORPHIC/DIFFERENTIAL · **Language:** TypeScript + Kotlin · **Classifier:** none

**Risk and HITL**

### Property 23: No VOICE or TAP answer executes a HIGH_CRITICAL proposal

*For all* HIGH_CRITICAL HITL_Proposals and *for all* sequences of `hitl.answer` events (any mix of decisions, surfaces, `confirmation_step` values, repeats, and connections of both client types in every Render_Cell, plus internal VOICE approvals from the Voice_Intent_Resolver), the Mutation_Risk_Gate *shall* call `MutationExecutor.execute` only after an APPROVE with `surface` DESKTOP_DIFF, `confirmation_step` 2, from a Desktop_Client connection whose Render_Cell is DEEP_AUDIT_DESKTOP, and *shall* answer every other APPROVE with a rejection `notice`, no execution, and the proposal still deferred in the Continuity_Ledger.

**Validates: Requirements 13.7, 13.9, 13.10**
**Oracle:** PBT_INVARIANT · **Language:** Python · **Classifier:** injected

### Property 24: Risk floor rules

*For all* HITL_Proposals, configured Critical_Scope sets, and generated classifier outcomes (any `risk_tier` choice with any `reversible` probability, an error, a timeout, or the not-ready state), `classify_risk` *shall* return a `risk_tier` of at least MEDIUM whenever `reversible` is below 0.95, HIGH_CRITICAL whenever `target_scope` intersects a Critical_Scope, and HIGH_CRITICAL with `reversible` 0.0 whenever the classifier errors, times out, or is not ready.

**Validates: Requirements 13.2, 13.3, 13.4, 21.13, 21.17**
**Oracle:** PBT_INVARIANT · **Language:** Python · **Classifier:** injected

### Property 25: Routing is invariant to affect

*For all* HITL_Proposals, generated classifier answers, origin Render_Cells, and *for all* pairs of AffectEstimates (including null, stale, and extreme values) held as the session's latest estimate, the `risk_tier`, `reversible`, and `RouteDecision` (action, `allowed_surfaces`, `defer_reason`, `double_confirm_on_voice`, `speak`) computed for the proposal *shall* be identical under both estimates.

**Validates: Requirements 13.5, 13.6, 16.15**
**Oracle:** METAMORPHIC/DIFFERENTIAL · **Language:** Python · **Classifier:** injected

### Property 26: Double_Confirmation_Dialogue ignores bot-time speech and requires a later second yes

*For all* MEDIUM HITL_Proposals answered by voice and *for all* interleavings of Transcripts (yes, no, and other answers with arbitrary `turn_seq` and `during_bot` values), bot start and stop events, and clock advances, any Transcript with `during_bot` = true or arriving while the bot is speaking *shall* leave the `DialogueState` unchanged, and the dialogue *shall* reach EXECUTED only after a first yes, a completed read-back, and a second yes whose `turn_seq` is greater than the `turn_seq` recorded when the read-back ended, received within 60 s of that end.

**Validates: Requirements 13.11, 13.12, 13.16**
**Oracle:** PBT_INVARIANT · **Language:** Python · **Classifier:** none

### Property 27: Decided proposals never execute again

*For all* HITL_Proposals of every `risk_tier` and *for all* sequences of `hitl.answer` events, including concurrent duplicates, `MutationExecutor.execute` *shall* be called at most once per `proposal_id`, never after the proposal is DECLINED, and every answer arriving after the proposal is EXECUTED or DECLINED *shall* produce the already-decided `notice` and no state change.

**Validates: Requirements 13.17, 13.18**
**Oracle:** PBT_INVARIANT · **Language:** Python · **Classifier:** none

**Ledger and voice**

### Property 28: Ledger terminal-state invariant

*For all* sequences of Continuity_Ledger creations and status-change requests (to any status, repeated, and concurrent), each entry *shall* change status at most once after creation, only from PINNED_UNRESOLVED to RESOLVED, SUPERSEDED, or DECLINED with `resolved_at` set, and every request on an entry in RESOLVED, SUPERSEDED, or DECLINED *shall* return `TransitionRejected` and leave the entry byte-identical.

**Validates: Requirements 14.2, 14.13, 14.14, 14.17**
**Oracle:** PBT_INVARIANT · **Language:** Python · **Classifier:** none

### Property 29: Pinning is idempotent per message_id

*For all* sequences of pin requests and deferrals (USER_PIN, HIGH_CRITICAL_DEFERRED, APPROVAL_TIMEOUT, GATE_UNAVAILABLE) over a set of `message_id`s, repeating any request *shall* produce the same ledger contents as issuing it once, so that at most one PINNED_UNRESOLVED entry exists per `message_id` and a repeated request returns the existing entry unchanged.

**Validates: Requirements 14.5, 14.6, 14.7**
**Oracle:** METAMORPHIC/IDEMPOTENT · **Language:** Python · **Classifier:** none

### Property 30: Desktop hydration order

*For all* ledgers with generated entries of every status and Defer_Reason and arbitrary `created_at` values (ties included), `unresolved_for_hydration` *shall* return exactly the PINNED_UNRESOLVED entries, with every HIGH_CRITICAL_DEFERRED entry before every other entry and entries within each group in ascending `created_at` order, and the CAPME_Bridge *shall* send one `ledger.update` per entry in that order.

**Validates: Requirements 14.12, 14.15**
**Oracle:** PBT_INVARIANT · **Language:** Python · **Classifier:** none

### Property 31: Voice intent thresholds and single clarification

*For all* Transcripts with `during_bot` = false, active CSPs (or none), pending-proposal states, and generated batch answers (any `kinetic_voice_intent` distribution and any `is_new_request` probability, or a classifier failure), the Voice_Intent_Resolver *shall* dispatch the classifier's top option only when its probability is 0.80 or higher; otherwise it *shall* apply `is_stop_phrase()` and then `is_digest_request()`, and when neither matches it *shall* start a new user turn exactly when `is_new_request` is 0.80 or higher or the classifier failed, and speak "Say again?" otherwise; an APPROVE_PROPOSAL or DECLINE_PROPOSAL dispatch *shall* reach the Mutation_Risk_Gate as a `hitl.answer` with decision APPROVE or DECLINE and surface VOICE and *shall* never call `MutationExecutor.execute` directly; a new user turn *shall* execute no mutation without the Mutation_Risk_Gate; and *for all* sequences of Transcripts within one user turn and its 5 s retry window, "Say again?" *shall* be spoken at most once.

**Validates: Requirements 15.1, 15.2, 15.3, 15.4, 15.5, 15.6, 15.7, 15.10, 15.11, 15.16**
**Oracle:** PBT_INVARIANT · **Language:** Python · **Classifier:** injected

### Property 32: tev1 voice-intent accuracy meets its minimum

*For all* labelled examples in `verification/jev_eval/kinetic_voice_intent.jsonl` (at least 50), asking `tev1` through local Ollama the production `kinetic_voice_intent` question after one warm-up call *shall* give a `top_choice` equal to the label on a share of examples at least the minimum accuracy declared for `kinetic_voice_intent` in component 18 (0.85), with every returned distribution summing to 1 within ±1e-6.

**Validates: Requirements 15.1, 21.1, 21.21, 21.22, 21.23**
**Oracle:** PBT_INVARIANT · **Language:** Python · **Classifier:** tev1
**Checked with:** task 30.1 (Jev evaluation runner), which produces `verification/jev_eval/kinetic_voice_intent.jsonl`. Property 32 is not part of the task 19.2 locked harness, which checks Property 31 only (DISPUTE_RESOLUTION.md, task 19.2).

**Affect, feedback, evolution**

### Property 33: Privacy perimeter of outbound mode.state

*For all* phone sensor streams, interaction timings, retry and barge-in counts, and Mode_Detector states, every serialized outbound `mode.state` payload *shall* contain only the keys `cognitive_mode`, `device_class`, `manual_override`, `affect`, and `activity_state`, where `affect` is null or contains only `arousal_phys`, `frustration_ui`, `urgency_task`, `fatigue_cog`, `confidence`, and `updated_at`, with no raw sample, latency, count, or session-length value anywhere in the payload, and `affect` *shall* be null whenever the estimate's `confidence` is below 0.40.

**Validates: Requirements 3.3, 16.4, 16.6**
**Oracle:** PBT_INVARIANT · **Language:** Kotlin · **Classifier:** none

### Property 34: Affect combination stays in range and respects staleness

*For all* phone AffectEstimates (or null), generated text-affect results (any `reask_p` and `message_stance`, or a classifier failure), and current times, `effective_affect` *shall* return every component in [0, 1]; with a null phone estimate and a text result it *shall* return Arousal_phys and Fatigue_cog 0 and `confidence` 0.5 with only the Req 16.9 additions applied; with a classifier failure it *shall* return the phone estimate unchanged; and `latest_affect` *shall* return null whenever `updated_at` is more than 30 s before the current time.

**Validates: Requirements 16.9, 16.10, 16.11, 16.13**
**Oracle:** PBT_INVARIANT · **Language:** Python · **Classifier:** injected

### Property 35: Epistemic firewall

*For all* released CSPs and *for all* `feedback.event`s with `target` PRESENTATION, SELECTION, or KNOWLEDGE (any `kind`, `scope`, `strength`, `knob`, and valid `element_ref`), the truth-bearing state (every EpistemicDerivation, ProvenanceSpan, `has_unresolved_conflict` flag, and confidence value, including L5 calibration maps) *shall* be equal before and after `FeedbackRouter.route`; and *for all* CORRECTNESS events, the L1 stance policy and the L2 salience policy *shall* be equal before and after.

**Validates: Requirements 17.4, 17.5, 17.6, 17.13**
**Oracle:** PBT_INVARIANT · **Language:** Python · **Classifier:** injected

### Property 36: Feedback adjustment and revert round-trip

*For all* policy states and *for all* explicit feedback adjustments of every knob, scope, and strength, applying the adjustment and then `revert` on its Policy_Evolution_Diff *shall* produce a policy equal to the policy before the adjustment.

**Validates: Requirements 17.12, 17.14**
**Oracle:** METAMORPHIC/INVERTIVE · **Language:** Python · **Classifier:** none

### Property 37: Bandit headline length stays in bounds

*For all* bandit states (arbitrary update histories and rewards), contexts, and latest AffectEstimates, the L1 headline length *shall* be in [12, 32] and no greater than `headline_ceiling` of that estimate.

**Validates: Requirements 18.1, 18.2, 10.2**
**Oracle:** PBT_INVARIANT · **Language:** Python · **Classifier:** none

### Property 38: Unverified labels never reach L5

*For all* candidate L5 labels from every source (operator-marked WRONG claims with and without a correction, recorded incidents and rollbacks, APPROVE and DECLINE decisions, and presentation feedback), the `calibration_labels` table *shall* contain a label after insertion exactly when its source is an operator-marked WRONG claim with a correction or a recorded incident or rollback, and *shall* never contain a label derived from an approve or decline decision or from presentation feedback.

**Validates: Requirements 18.12, 18.13**
**Oracle:** PBT_INVARIANT · **Language:** Python · **Classifier:** none

### Property 39: Version retention and one-step rollback

*For all* learned artifacts and *for all* sequences of activations and rollbacks, `artifact_versions` *shall* hold the active version and exactly min(n, 3) previous versions, the most recent ones, where n is the number of versions activated before the current one, and `rollback` *shall* make the immediately previous version active in one step.

**Validates: Requirements 18.14**
**Oracle:** PBT_INVARIANT · **Language:** Python · **Classifier:** none

### Property 40: Forgetting curve is bounded and non-increasing

*For all* PersonalKnowledgeModel items (each volatility class, F_k(t₀) ∈ [0, 1]) and *for all* elapsed times 0 ≤ Δt₁ ≤ Δt₂ in days, `familiarity` *shall* satisfy F_k(Δt₂) ≤ F_k(Δt₁) and 0 ≤ F_k(Δt) ≤ F_k(t₀), and every read or promotion *shall* return the decayed value.

**Validates: Requirements 18.6, 20.10**
**Oracle:** METAMORPHIC/INCLUSIVE · **Language:** Python · **Classifier:** none

### Property 41: Calibration question budget

*For all* sequences of candidate proactive calibration questions over generated days, time zones, Cognitive_Modes, and AffectEstimates, at most 2 questions *shall* be asked per calendar day in the configured time zone, and no question *shall* be asked or stored while the latest estimate is non-null with Arousal_phys > 0.55, Frustration_ui > 0.40, or Urgency_task > 0.60.

**Validates: Requirements 19.1, 19.2**
**Oracle:** PBT_INVARIANT · **Language:** Python · **Classifier:** none

**Classifier client, security, verification**

### Property 42: Classifier answer normalisation

*For all* generated `/v1/systemone` answers fed to the `OllamaJevClient` response mapper (Score answers with level index s on n-level scales for n ≥ 2, Choice answers with arbitrary non-negative probability vectors that have a positive sum, and `noul` answers), the mapped Score `value` *shall* equal s / (n − 1) and lie in [0, 1], the mapped Choice probabilities *shall* sum to 1 within ±1e-6, every `probability_true` and `confidence` *shall* lie in [0, 1], and every result *shall* carry a `model_version`.

**Validates: Requirements 21.1, 21.2, 21.3, 21.4, 21.10**
**Oracle:** PBT_INVARIANT · **Language:** Python · **Classifier:** injected

### Property 43: Batch failure applies safe defaults to every question

*For all* call sites, batches of questions, and generated failure modes (transport error, malformed answer, delay beyond the call-site timeout, and the not-ready state), `callsites.call` *shall* return the call site's safe default for every question in the batch, and while the client is not ready it *shall* send no network request.

**Validates: Requirements 21.6, 21.13, 21.17**
**Oracle:** PBT_INVARIANT · **Language:** Python · **Classifier:** injected

### Property 44: Redaction removes every configured secret

*For all* configured secret sets (values of at least 8 characters, overlapping, adjacent, and nested in each other) and *for all* payloads (log lines, Verification_Log events, and Langfuse trace payloads, with secrets embedded at any position and repeated), the output of `redact` and `redact_tree` *shall* contain no substring equal to any configured secret value and no match of any configured secret pattern.

**Validates: Requirements 23.8, 23.9, 23.11**
**Oracle:** PBT_INVARIANT · **Language:** Python · **Classifier:** none

### Property 45: Verification_Log append discipline

*For all* sequences of append requests (valid events, schema-invalid events, events reusing an existing `event_id`, and concurrent appends from several processes), the Verification_Log before each append *shall* be a byte prefix of the log after it, an invalid or duplicate event *shall* add zero bytes and return an error, and every line of the final log *shall* end in a single newline and parse as exactly one event.

**Validates: Requirements 25.1, 25.2, 25.3, 25.4, 25.5, 25.12**
**Oracle:** PBT_INVARIANT · **Language:** Python · **Classifier:** none

### Property 46: Verification event round-trip

*For all* valid Verification_Log events of every `oracle_type`, including VANILLA_BASELINE events with comparison fields and events with explicit nulls, `parse_event(json.loads(to_line(e)))` *shall* equal `e`.

**Validates: Requirements 25.6, 25.8, 25.11**
**Oracle:** METAMORPHIC/INVERTIVE · **Language:** Python · **Classifier:** none

### Property 47: Showcase_Report determinism

*For all* Verification_Logs and Langfuse cost snapshots, generating the Showcase_Report twice from the same inputs *shall* produce byte-identical reports, and *for all* permutations of the log's lines (events are ordered by the unique key (`ts_utc`, `event_id`)), the report *shall* be byte-identical to the report from the original order.

**Validates: Requirements 26.17, 26.18**
**Oracle:** METAMORPHIC/PERMUTATIVE · **Language:** Python · **Classifier:** none

### Property 48: Gate status is independent of vanilla results

*For all* Tier 2 task states (harness results, `harness_tampered` values, hardened Mutation_Gate results, and out-of-scope path sets) and *for all* pairs of vanilla outcomes from {pass, fail, error, timeout}, the PostTaskExec flow *shall* write the same Gate_Status_File content under both vanilla outcomes.

**Validates: Requirements 24.23, 26.7**
**Oracle:** METAMORPHIC/DIFFERENTIAL · **Language:** Python · **Classifier:** none

### Property 49: vanilla_shadow_missed truth table

*For all* combinations of Pre_Fix_Snapshot present or absent, vanilla suite completed or not, hardened oracle outcome on the Pre_Fix_Snapshot (PASSED, FAILED, ERROR, or not run), and vanilla failure and error counts, `shadow_missed` *shall* return true exactly when the snapshot exists, the vanilla suite completed, the hardened oracle FAILED on the snapshot, and every vanilla test passed; false exactly when those first three hold and at least one vanilla test failed or errored; and null with a non-empty reason in every other case.

**Validates: Requirements 26.4, 26.8**
**Oracle:** PBT_INVARIANT · **Language:** Python · **Classifier:** none

**Earcon deduplication (split from item 7 of the brief)**

### Property 50: Earcon deduplication on (message_id, cue)

*For all* sequences of `earcon.cue` events over a set of `message_id`s and cues (repeats, draft then verified cues, and identical re-sends), with mute, volume, Do Not Disturb, and Deep Audit gating off, the Earcon_Engine *shall* start playback for a cue exactly when its `cue` differs from the last cue played for that `message_id`, *shall* stop a still-playing earlier cue for the same `message_id` before playing a different later one, and processing any cue event twice in immediate succession *shall* leave the sequence of playbacks unchanged.

**Validates: Requirements 1.5, 9.10**
**Oracle:** METAMORPHIC/IDEMPOTENT · **Language:** TypeScript + Kotlin · **Classifier:** none

## Error Handling

| Failure | Detection | Behaviour | Req. |
|---|---|---|---|
| LLM error or 30 s token timeout | Provider exception; no token within 30 s of the request or of the previous token | Counts as a failed attempt against the 2-retry limit. After the last attempt: `notice(LLM_UNAVAILABLE)`, no `csp.ready` for the turn | 2.9, 2.11 |
| CSP parse failure | JSON decode error in `CspStreamScanner.finish` or validator step 1 | Log `message_id`, reason, retry count; regenerate under the same `message_id` (D-2). Final failure: SYSTEM_ERROR PARSE_FAILURE, "I couldn't read that response. Please retry." | 1.18, 2.9, 2.10, 2.12 |
| Schema failure | pydantic validation, per-field during streaming and in full; includes headline word count and speech duration, dangling span references | Failing field is not released; regenerate. Final failure: SYSTEM_ERROR SCHEMA_FAILURE, "That response was malformed. Please retry." | 1.14, 1.19, 2.5, 2.9, 2.10, 10.1, 10.2 |
| Version mismatch | Validator step 2: regex, MAJOR equality, MINOR minimum | Treated as a validation failure and retried. Final failure: SYSTEM_ERROR VERSION_MISMATCH | 1.2, 1.3, 2.9 |
| Retries exhausted | Retry counter reaches 2 | SYSTEM_ERROR CSP for the last failure kind (SCHEMA_FAILURE for Req 10.1/10.2 failures), fresh `message_id`, null `earcon_cue`; no `earcon.cue` for that `message_id`; clients discard any cue whose CSP carries `system_error`; no further LLM request for the turn | 1.20, 2.7, 2.10, 9.14 |
| Source missing or non-UTF-8 span | SourceStore lookup miss, or UTF-8 decode error while splicing `[byte_start, byte_end)` | SCHEMA_FAILURE (enters the retry path) | 1.10, 1.12 |
| Invalid `valid_from`/`valid_to` | Both present and `valid_from ≥ valid_to` | SCHEMA_FAILURE | 12.3 |
| Jev not ready (warm-up pending) | `JevClient.ready` is false | `evaluate` raises `NotReady` with no network I/O; call site applies its safe default; `/api/status` reports `classifier_ready: false` with the reason (notice code `CLASSIFIER_NOT_READY`) | 21.12, 21.13 |
| Jev call timeout | Per-site timeout in `callsites.call` (component 18 table) | Call-site safe default: HIGH_CRITICAL and `reversible` 0.0, matchers only, SPECULATIVE_EXTRAPOLATION, entailment 0.0, memo/superseded/contradiction false, feedback unclassified, phone affect unchanged | 21.16, 21.17 |
| Jev batch failure | Transport error or malformed answer for any question in the batch | Safe default for every question in the batch | 21.6 |
| Degraded question | JEV_EVAL accuracy below the component 18 minimum, fewer than 50 examples, or `jev_degraded.json` missing or unparsable (then every question) | Safe default replaces every classifier result for the question; listed in `/api/status`; JEV_EVAL event with outcome CAUGHT_BUG | 21.21, 21.23, 21.24 |
| Ollama down or `tev1` missing at startup | Warm-up fails; `GET /api/tags` lacks `tev1` | Backend starts, reports not ready with reason, retries warm-up every 30 s, safe defaults meanwhile | 21.14 |
| Hosted Jev provider in dev/test | Settings check at startup | Refuse to start, naming the conflicting setting | 21.8 |
| Audio unavailable or `VoiceGateway.say` error | Exception from `say`, or no connected audio session at release | `csp.ready` still sent; `notice(AUDIO_UNAVAILABLE)` | 4.9 |
| Stop during a turn | `is_stop_phrase()` true, or `control` stop | `VoiceGateway.interrupt()`; cancel the in-flight LLM request; no further `csp.ready` or `earcon.cue` for the turn; Transcript not forwarded to the Voice_Intent_Resolver | 4.6 |
| Pause during a turn | `control` pause without a later resume | `interrupt()` once; no `say` calls until resume; `csp.ready` continues | 4.7 |
| Mutation_Risk_Gate unavailable | Exception in `classify_risk`, `route`, or its L3 write | Defer with `defer_reason` GATE_UNAVAILABLE; no execution | 13.19 |
| Rejected or late `hitl.answer` | Component 12 checks | Wrong surface or connection for HIGH_CRITICAL: `notice(HITL_APPROVAL_REJECTED)`, proposal stays deferred. Already decided: `notice(HITL_ALREADY_DECIDED)`, no state change | 13.9, 13.18 |
| Continuity_Ledger write failure | L3 transaction raises | Roll back; entry unchanged; `notice(LEDGER_WRITE_FAILED)`; no `ledger.update` | 14.4 |
| Terminal-state transition request | Guarded `UPDATE … WHERE status = 'PINNED_UNRESOLVED'` changes zero rows | `TransitionRejected`; row byte-identical | 14.13, 14.14, 14.17 |
| WS disconnect (server side) | Socket close or send error | Journal rows stay in L3 until acked; on reconnect, replay in `seq` order before any new envelope | 3.5, 3.6 |
| WS disconnect (client side) | Close not initiated by the user | Desktop_Client: disconnected banner, approve and confirm controls disabled, retry every ≤ 5 s with the same token. Both clients keep their journal (IndexedDB, Room L2) and resend it in order before new envelopes | 3.5, 3.7, 22.4 |
| Protocol version mismatch | `v` ≠ supported version | Ack, discard payload; bridge sends `notice(PROTOCOL_VERSION_MISMATCH)` | 3.4, 3.10 |
| Invalid payload | Known `type`, payload fails its schema | Ack, discard; bridge sends `notice(INVALID_PAYLOAD)` | 3.4, 3.11 |
| Invalid envelope | Not a JSON object with correctly typed `v`, `id`, `type`, `ts`, `payload`, or `id` not a UUIDv4 | Discard without ack; bridge sends `notice(INVALID_ENVELOPE)` | 3.4, 3.12 |
| Duplicate envelope | `id` already in the processed set | Discard without reprocessing; re-ack | 3.8 |
| Unknown event type | `type` not in the catalogue | Ack and ignore | 3.9 |
| TLS certificate or key missing | `ssl.SSLContext` load at startup | Refuse to start, naming the item; no plain-HTTP listener | 22.2 |
| Bearer token missing or short at startup | Unset, empty, or < 32 characters | Refuse to start, naming the condition; no secret printed | 23.7 |
| Invalid token on a request | `BearerAuthMiddleware`, constant-time compare | HTTP 401 before any handler; WebSocket upgrade denied | 23.1, 23.2, 23.3 |
| Secrets file tracked by git | `git ls-files --error-unmatch <path>` exits 0 | Refuse to start | 23.7 |
| Langfuse unreachable or keys unset | Missing keys, SDK error, or no response within 10 s | `submit_langfuse_trace` returns null; event logged with `langfuse_trace_id` null; hook continues | 24.30 |
| MCP tool error | Tool returns `ToolError {code, message}` (message redacted) | PreTaskExec: exit 2 (fail closed). PostTaskExec: `safe()` records the error, later calls still run, gate FAILED | 24.17, 24.19, 24.22, 24.23 |
| Hook crash or timeout | Unexpected exception; hook killed by its timeout | `pre`: exit 2. `post`: FAILED with the exception class, or the pessimistic "gate in progress" FAILED written first (V-5) stays | 24.15, 24.21, 24.23 |
| Task absent from Tier_Registry | Registry lookup miss | Treated as Tier 2; warning naming the task ID | 24.13 |
| Tier_Registry missing or unparsable | `read_json` fails | PreTaskExec exit 2 naming the file | 24.14 |
| Gate_Status_File unparsable | Parse error (an absent file records no statuses) | PreTaskExec exit 2 naming the file | 24.14, 24.15 |
| Stage 0 contradiction | `run_stage0_consistency` returns `consistent: false` | Exit 2 printing the clause pair and Allen relations as a spec error; STAGE0_CONTRADICTION event with outcome CAUGHT_BUG | 24.16, 24.17 |
| Red-state stub check failure | A stub at `refs/capme/stubs/<task_id>` does not raise NotImplementedError | Exit 2 naming each failing stub | 24.18 |
| Harness tampering | SHA-256 mismatch, missing file, or extra file under the task's harness directory | Harness still runs for the log; `harness_tampered: true`, `passed: false`, gate FAILED, noted in stage 3 and 4 `notes` | 24.4, 24.23 |
| Out-of-scope Builder change | `scope.out_of_scope` over `base..head` (V-2, V-6) | FAILED regardless of other results; out-of-scope files listed first in hook output | 4.10, 24.24 |
| Mutation tool crash or zero mutants | Runner returns `ToolError`; `mutants_total == 0` | Gate FAILED; the temporary worktree is discarded, so no mutant reaches `src/` (V-3) | 24.23 |
| Vanilla agent failure or no runnable suite | No Pre_Fix_Snapshot, barrier view not buildable, zero collected tests, or budget spent with no suite | VANILLA_BASELINE summary event with comparison fields null and the reason in `notes`; gate status unchanged | 26.4, 26.7 |
| Arbiter result rejected or budget exhausted | Changed files do not match the resolution; agent error; budget spent without `resolve` | Status stays ARBITRATING and blocks later tasks; hook output asks the user to re-run `hook arbitrate <task_id>` | 24.27 |
| Incomplete Verification_Log tail | Last byte is not a newline (checked under the lock) | Append refused with `LOG_TAIL_INCOMPLETE`; file left untouched until the user repairs it | 25.2, 25.3, 25.12 |
| Schema-invalid event | `parse_event` validation error | `ToolError("SCHEMA")`; zero bytes written | 25.4 |
| Duplicate `event_id` | ID index lookup under the lock | `ToolError("DUPLICATE_EVENT_ID")`; zero bytes written | 25.5 |

**Safe-failure rule.** Every failure on a risk or truth path resolves to the safe outcome, never to a guess. A failed or slow risk classification gives HIGH_CRITICAL with `reversible` 0.0. A failed entailment or derivation gives SPECULATIVE_EXTRAPOLATION and removes the citation. Any doubt about a HITL_Proposal (gate error, timeout, wrong surface) leaves it deferred with no execution. Any doubt in the verification pipeline (tool error, crash, tampering, zero mutants, unreadable state file) gives a FAILED gate or a blocking exit 2. No failure path can clear CONFLICT_DETECTED (Req 11.16) or mark a task PASSED.

**User-visible reporting.** Clients learn of backend failures only through `notice` codes from component 3: `LLM_UNAVAILABLE`, `AUDIO_UNAVAILABLE`, `LEDGER_WRITE_FAILED`, `HITL_APPROVAL_REJECTED`, `HITL_ALREADY_DECIDED`, `CLASSIFIER_NOT_READY`, `PROTOCOL_VERSION_MISMATCH`, `INVALID_PAYLOAD`, and `INVALID_ENVELOPE`. CSP failures reach the user as the fixed SYSTEM_ERROR headlines. Startup refusals name the failing condition or item, never a secret value. All error text in logs, `notice` payloads, `ToolError` messages, Verification_Log events, and Langfuse traces passes through `redact` first (Req 23.8, 23.9).

## Testing Strategy

Two kinds of test work together. Example-based unit and integration tests, written by the Builder, check concrete scenarios, error paths, and wiring. Property-based tests in the locked harness, written by the Verifier_Compiler, check the Correctness Properties over generated inputs. Unit tests should not try to re-cover the input space the properties already cover. They focus on specific examples, integration points, and the error rows of the Error Handling table.

### Test layers

| Layer | Location | Written by | Gate use |
|---|---|---|---|
| Unit tests | `tests/unit/{python,desktop,android}` | Builder | Tier 1 gate (Req 24.26). The Tier 0 gate runs type checks and lint only (Req 24.25) |
| Locked property harness | `tests/properties/{python,desktop,android}/<task_id>/` | Verifier_Compiler | Tier 2 gate together with the hardened Mutation_Gate (Req 24.22, 24.23); `ui-layout` Tier 0 tasks also run the Property 21 viewport harness (Req 24.25) |
| Vanilla suites | `verification/vanilla/<task_id>/` | Vanilla_Baseline_Agent | Comparison only; never read by gate logic (Req 26.6, 26.7) |
| Jev eval sets | `verification/jev_eval/<question>.jsonl` | Maintained by hand; Arbiter_Agent label proposals go in `DISPUTE_RESOLUTION.md` and are applied by hand, because its write allow-list excludes `verification/` | Classifier readiness and degradation (Req 21.21–21.24) |
| Integration tests | `tests/unit/python/integration` (marked `integration`) | Builder | Run with the Tier 1 unit-test step |

### Property-based testing configuration

| Library | Language | Configuration |
|---|---|---|
| Hypothesis (version pinned) | Python | `max_examples=200`; 1000 for Properties 9–13, 23–27, and 44 (risk, conflict, and redaction paths). Gate profile `capme-gate` sets `derandomize=True` and `database=None`, and the gate also passes `--hypothesis-seed=seed_for(task_id, attempt)`; an explicit seed overrides `derandomize` ([Hypothesis API reference](https://hypothesis.readthedocs.io/en/latest/reference/api.html)), so the seed recorded in the event `notes` replays the run. `deadline=None`, which the `tev1` tests need because classifier calls exceed the default 200 ms deadline |
| fast-check | TypeScript | `numRuns: 200` through `checkProperty` in `_telemetry.ts`, with the gate seed |
| Kotest property | Kotlin | `iterations = 200` through `capmeCheck` in `CapmeProp.kt`, with the gate seed |

- Each Correctness Property is implemented by exactly one property-based test per language it names. Properties 18–22 and 50 have a TypeScript and a Kotlin test.
- Each test carries the tag comment `# Feature: capme-engine, Property N: <name>` (`//` in TypeScript and Kotlin).
- The libraries are used as provided. No property-testing framework is written from scratch.
- Property 22 and the client compiler unit tests share JSON fixtures in `tests/unit/fixtures/render/`, each holding `input` and `expected_plan`.

### Classifier testing rule

| Mode | Properties and tests | How |
|---|---|---|
| `tev1` (real model) | Property 32 (checked with task 30.1, which produces its evaluation set, not with the task 19.2 harness); Jev-behaviour integration tests (warm-up and readiness, response mapping against live answers, the eval runner) | `OllamaJevClient` against local Ollama. A session-scoped fixture warms `tev1` once, before the first classifier test. No mocks or recorded responses (Req 24.34) |
| Injected through `JevClient` | Properties 13, 14, 23, 24, 25, 31, 34, 35, 42, 43 | A `JevClient` test double returns generated answers, errors, timeouts, and the not-ready state (Req 24.35) |
| None | Every other property | No classifier involved |

Prerequisite for `tev1` tests: Ollama 0.35 or later running at `OLLAMA_HOST`, with `ollama pull tev1` done. If Ollama is unreachable or `tev1` is missing, a `tev1` test fails with outcome ERROR and the gate is FAILED. The locked conftest turns any skip of a `tev1` test into a failure. The Vanilla_Baseline_Agent follows the same rule (Req 26.19).

### Mutation testing

| Language | Tool |
|---|---|
| Python | mutmut 2.5.x (pinned; patch-file scoping) |
| TypeScript | StrykerJS with the vitest runner |
| Kotlin | PIT through `pl.droidsonroids.pitest` |

- Scope: changed lines of `base..head` under `src/`, applied by one normaliser for all three tools (V-4). Runs happen in a temporary worktree (V-3).
- Tier 2 threshold: hardened kill rate ≥ 0.85 (Req 24.23).
- Zero counted mutants, or a tool crash, gives FAILED (Req 24.23).
- The vanilla arm runs the same tools on the same diff and records `vanilla_mutation_kill_rate` for comparison only (Req 26.9).

### Tier assignment

tasks.md carries the tier on each task as a `_Tier: N_` line. `python -m capme_verification.tiers sync` generates the Tier_Registry from it, so tasks.md is the only place a tier is set.

| Component | Tier |
|---|---|
| CSP validator, CSP stream scanner | 2 |
| Wire_Protocol journal and deduplication | 2 |
| Allen_Verifier; Belnap_Verifier and claim derivation | 2 |
| Graph_Pruner, Viewport_Verifier (both ports) | 2 |
| Mutation_Risk_Gate, Double_Confirmation_Dialogue | 2 |
| Continuity_Ledger | 2 |
| Voice_Intent_Resolver dispatch | 2 |
| Feedback_Router epistemic firewall; L5 calibration label filter | 2 |
| Affect combination (backend); privacy perimeter (phone) | 2 |
| Redaction; Verification_Log writer; gate logic; Showcase_Report generator | 2 (the first three are checked in the bootstrap self-verification task) |
| REST handlers, configuration loading, Jev client response mapping | 1 |
| PersonalKnowledgeModel sync, Langfuse client | 1 |
| Desktop_Client and Android_App WebSocket clients | 1 |
| UI components, styles, static assets, docs | 0 (tasks tagged `ui-layout` also run the Rectangle Algebra viewport properties) |

### Integration and end-to-end tests

| Test | Setup | Checks | Req. |
|---|---|---|---|
| Kinetic turn end to end | Scripted fake LLM_Provider replaying CSP stream fixtures (valid, malformed, version-mismatched, slow); real `tev1` | Draft earcon before validation; `say(bluf_headline, key=message_id)`; retries and SYSTEM_ERROR; voice intent dispatch | 2.6–2.11, 4.1, 15.1–15.7 |
| HIGH_CRITICAL desk approval | Playwright against the Desktop_Client and a test backend | Kinetic deferral, desk hydration order, confirm enabled only after 2 s, a single execution, VOICE and TAP approvals rejected | 13.8–13.10, 14.15, 22.6, 22.7 |
| Android instrumentation | Device or emulator test under `tests/unit/android` | Earcon first-sample time and durations; outbound `mode.state` frames contain only the allowed keys | 9.1, 9.8, 9.9, 16.4, 16.6 |
| WS reconnect and replay | Fault-injecting proxy that drops, delays, duplicates, and cuts connections | Journal replay order, re-acks, no double processing, Desktop_Client reconnect interval | 3.4–3.8, 22.4 |

Latency checks (Req 2.6, 7.12, 8.10, 15.15) run as benchmark tests on the reference hardware of component 17. They are not property tests.

### How results feed the Showcase_Report

- Every gate run logs its events through `log_oracle_event`: stage 0, stage 3 per oracle, stage 4 for the Mutation_Gate, and stage 6 for arbitration.
- Each Tier 2 task gets one VANILLA_BASELINE summary event per attempt (Req 25.10).
- Each Jev evaluation run adds one JEV_EVAL event per question (Req 21.24).
- After the last task, `fetch-costs` refreshes the Langfuse cost snapshot. `generate_showcase_report` then writes `verification/log/summary_report.md` from the Verification_Log and that snapshot alone (Req 26.11, 26.17).
