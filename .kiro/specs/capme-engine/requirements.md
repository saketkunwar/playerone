# Requirements Document

## Introduction

CAPME (Context-Adaptive Presentation & Modality Engine) is a presentation and reasoning layer built on top of the existing **Bhasmasur** voice bridge project. Bhasmasur provides the complete communication substrate: a full-duplex WebRTC voice pipeline (Pipecat + SmallWebRTC), an Android client (Kotlin, MVVM), a FastAPI bridge backend with task/decision/approval systems, and a wire protocol over WebSocket. CAPME does not replace any of these; it extends them.

CAPME adds the following capabilities on top of Bhasmasur's foundation:

- **Canonical Semantic Payload (CSP)**: a structured JSON schema that replaces Markdown prose as the LLM output format. Bhasmasur's `SentenceChunker` and `HeuristicSummarizer` are superseded by CSP fields for CAPME-originated responses.
- **Presentation Compiler**: a deterministic 6-cell (mode × device) renderer. Mode 1 routes voice output through Bhasmasur's existing `SpeechQueue`. Modes 2 and 3 introduce new visual components.
- **Jev System One Decision Layer**: calibrated discriminative models that replace Bhasmasur's `classify_risk()` regex for CAPME proposals and augment the existing `is_stop_phrase()` / `is_digest_request()` intent matchers.
- **Formal Algebraic Verifiers**: Allen Interval Algebra, RCC8, Rectangle Algebra, Belnap FOUR, and Bottleneck Semiring checkers that run over CSP fields before emission.
- **4-Tier Memory**: Bhasmasur's SQLite (`bridge.db`) becomes L3 (extended with new tables). CAPME adds L1 (Edge RAM session state), L2 (Local Persistent JSON), and L4 (Backend Semantic store).
- **Self-Evolving Feedback Architecture**: L1–L5 learning layers that update Jev models from operator feedback over time.

The Android earcon engine (new subsystem) and `csp.ready` / `earcon.cue` wire protocol events are the only entirely new components in Bhasmasur's Android client and wire contract respectively.

---

## Glossary

- **CAPME**: Context-Adaptive Presentation & Modality Engine — the system specified in this document.
- **Bhasmasur**: The existing voice bridge project that provides CAPME's communication substrate: WebRTC voice pipeline, Android client, task/decision system, and wire protocol.
- **CSP**: Canonical Semantic Payload — the structured JSON object emitted by the LLM for every CAPME response, containing all fields needed by the Presentation_Compiler.
- **Presentation_Compiler**: The deterministic CAPME component that maps a CSP and a (mode, device) pair to rendered output — voice utterance, visual card, or both.
- **Jev_Core**: The backend calibrated discriminative model ensemble responsible for risk classification (`proposal_risk_tier`) and reversibility estimation (`proposal_is_reversible`).
- **Jev_Edge_Local**: The on-device calibrated model responsible for `kinetic_voice_intent` classification during Mode 1 voice interaction.
- **Voice_FSM**: The finite state machine governing Mode 1 voice turn-taking, barge-in, and intent routing. Operates on top of Bhasmasur's `SpeechQueue` and `VoiceCallService`.
- **Deterministic_Gate**: The CAPME component that enforces HITL approval decisions by consulting Jev_Core risk tiers and routing to Bhasmasur's approval system.
- **SpeechQueue**: Bhasmasur's transport-agnostic utterance queue (in `bridge/speech.py`) that manages gap detection (0.6 s default), barge-in interruption, and TTS delivery. CAPME's Mode 1 voice output routes through this component.
- **DoubleYesDialogue**: Bhasmasur's approval system (in `bridge/approvals.py`) that requires two verbal confirmations for medium/high-risk tool calls. CAPME's HITL proposals integrate with this system.
- **SmallWebRTC**: The lightweight WebRTC transport used by Bhasmasur's Pipecat pipeline for full-duplex voice between the Android client and the bridge backend.
- **Earcon**: A short non-speech audio signal that encodes epistemic state (verified, inferred, conflict, HITL prompt) using synthesised tones, without consuming verbal or visual bandwidth.
- **Earcon_Engine**: The Android-side subsystem that synthesises earcon waveforms locally using `android.media.AudioTrack`.
- **Wire_Protocol**: The WebSocket envelope contract defined in `contract/models.py` that governs all backend→app and app→backend message types.
- **Memory_Tier**: One of four addressable storage layers: L1 (Edge RAM), L2 (Local Persistent), L3 (Bhasmasur SQLite, extended), L4 (Backend Semantic).
- **PersonalKnowledgeModel**: The L2 JSON structure that stores operator preferences, salience priors, and adaptation parameters, updated via the self-evolving feedback architecture.
- **ProvenanceSpan**: A bi-temporal record (valid time × transaction time) stored in L4 that tracks the origin and lifecycle of each CSP field value.
- **HITL**: Human-In-The-Loop — an approval gate requiring explicit operator confirmation before execution of a high-risk proposal.
- **MODE_1_KINETIC**: Voice-primary interaction mode. Output delivered through Bhasmasur's `SpeechQueue` and earcons.
- **MODE_2_VISUAL**: Screen-primary interaction mode. Output delivered through visual topology cards; earcons supplemental.
- **MODE_3_AMBIENT**: Peripheral display mode. Output delivered as minimal summary overlays; earcons for state changes.
- **Allen_Verifier**: The formal verifier implementing Allen Interval Algebra to detect temporal contradictions within CSP fields.
- **RCC8_Verifier**: The formal verifier implementing Region Connection Calculus 8 to detect spatial contradictions within CSP fields.
- **Belnap_Verifier**: The formal verifier implementing the Belnap FOUR-valued logic to detect epistemic contradictions (True, False, Both, Neither) within CSP fields.
- **Bottleneck_Semiring**: The algebraic structure used by CAPME's path-finding verifier to compute the highest-reliability path through a reasoning graph.
- **PINNED_UNRESOLVED**: The Bhasmasur task state assigned to items that require desk follow-up. CAPME's `PIN_FOR_DESK` command creates tasks in this state.
- **Continuity_Ledger**: The `capme_continuity_ledger` table in `bridge.db` (L3) that records CAPME-originated pinned items alongside the existing Bhasmasur task list.
- **Langfuse**: Open-source LLM observability platform used to trace Pass 1, Pass 2, and Arbiter LLM calls — capturing prompt, completion, token cost, and latency per stage.
- **Verification_Log**: The append-only `verification/log/verification_log.jsonl` file that records every oracle event, stage timing, Hypothesis telemetry, and mutation kill rate for the hardened pipeline. Local, offline-capable, single source of truth for the showcase report.
- **PostTaskExec_Hook**: A Kiro IDE hook (`.kiro/hooks/*.json`) that fires automatically when a spec task is marked completed, triggering the verification pipeline, log flush, and Langfuse trace submission.
- **Hypothesis_Telemetry**: Per-oracle execution metadata captured via Hypothesis `settings` and event hooks: number of examples tried, number of shrink steps to minimal counterexample, wall-clock time to first failure, and the fully-shrunk falsifying input.
- **Vanilla_Shadow**: A shadow execution of the same task wave without the locked harness or formal oracles, used to demonstrate what vanilla SDD would have missed. The delta between shadow results and hardened results is the core evidence in the showcase report.
- **Showcase_Report**: The `verification/log/summary_report.md` generated by `generate_report.py` after all tasks complete — a structured document proving the hardened pipeline's value with per-oracle stats, stage timing, Langfuse cost data, and vanilla shadow delta.
- **Verification_MCP**: The `capme-verification` MCP server that exposes the hardened pipeline as callable tools. The `PostTaskExec_Hook` invokes it; any future project can register it to get the same pipeline without rebuilding the infrastructure.
- **MCP_Tool**: A named, schema-validated function exposed by the Verification_MCP server and callable by the Kiro agent and PostTaskExec hooks via the MCP stdio protocol.
- **Arbiter_Agent**: The independent Kiro sub-agent that wakes after 3 consecutive builder failures, has write access to `tests/` and `DISPUTE_RESOLUTION.md` but never to `src/`, and adjudicates whether the failure is caused by a flawed test oracle or a genuine implementation bug.
- **Information_Barrier**: The enforced permission boundary between the Verifier compiler (writes `tests/properties/`, then read-only) and the Builder agent (writes `src/` only). Neither agent sees the other's output during its own write phase.

---

## Requirements

### Requirement 1: Canonical Semantic Payload Schema

**User Story:** As a developer, I want the LLM to emit a structured CSP JSON object instead of Markdown prose, so that the Presentation_Compiler can render output deterministically across all modes and devices.

#### Acceptance Criteria

1. THE CSP SHALL contain a `spoken_projection` object with `bluf_headline` (string, ≤ 220 characters) and `detail_utterance` (string, ≤ 4000 characters).
2. THE CSP SHALL contain an `epistemic_summary` object with `confidence_tier` (`VERIFIED` | `INFERRED` | `CONFLICTED` | `UNKNOWN`) and `earcon_cue` (`CHIME_VERIFIED` | `TONE_INFERRED` | `ALERT_CONFLICT` | `PROMPT_HITL`).
3. IF no structured visual component is active in the current response, THEN THE CSP SHALL omit the `visual_topology` field; IF a structured visual component is active, THEN THE CSP SHALL include a `visual_topology` object with a `component_type` field set to one of the supported component type values defined in the CSP schema.
4. WHEN a tool call is classified at `proposal_risk_tier` `HIGH_CRITICAL` or `MEDIUM`, THE CSP SHALL contain a `hitl_proposal` object including `proposal_risk_tier` (`HIGH_CRITICAL` | `MEDIUM` | `LOW`) and `proposal_is_reversible` (float in range 0.0–1.0 inclusive).
5. THE CSP SHALL contain a `message_id` field (UUID v4) that is unique per response and used as the deduplication key across all delivery channels.
6. WHEN the LLM output does not conform to the CSP schema, THE Presentation_Compiler SHALL reject the payload and emit a `CONFLICTED` epistemic state with a system-generated fallback `bluf_headline` of "Response schema error — please retry."
7. WHEN the LLM output is not parseable as JSON, THE Presentation_Compiler SHALL reject the payload and emit a `CONFLICTED` epistemic state with a system-generated fallback `bluf_headline` of "Response parse error — please retry."
8. THE CSP SHALL contain a `csp_version` field set to a valid semantic version string.
9. IF the `csp_version` field of a received CSP payload does not satisfy the Presentation_Compiler's supported major version (exact major version match required, minor version must be ≥ the compiler's minimum supported minor version), THEN THE Presentation_Compiler SHALL reject the payload and emit an error message indicating a version mismatch.

---

### Requirement 2: Presentation Compiler — 6-Cell Rendering Matrix

**User Story:** As a developer, I want the Presentation_Compiler to deterministically select a rendering strategy based on the active mode and device class, so that output is always appropriate for the operator's current context.

#### Acceptance Criteria

1. THE Presentation_Compiler SHALL implement a 6-cell matrix: three modes (MODE_1_KINETIC, MODE_2_VISUAL, MODE_3_AMBIENT) × two device classes (MOBILE, DESKTOP).
2. WHEN processing a CSP in MODE_1_KINETIC, THE Presentation_Compiler SHALL route `spoken_projection.bluf_headline` to Bhasmasur's `SpeechQueue.say()` and set `earcon_cue` as the audio signal.
3. WHEN processing a CSP in MODE_2_VISUAL, THE Presentation_Compiler SHALL render the `visual_topology` component to the display and play the earcon as a supplemental signal.
4. WHEN processing a CSP in MODE_3_AMBIENT, THE Presentation_Compiler SHALL render a minimal summary overlay derived from `spoken_projection.bluf_headline` and trigger the earcon.
5. THE Presentation_Compiler SHALL emit its selected rendering cell identifier in every outbound `csp.ready` WebSocket event for observability.
6. WHEN the active mode changes while a CSP is in-flight, THE Presentation_Compiler SHALL complete rendering using the mode that was active at CSP receipt time.

---

### Requirement 3: Bhasmasur Voice Pipeline Integration

**User Story:** As an operator in Mode 1 (Kinetic), I want the CAPME voice layer to route `spoken_projection.bluf_headline` through the existing Bhasmasur SpeechQueue, so that the proven gap-detection, barge-in interruption, and TTS infrastructure is reused without duplication.

#### Acceptance Criteria

1. WHEN the Presentation_Compiler processes a CSP in MODE_1_KINETIC and `spoken_projection.bluf_headline` is a non-empty string, THE Presentation_Compiler SHALL pass `bluf_headline` to Bhasmasur's `SpeechQueue.say()` with the CSP `message_id` as the deduplication key.
2. WHEN the Presentation_Compiler processes a CSP in MODE_1_KINETIC and `spoken_projection.bluf_headline` is absent or empty, THE Presentation_Compiler SHALL not invoke `SpeechQueue.say()` for that CSP and SHALL instead emit a `UNKNOWN` epistemic state via the earcon channel only.
3. THE Presentation_Compiler SHALL not invoke Bhasmasur's `HeuristicSummarizer.summarize()` for any CAPME-originated response; for CAPME responses, `SpeechQueue.say()` SHALL receive `bluf_headline` directly from the CSP without passing through the summarizer stage.
4. WHEN `SentenceChunker` detects a code fence during streaming and a `visual_topology` field is present in the in-progress CSP, THE Presentation_Compiler SHALL substitute the code content with the phrase "the details are on your {component_type}" where `{component_type}` is the `visual_topology.component_type` value.
5. WHEN `SentenceChunker` detects a code fence during streaming and no `visual_topology` field is present in the in-progress CSP, THE Presentation_Compiler SHALL retain the existing Bhasmasur behaviour of substituting "The details are on your screen."
6. THE Presentation_Compiler SHALL not modify the configured values or callable interfaces of `is_stop_phrase()`, `is_digest_request()`, `THINKING_DELAY_S`, `ECHO_WINDOW_S`, or the 30-second engaged window constant in the Bhasmasur bridge.
7. WHEN Jev_Edge_Local returns `kinetic_voice_intent` with probability below 0.80, THE Voice_FSM SHALL sequentially evaluate the transcript using `is_stop_phrase()`, then `is_digest_request()`, and SHALL only prompt for clarification if neither matcher returns a positive result.

---

### Requirement 4: HITL Proposal Integration with Bhasmasur Approval System

**User Story:** As an operator, I want CAPME's risk-tiered HITL proposals to integrate with Bhasmasur's existing `DoubleYesDialogue` approval flow, so that voice safety gates work consistently across both CAPME and non-CAPME tool calls.

#### Acceptance Criteria

1. WHEN Jev_Core assigns `proposal_risk_tier = HIGH_CRITICAL`, THE Deterministic_Gate SHALL create a Bhasmasur `ApprovalRequest` with `risk = "high"` and SHALL set the task state to `PINNED_UNRESOLVED` via the existing task system.
2. WHEN Jev_Core assigns `proposal_risk_tier = MEDIUM` or `proposal_risk_tier = LOW`, THE Deterministic_Gate SHALL route to Bhasmasur's `DoubleYesDialogue` with `double = (risk == "medium")`.
3. IF the inbound payload is a CAPME `hitl_proposal`, THEN THE Deterministic_Gate SHALL determine the `risk` value without invoking `classify_risk()`, such that `classify_risk()` produces no output that affects the routing decision for that payload.
4. IF the inbound payload is a non-CAPME OpenCode tool permission request, THEN THE Deterministic_Gate SHALL invoke `classify_risk()` to determine the `risk` value and SHALL NOT apply CAPME risk-tier routing to that payload.
5. WHEN `proposal_is_reversible` probability from Jev_Core is below 0.95 and `proposal_risk_tier` is `MEDIUM` or `LOW`, THE Deterministic_Gate SHALL escalate the `risk` value to `"medium"` if the current tier is `LOW`, or retain `"medium"` if the current tier is already `MEDIUM`, before passing to `DoubleYesDialogue`.
6. IF Bhasmasur's `DoubleYesDialogue` returns a rejection for a CAPME `hitl_proposal`, THEN THE Deterministic_Gate SHALL cancel the proposed tool call and SHALL NOT set the task state to `PINNED_UNRESOLVED`.

---

### Requirement 5: Wire Protocol Extension for CSP Events

**User Story:** As an operator, I want the Bhasmasur WebSocket protocol to carry CAPME-specific events, so that the Android app can receive earcon cues and CSP readiness signals without requiring a separate connection.

#### Acceptance Criteria

1. THE Wire_Protocol SHALL add a `csp.ready` backend→app event type carrying `{message_id, epistemic_summary, earcon_cue}` to the existing contract in `contract/models.py`.
2. THE Wire_Protocol SHALL add an `earcon.cue` backend→app event type carrying `{cue: "CHIME_VERIFIED" | "TONE_INFERRED" | "ALERT_CONFLICT" | "PROMPT_HITL"}` for cases where the earcon must fire independently of a full CSP delivery.
3. THE Wire_Protocol SHALL preserve full backward compatibility with all existing Bhasmasur contract types; the new event types SHALL be silently ignored by clients that do not recognise them.
4. THE Android_App SHALL deduplicate `csp.ready` events by `message_id` using the existing envelope `id`-based deduplication mechanism in `VoiceBridgeWebSocket.kt`.

---

### Requirement 6: Android Earcon Engine

**User Story:** As an operator in Mode 1 or Mode 2, I want the Android app to synthesise non-speech audio earcons using the Android AudioTrack API, so that epistemic state signals reach me without consuming visual or verbal bandwidth.

#### Acceptance Criteria

1. THE Android_App SHALL synthesise earcons using `android.media.AudioTrack` with 32-bit PCM float samples at 44100 Hz, generated locally without any network round-trip.
2. WHEN the Android_App receives a `csp.ready` event with `earcon_cue = "CHIME_VERIFIED"`, THE Android_App SHALL synthesise and play two sine-wave tones at 523 Hz and 659 Hz sounding simultaneously for 160 ms.
3. WHEN the Android_App receives a `csp.ready` event with `earcon_cue = "TONE_INFERRED"`, THE Android_App SHALL synthesise and play a triangle wave at 330 Hz for 220 ms.
4. WHEN the Android_App receives a `csp.ready` event with `earcon_cue = "ALERT_CONFLICT"`, THE Android_App SHALL synthesise and play two 120 ms pulses of a dissonant tritone at 440 Hz and 622 Hz sounding simultaneously, separated by a 60 ms silence, for a total duration of 300 ms.
5. WHEN the Android_App receives a `csp.ready` event with `earcon_cue = "PROMPT_HITL"`, THE Android_App SHALL synthesise and play three sequential sine-wave tones at 523 Hz, 659 Hz, and 784 Hz, each of approximately 93 ms duration, for a total duration of 280 ms.
6. IF `VoiceCallService.voiceState.isSpeakerOn` is false, THEN THE Android_App SHALL route earcon audio output to the earpiece.
7. IF `VoiceCallService.voiceState.isSpeakerOn` is true, THEN THE Android_App SHALL route earcon audio output to the speaker.
8. IF `LiveVoiceState.isMuted` is true or `device.do_not_disturb` is active, THEN THE Android_App SHALL discard any pending earcon synthesis without playing or queuing it.

---

### Requirement 7: L3 Memory Extension (Bhasmasur SQLite)

**User Story:** As a system, I want the Bhasmasur SQLite database to be extended with CAPME-specific tables, so that continuity ledger entries, provenance spans, and salience priors share the existing transactional store without introducing a separate database at L3.

#### Acceptance Criteria

1. THE Memory_Tier L3 SHALL add a `capme_continuity_ledger` table to `bridge.db` with columns: `entry_id`, `task_id`, `bluf_headline`, `csp_ref`, `voice_note_transcript`, `status` (`PINNED_UNRESOLVED` | `RESOLVED` | `SUPERSEDED`), `created_at`, `resolved_at`.
2. THE Memory_Tier L3 SHALL map existing Bhasmasur `PINNED_UNRESOLVED` tasks to `capme_continuity_ledger` entries so that `PIN_FOR_DESK` commands from Mode 1 sessions appear in both the task list and the continuity ledger.
3. THE Memory_Tier L4 SHALL store `capme_salience_priors` and bi-temporal `ProvenanceSpan` records in a separate backend semantic store, not in `bridge.db`, to maintain the L3/L4 tier boundary.
4. THE Memory_Tier L2 SHALL store the `PersonalKnowledgeModel` as a JSON file in the local persistent store alongside `bridge.db`'s device state, with a schema compatible with the exponential forgetting curves defined in the CAPME specification.

---

### Requirement 8: Jev System One — Core Backend Classifier

**User Story:** As a developer, I want a calibrated discriminative model ensemble running in the bridge backend, so that CAPME proposals receive accurate risk and reversibility estimates that replace Bhasmasur's regex-based `classify_risk()` for all CAPME traffic.

#### Acceptance Criteria

1. WHEN a `hitl_proposal` field is present in the CSP, THE Jev_Core SHALL assign `proposal_risk_tier` as one of `HIGH_CRITICAL`, `MEDIUM`, or `LOW` with a calibrated probability score.
2. WHEN a `hitl_proposal` field is present in the CSP, THE Jev_Core SHALL assign `proposal_is_reversible` as a probability float in the range [0.0, 1.0].
3. THE Jev_Core SHALL return both estimates within 150 ms of receiving the CSP payload, measured from payload receipt to Deterministic_Gate notification.
4. IF Jev_Core is unavailable, THEN THE Deterministic_Gate SHALL default to `HIGH_CRITICAL` risk and `proposal_is_reversible = 0.0` as a safe-fail posture.
5. THE Jev_Core SHALL log every classification decision with `message_id`, input features, predicted tier, and calibration confidence to the L4 semantic store for offline audit and retraining.

---

### Requirement 9: Jev System One — Edge-Local Voice Intent Classifier

**User Story:** As an operator in Mode 1, I want a lightweight on-device voice intent classifier to run before Bhasmasur's regex matchers, so that common voice commands are resolved faster and with higher accuracy while preserving full fallback behaviour.

#### Acceptance Criteria

1. THE Jev_Edge_Local model SHALL run entirely on the Android device without any network call, with inference latency below 40 ms per utterance on a mid-range Android device (Snapdragon 778G class or equivalent).
2. WHEN Jev_Edge_Local returns `kinetic_voice_intent` with probability at or above 0.80, THE Voice_FSM SHALL act on the classified intent without invoking Bhasmasur's `is_stop_phrase()` or `is_digest_request()` matchers.
3. WHEN Jev_Edge_Local returns `kinetic_voice_intent` with probability below 0.80, THE Voice_FSM SHALL fall through to Bhasmasur's existing `is_stop_phrase()` and `is_digest_request()` matchers before prompting for clarification.
4. THE Voice_FSM SHALL use Bhasmasur's existing Whisper/VAD ASR pipeline as its speech-to-text source; Jev_Edge_Local operates on the transcribed text output of the ASR pipeline, not on raw audio.
5. IF Jev_Edge_Local model fails to load or throws an exception, THEN THE Voice_FSM SHALL disable the Jev_Edge_Local path and route all utterances directly to Bhasmasur's existing matchers.
6. THE Jev_Edge_Local model SHALL be updatable via an over-the-air model bundle without requiring an Android app update.

---

### Requirement 10: HIGH_CRITICAL Safety Gate with DoubleYesDialogue

**User Story:** As an operator, I want all HIGH_CRITICAL proposals to require explicit double verbal confirmation through Bhasmasur's DoubleYesDialogue, so that destructive or irreversible actions cannot be executed by a single accidental voice command.

#### Acceptance Criteria

1. WHEN `proposal_risk_tier = HIGH_CRITICAL`, THE Deterministic_Gate SHALL invoke Bhasmasur's `DoubleYesDialogue` with `double = true` before permitting any tool execution, and the 60-second confirmation window SHALL begin at the moment of invocation.
2. IF the operator does not provide affirmative confirmation within 60 seconds of `DoubleYesDialogue` invocation for a `HIGH_CRITICAL` proposal, THEN THE Deterministic_Gate SHALL cancel the proposal, set its task state to `PINNED_UNRESOLVED`, and record the timeout in the `capme_continuity_ledger` with `status = TIMEOUT_UNRESOLVED`.
3. WHILE `DoubleYesDialogue` is active for a `HIGH_CRITICAL` proposal, THE Deterministic_Gate SHALL block all tool execution for that proposal, and SHALL terminate the block only when `DoubleYesDialogue` returns an affirmative result, a declination is recorded, or the 60-second timeout elapses.
4. WHEN an operator declines a HIGH_CRITICAL proposal via `DoubleYesDialogue`, THE Deterministic_Gate SHALL record the declination in the `capme_continuity_ledger` with `status = SUPERSEDED`.
5. IF a HIGH_CRITICAL proposal involves a `proposal_is_reversible` probability above 0.95 (Jev_Core override), THEN THE Deterministic_Gate SHALL still require double confirmation and SHALL record the override decision in the `capme_continuity_ledger` with `status = OVERRIDE_LOGGED` and the evaluated `proposal_is_reversible` probability value.
6. IF `DoubleYesDialogue` is unavailable when invoked for a `HIGH_CRITICAL` proposal, THEN THE Deterministic_Gate SHALL treat the proposal as unconfirmed, set its task state to `PINNED_UNRESOLVED`, and record the failure in the `capme_continuity_ledger` with `status = GATE_UNAVAILABLE`.

---

### Requirement 11: Formal Algebraic Verifiers

**User Story:** As a developer, I want CAPME to apply formal algebraic verifiers over CSP fields before emission, so that temporal, spatial, and epistemic contradictions are detected and surfaced rather than silently propagated.

#### Acceptance Criteria

1. THE Allen_Verifier SHALL check all temporal interval pairs in a CSP for consistency using Allen's 13 base relations and SHALL set `confidence_tier = CONFLICTED` on contradiction detection.
2. THE RCC8_Verifier SHALL check all spatial region pairs in a CSP for consistency using the 8 RCC base relations and SHALL set `confidence_tier = CONFLICTED` on contradiction detection.
3. THE Belnap_Verifier SHALL evaluate all boolean-valued CSP fields under the Belnap FOUR-valued logic (True, False, Both, Neither) and SHALL set `confidence_tier = CONFLICTED` when any field evaluates to `Both` or `Neither`.
4. THE Bottleneck_Semiring verifier SHALL compute the maximum-reliability path through the CSP reasoning graph and SHALL include the path reliability score in `epistemic_summary`.
5. WHEN any verifier reports a contradiction, THE Presentation_Compiler SHALL include the verifier identity and contradiction description in the `epistemic_summary` before emitting the CSP.
6. THE formal verifiers SHALL complete all checks within 50 ms of receiving a CSP payload, measured from payload receipt to verification result emission.

---

### Requirement 12: 4-Tier Memory Architecture

**User Story:** As a developer, I want CAPME to maintain four addressable memory tiers with distinct persistence and latency characteristics, so that the right data is available at the right tier without forcing a round-trip to a remote store for low-latency voice interactions.

#### Acceptance Criteria

1. THE Memory_Tier L1 (Edge RAM) SHALL store the active session's `AffectEstimate`, current mode, and `kinetic_voice_intent` history in the Android app's in-memory `_voiceState` MutableStateFlow; data SHALL not survive process restart.
2. THE Memory_Tier L2 (Local Persistent) SHALL store the `PersonalKnowledgeModel` as a versioned JSON file on the Android device's local storage, surviving app restart and device reboot.
3. THE Memory_Tier L3 (Bhasmasur SQLite, Extended) SHALL use Bhasmasur's existing `bridge.db` SQLite store, extended with the `capme_continuity_ledger` table as specified in Requirement 7; THE Memory_Tier L3 is not a new database — it is the existing Bhasmasur database with additional schema.
4. THE Memory_Tier L4 (Backend Semantic) SHALL be a separate semantic store on the bridge backend, distinct from `bridge.db`, holding `ProvenanceSpan` records, `capme_salience_priors`, and Jev_Core training telemetry.
5. WHEN data is promoted from L1 to L2, THE Memory_Tier SHALL apply the exponential forgetting curve defined in the CAPME specification to update salience scores before persisting.
6. WHEN data is promoted from L2 to L3, THE Memory_Tier SHALL create a `capme_continuity_ledger` entry if the data corresponds to a `PINNED_UNRESOLVED` item.

---

### Requirement 13: Self-Evolving Feedback Architecture

**User Story:** As a developer, I want CAPME to collect structured feedback from operator interactions and use it to update Jev_Core and Jev_Edge_Local models over time, so that classification accuracy improves with use without requiring full retraining from scratch.

#### Acceptance Criteria

1. THE Self_Evolution_Layer SHALL record operator confirmations, declinations, and corrections from `DoubleYesDialogue` outcomes as labelled training examples in L4.
2. WHEN 500 new labelled examples have accumulated in L4 since the last Jev_Core update, THE Self_Evolution_Layer SHALL trigger an incremental fine-tuning run for Jev_Core.
3. THE Self_Evolution_Layer SHALL package updated Jev_Edge_Local model weights as an over-the-air bundle and SHALL deliver the bundle to the Android app via the existing Bhasmasur Hub WebSocket connection.
4. THE Android_App SHALL apply an updated Jev_Edge_Local model bundle atomically; the previous model SHALL remain active until the new bundle passes a local sanity check (inference on 10 stored test utterances within expected latency bounds).
5. IF an updated Jev_Edge_Local bundle fails the sanity check, THEN THE Android_App SHALL reject the bundle, retain the previous model, and SHALL notify the bridge backend via a `control` message with `event = "model_update_rejected"`.
6. THE Self_Evolution_Layer SHALL maintain at least 3 previous model versions in L4 to support rollback on operator request.

---

### Requirement 14: Mode Switching and Context Detection

**User Story:** As an operator, I want CAPME to automatically detect the appropriate interaction mode based on device state and activity, so that I do not need to manually switch between Kinetic, Visual, and Ambient modes during a working session.

#### Acceptance Criteria

1. THE Mode_Detector SHALL evaluate device state signals from Bhasmasur's `device.state` message including `is_driving`, `screen_on`, and `headset_connected` to determine the appropriate mode.
2. WHEN `device.state.is_driving = true` or `device.state.screen_on = false`, THE Mode_Detector SHALL select MODE_1_KINETIC.
3. WHEN `device.state.screen_on = true` and `device.state.is_driving = false`, THE Mode_Detector SHALL select MODE_2_VISUAL as the default.
4. WHERE ambient display hardware is detected, THE Mode_Detector SHALL offer MODE_3_AMBIENT as an alternative to MODE_2_VISUAL.
5. WHEN the mode changes, THE Mode_Detector SHALL emit a `device.state` update via the existing Bhasmasur wire protocol to notify the bridge backend within 500 ms of the triggering state change.
6. THE Mode_Detector SHALL not switch modes more than once per 10-second window to prevent oscillation during transient state changes.

---

### Requirement 15: CSP Injection into OpenCode LLM Pipeline

**User Story:** As a developer, I want the bridge backend to inject a CSP system prompt into the OpenCode agent context, so that the LLM produces CSP-compliant JSON output for all CAPME sessions without requiring a separate inference endpoint.

#### Acceptance Criteria

1. THE Bridge_Backend SHALL inject the CSP system prompt into the OpenCode agent context at session initialisation for all sessions where CAPME mode is active.
2. THE Bridge_Backend SHALL validate every OpenCode output against the CSP JSON schema before passing it to the Presentation_Compiler; invalid outputs SHALL be rejected and retried up to 2 times.
3. WHEN a CSP-valid response is not produced within 2 retries, THE Bridge_Backend SHALL emit a fallback CSP with `confidence_tier = UNKNOWN`, a system-generated `bluf_headline`, and no `hitl_proposal`.
4. THE Bridge_Backend SHALL toggle CSP mode per session via a `control` message with `event = "capme_enable"` or `event = "capme_disable"`, preserving Bhasmasur's non-CAPME behaviour for sessions that do not activate CAPME.
5. THE Bridge_Backend SHALL log every schema validation failure with `message_id`, failure reason, and retry count to L4 for model improvement feedback.

### Requirement 16: Hardened Verification MCP Server

**User Story:** As a developer, I want a dedicated MCP server that exposes the full hardened verification pipeline as callable tools, so that the Kiro PostTaskExec hook can run Stage 0 consistency checks, locked harness execution, mutation gating, Langfuse tracing, and showcase report generation automatically after every task — and any future project can register the same server without rebuilding the infrastructure.

#### Acceptance Criteria

1. THE Verification_MCP SHALL be implemented as a standalone MCP server registered in `.kiro/settings/mcp.json` under the key `capme-verification`, with `type: local`, communicating over stdio, and requiring no external service dependencies beyond a Langfuse API key and a Python interpreter.

2. THE Verification_MCP SHALL expose the following MCP_Tools with the specified input schemas and behaviours:
   - `run_stage0_consistency(task_id: str, requirement_ids: list[str], ears_timing_clauses: list[object])` — runs Allen path-consistency over the EARS timing clauses extracted from the named requirements; returns `{consistent: bool, contradictions: list[str]}` before any stub is generated
   - `run_locked_harness(task_id: str, tier: int, src_diff_path: str)` — executes the locked `tests/properties/` suite against the current `src/` diff; returns `{passed: bool, failures: list[object], hypothesis_telemetry: object}`
   - `run_mutation_gate(task_id: str, diff_path: str, threshold: float)` — mutates changed AST lines in the diff and runs the locked suite; returns `{kill_rate: float, passed: bool, surviving_mutants: list[str]}`
   - `log_oracle_event(event: object)` — validates the event against the Verification_Log schema and appends it to `verification/log/verification_log.jsonl`; returns `{event_id: str}`
   - `submit_langfuse_trace(stage: str, prompt: str, completion: str, input_tokens: int, output_tokens: int, cost_usd: float, latency_ms: int, tags: list[str])` — submits one Langfuse trace; returns `{trace_id: str}` or `{trace_id: null}` if Langfuse is unreachable
   - `run_vanilla_shadow(task_id: str, src_diff_path: str)` — re-runs the same task diff without the locked harness or formal oracles (vanilla SDD mode); returns `{bugs_missed: list[str]}` for delta comparison
   - `generate_showcase_report(output_path: str)` — reads `verification_log.jsonl`, optionally pulls Langfuse traces via REST, and writes the structured Markdown Showcase_Report; returns `{report_path: str, bugs_caught: int, vanilla_missed: int}`
   - `invoke_arbiter(task_id: str, failure_count: int, failing_test: str, counterexample: str)` — wakes the Arbiter_Agent after 3 consecutive builder failures; returns `{resolution: str, arbiter_trace_id: str}`

3. WHEN a Tier 2 task is marked done in Kiro, THE PostTaskExec_Hook SHALL call the Verification_MCP tools in this exact sequence: `run_stage0_consistency` → `run_locked_harness` → `run_mutation_gate` → `run_vanilla_shadow` → `log_oracle_event` (one call per oracle result) → `submit_langfuse_trace` (one call per LLM stage executed during the task).

4. WHEN `run_locked_harness` returns `passed: false` or `run_mutation_gate` returns `passed: false` for a Tier 2 task, THE PostTaskExec_Hook SHALL mark the task as blocked in Kiro and SHALL NOT allow the next task to begin until the failure is resolved or the Arbiter_Agent adjudicates.

5. WHEN `invoke_arbiter` is called, THE Arbiter_Agent SHALL have write access to `tests/` and `DISPUTE_RESOLUTION.md` and SHALL have no access to `src/`; its resolution SHALL be one of `SPEC_UPDATED`, `TEST_UPDATED`, `BOTH`, or `WONTFIX`; and the resolution SHALL be logged via `log_oracle_event` with `oracle_type = ARBITER_DISPUTE`.

6. THE Information_Barrier SHALL be enforced by the Verification_MCP: `run_locked_harness` SHALL verify that `tests/properties/` has not been modified since it was locked (by checking file hashes stored at lock time) and SHALL return `{passed: false, reason: "harness_tampered"}` if any locked file has changed.

7. WHEN `log_oracle_event` is called, the event object SHALL conform to the schema defined in Requirement 16 criterion 1 of the original spec (all fields including `hypothesis_examples_tried`, `hypothesis_shrink_steps`, `stage_wall_clock_ms`, `mutation_kill_rate`, `vanilla_shadow_missed`, `langfuse_trace_id`); the MCP tool SHALL reject non-conforming events with a validation error rather than writing a partial record.

8. IF `submit_langfuse_trace` cannot reach Langfuse, THE Verification_MCP SHALL log the event locally with `langfuse_trace_id = null` and SHALL return a success response so that the hook flow is not blocked.

9. THE Verification_MCP SHALL be usable by any project — not just CAPME — by registering it in that project's `.kiro/settings/mcp.json` with a `VERIFICATION_PROJECT_ID` environment variable that namespaces log events and Langfuse traces per project.

10. WHEN `run_stage0_consistency` detects a contradiction in EARS timing clauses before stubs exist, THE Verification_MCP SHALL return the contradicting clause pair and the Allen relation that proves unsatisfiability, and THE PostTaskExec_Hook SHALL surface this as a spec error requiring requirements.md to be updated before any implementation proceeds.

11. THE Verification_MCP server SHALL be configured via environment variables: `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST` (default `https://cloud.langfuse.com`), `VERIFICATION_LOG_PATH` (default `verification/log/verification_log.jsonl`), `VERIFICATION_PROJECT_ID`; no secrets SHALL be stored in the hook JSON file or committed to the repository.

12. WHEN all spec tasks are complete, THE `generate_showcase_report` tool SHALL produce a Markdown document containing: executive summary (total events, bugs caught, false positives, Arbiter disputes, mutation gate pass rate), bugs-caught breakdown by tier / oracle type / MR class / stage / requirement ID, vanilla shadow delta table showing what vanilla SDD would have missed, Langfuse cost breakdown by stage, false positives with reasons, and a per-bug section with shrunk counterexample, requirement mapping, stage timing, and a "Would Vanilla SDD Have Caught This?" column.
