# Requirements Document

## Introduction

CAPME (Context-Adaptive Presentation & Modality Engine) is a native presentation engine. The LLM emits a schema-validated Canonical Semantic Payload (CSP) instead of prose, and a deterministic Presentation_Compiler projects each CSP onto the user's Cognitive_Mode and Device_Class. Truth-bearing content (derivations, provenance, conflicts) is computed and verified by deterministic code and calibrated classifiers. Presentation preferences can be learned, but truth-bearing content changes only through calibration.

Locked architecture decisions:

- The only reused code is the vendored audio transport in `transport/`: VoiceGateway `say(text, key)`, `interrupt()`, and `on_transcript` delivering `Transcript(text, turn_seq, during_bot)`; the Pipecat pipeline Silero VAD → Whisper ASR → Kokoro TTS over SmallWebRTC; SpeechQueue with 0.6 s gap detection, barge-in, and dedupe by key; `is_stop_phrase()` and `is_digest_request()`; and on Android, BridgeRtcClient, VoiceCallService, the telecom integration, and the VoiceBridgeWebSocket ack/dedupe client. No other Bhasmasur code is used.
- Language models are accessed through an LLM_Provider interface. Anthropic is the default implementation.
- The Desktop_Client is a web app served by the CAPME backend.
- The Jev_Classifier is an interface that follows TypeSafe's Jev System One API (`/v1/systemone`: a state plus named typed questions). In development and in every test environment the only implementation is the `tev1` decision model served by local Ollama; a hosted Jev provider may be configured for production only. No classifier runs on the phone in v1; learning on safety and truth outputs is calibration only.
- All classification runs on the backend. Affect estimation is split: sensor and timing components are computed on the phone by deterministic formulas; text-based components are computed by Jev_Core on the backend.
- Cognitive modes are MODE_1_KINETIC, MODE_2_GLANCEABLE, and MODE_3_DEEP_AUDIT (KINETIC, GLANCEABLE, and DEEP_AUDIT for short). Device classes are MOBILE_PORTRAIT_TOUCH and DESKTOP_LANDSCAPE. A manual mode override takes precedence over auto-detection.
- Hardened verification with a vanilla baseline comparison is a first-class deliverable (Requirements 24–26).
- All LLM work, including verification, runs inside Kiro. Three model roles are fixed: the Builder model (Claude Sonnet 5.5, medium) for the Builder and the Vanilla_Baseline_Agent, the Verifier model (GPT-5.6 Luna) for the Verifier_Compiler, and the Arbiter model (Claude Opus) for the Arbiter_Agent. The Verification_MCP and the task hooks perform only deterministic work.

Subsystems by requirement:

1. CSP schema: the versioned data contract between the LLM and every renderer.
2. LLM provider and CSP generation: provider interface, validation, retries, and field streaming order.
3. CAPME_Bridge and Wire_Protocol: acknowledged, journaled, deduplicated event envelopes.
4. Audio transport integration: speaking headlines and receiving transcripts through the vendored Audio_Transport.
5. Cognitive mode and device class detection: manual override and phone-side auto-detection.
6. Presentation Compiler: the 3 × 2 mode/device mapping registry.
7. Glanceable graph pruning: criticality filtering, bottleneck bridges, and K_max caps.
8. Viewport non-occlusion and thumb zone: Rectangle Algebra layout checks.
9. Earcon engine: locally synthesised derivation and decision cues.
10. Spoken output HCI constraints: speech duration, affect-driven compression, and glance budgets.
11. Epistemic verification and Belnap aggregation: per-claim derivations and the dominant derivation.
12. Bi-temporal conflict detection: Allen-relation classification of competing spans.
13. Deterministic mutation risk gate: risk tiering and approval routing for HITL_Proposals.
14. Continuity_Ledger and Pin for Desk.
15. Kinetic voice intent resolution.
16. Affect estimation (split phone/backend) and privacy perimeter.
17. Feedback routing and epistemic firewall.
18. Layered self-evolution (L1–L5).
19. Calibration question budget and preference reconciliation.
20. Memory tiers.
21. Jev_Classifier interface and tev1 via Ollama.
22. Desktop_Client.
23. Security and secrets.
24. Verification_MCP and task hooks.
25. Verification_Log schema.
26. Vanilla baseline and Showcase_Report.

## Glossary

- **CAPME**: The complete Context-Adaptive Presentation & Modality Engine: backend, Desktop_Client, and Android_App.
- **Audio_Transport**: The vendored audio layer in `transport/audio/`, comprising VoiceGateway, the Pipecat pipeline (Silero VAD → Whisper ASR → Kokoro TTS over SmallWebRTC), SpeechQueue, HeuristicSummarizer, `is_stop_phrase()`, `is_digest_request()`, and the Android BridgeRtcClient, VoiceCallService, telecom integration, and VoiceBridgeWebSocket client.
- **CAPME_Bridge**: The backend service that terminates client connections, sends and receives Wire_Protocol events, journals unacknowledged events, and calls the Audio_Transport.
- **Desktop_Client**: The CAPME web application, served by the CAPME backend and running in a desktop browser, with Device_Class DESKTOP_LANDSCAPE.
- **Android_App**: The CAPME Android application with Device_Class MOBILE_PORTRAIT_TOUCH. It hosts the Audio_Transport Android components, the Affect_Estimator, and the Android Earcon_Engine.
- **LLM_Provider**: The backend interface through which CAPME requests streamed completions from a language model. Anthropic is the default implementation.
- **CSP (Canonical Semantic Payload)**: The versioned JSON object the LLM emits for each response, containing epistemic, spoken, visual, provenance, claim, and proposal fields defined in Requirement 1.
- **CSP_Pipeline**: The backend component that parses, validates, enriches (provenance splicing, Jev_Core classification, Belnap aggregation), and releases each CSP.
- **SYSTEM_ERROR**: A CSP outcome indicating a parse failure, schema failure, or version mismatch. SYSTEM_ERROR is separate from EpistemicDerivation and makes no claim about truth.
- **EpistemicDerivation**: The derivation class of a claim or node: DIRECT_EXTRACTION, MULTI_HOP_INFERENCE, CONFLICT_DETECTED, or SPECULATIVE_EXTRAPOLATION.
- **Earcon**: A short non-speech audio cue: CHIME_VERIFIED, TONE_INFERRED, TONE_SPECULATIVE, ALERT_CONFLICT, or PROMPT_HITL.
- **Earcon_Engine**: The client component that synthesises and plays Earcons (AudioTrack on the Android_App, Web Audio API on the Desktop_Client).
- **Presentation_Compiler**: The deterministic client-side component that maps a CSP and a Render_Cell to rendered components.
- **Render_Cell**: One of six (Cognitive_Mode, Device_Class) combinations, identified as KINETIC_MOBILE, KINETIC_DESKTOP, GLANCEABLE_MOBILE, GLANCEABLE_DESKTOP, DEEP_AUDIT_MOBILE, or DEEP_AUDIT_DESKTOP.
- **Cognitive_Mode**: The user's attentional mode: MODE_1_KINETIC (eyes-free), MODE_2_GLANCEABLE (speech plus brief glances), or MODE_3_DEEP_AUDIT (full visual audit).
- **Device_Class**: The capability envelope of the rendering client: MOBILE_PORTRAIT_TOUCH or DESKTOP_LANDSCAPE.
- **Mode_Detector**: The client-side component (Android_App and Desktop_Client) that determines Cognitive_Mode and Device_Class and reports them in `mode.state` events.
- **Wire_Protocol**: The JSON envelope format and event catalogue exchanged between the CAPME_Bridge and clients, defined in Requirement 3.
- **Jev_Classifier**: The classifier interface following TypeSafe's Jev System One API: one request carries a state object and named questions of type Choice (one option from a closed set, API type `choice`), Score (an ordered level scale, API type `score`), or Bool (yes/no probability, API type `noul`), and returns a probability for every option. The development and test implementation is `tev1` via local Ollama.
- **Jev_Core**: The backend Jev_Classifier instance. It assigns claim derivations, span entailment probabilities, proposal risk, voice intent, feedback classification, and the text-based affect components.
- **Ollama**: The local model server that hosts `tev1` and exposes the `/v1/systemone` endpoint, at `OLLAMA_HOST` (default `http://localhost:11434`).
- **Tev1**: The `tev1` decision model (Together AI, 4B parameters, experimental) served by Ollama; the Jev_Classifier implementation for development and testing.
- **ProvenanceSpan**: A provenance_ledger entry: span_id, source_title, byte_start, byte_end, verbatim text spliced from the source, and optional bi-temporal fields entity_key, claim_predicate, value, valid_from, valid_to (valid time), and recorded_at (transaction time).
- **Allen_Verifier**: The deterministic component that computes Allen interval relations (the 13 relations <, >, m, mi, o, oi, s, si, d, di, f, fi, =) and their compositions.
- **Belnap_Verifier**: The deterministic component that maps derivations to Belnap's four values (T true, F false, ⊥ neither, ⊤ both) and aggregates them with the knowledge-order join ⊕_k.
- **Graph_Pruner**: The deterministic component that reduces a visual_topology to at most K_max nodes for GLANCEABLE rendering.
- **Bottleneck_Semiring**: The semiring over edge weights in [0, 1] with ⊕ = max and ⊗ = min, used to select the path whose weakest edge is strongest.
- **Viewport_Verifier**: The deterministic component that checks rendered layouts for occlusion using Rectangle Algebra (one Allen relation per axis) and enforces the Thumb_Zone.
- **Thumb_Zone**: The screen region Z_thumb = [0.05W, 0.95W] × [0.45H, 0.95H] on MOBILE_PORTRAIT_TOUCH, where W and H are the viewport width and height and y increases downward.
- **Mutation_Risk_Gate**: The deterministic backend code that routes each HITL_Proposal to an approval path from its risk_tier, with no model call.
- **HITL_Proposal**: A proposed state mutation from a CSP's `hitl_proposal` field, enriched by Jev_Core with risk_tier and reversible.
- **Double_Confirmation_Dialogue**: The voice approval sequence for MEDIUM-risk HITL_Proposals: read request, first yes, read back, second yes in a fresh user turn.
- **Critical_Scope**: A configured resource-scope pattern; any HITL_Proposal whose target_scope intersects a Critical_Scope is HIGH_CRITICAL.
- **Continuity_Ledger**: The persistent record of deferred, pinned, approved, declined, and timed-out items that carries state from voice sessions to the desk.
- **Voice_Intent_Resolver**: The backend component that classifies ASR Transcripts into CAPME actions. It also decides whether a Transcript that is not a command starts a new user turn.
- **Affect_Estimator**: The Android_App component that computes the sensor and timing components of the AffectEstimate on the phone with deterministic formulas.
- **AffectEstimate**: The vector ⟨Arousal_phys, Frustration_ui, Urgency_task, Fatigue_cog⟩ ∈ [0, 1]⁴ produced by the Affect_Estimator, or null when no estimate is available.
- **Feedback_Router**: The backend component that routes feedback events to the presentation-learning channel or the truth-calibration channel and applies the feedback scope.
- **Policy_Evolution_Diff**: A reversible, logged record of one change to a learned presentation or salience policy, with a revert action.
- **PersonalKnowledgeModel**: The per-user, human-editable model of concept familiarity, with exponential forgetting per volatility class.
- **Memory_Tier**: One of L1 (session RAM, held separately on the Android_App and the backend), L2 (Android_App local persistent storage), L3 (backend SQLite database owned by CAPME), or L4 (backend semantic store).
- **Verification_MCP**: The MCP server that exposes verification operations (oracles, mutation gate, logging) to agents during spec task execution.
- **MCP_Tool**: One callable operation exposed by the Verification_MCP.
- **Model_Role**: One of three declared model assignments: Builder model (Builder and Vanilla_Baseline_Agent), Verifier model (Verifier_Compiler), and Arbiter model (Arbiter_Agent).
- **Agent_Step**: One Kiro agent session that performs a single verification-pipeline role (Verifier_Compiler, Builder attempt, Vanilla_Baseline_Agent, or Arbiter_Agent) with its own context, run either as a Kiro spec task or as a Kiro Workflow step.
- **PreTaskExec_Hook**: The Kiro hook that runs before a spec task executes, checking tier and gate preconditions.
- **PostTaskExec_Hook**: The Kiro hook that runs after a spec task executes, running the verification gate on the task diff.
- **Tier_Registry**: The file `verification/tier_registry.json`, mapping each tasks.md task ID to tier 0, 1, or 2. The Tier_Registry is generated from the tier tags in tasks.md, and tasks.md is the source of truth.
- **Gate_Status_File**: `verification/gate_status.json`, mapping each task ID to PASSED, FAILED, ARBITRATING, RERUN, or WAIVED with a timestamp and failing oracle names.
- **Information_Barrier**: The rule that the Verifier_Compiler writes the property harness from requirements.md, design.md, and zero-logic stubs only, without seeing any implementation in `src/`. After the harness is locked, the Builder may read and run the harness but cannot modify it, enforced by file-hash checks.
- **Arbiter_Agent**: The agent invoked after a Builder fails the same Tier 2 gate 3 consecutive times. The Arbiter_Agent may write only `tests/`, `design.md`, and `DISPUTE_RESOLUTION.md`, never `src/`, and resolves each dispute as SPEC_UPDATED, TEST_UPDATED, BOTH, or WONTFIX. On a BOTH resolution, its direct edits to the locked harness are discarded and the harness is regenerated from the updated design.md. It runs as an Agent_Step using the Arbiter model.
- **Verification_Log**: The append-only file `verification/log/verification_log.jsonl` with one JSON event per task × oracle event.
- **Hypothesis_Telemetry**: Statistics emitted by Hypothesis property-based test runs (examples generated, shrink steps, failures) recorded in the Verification_Log.
- **Vanilla_Baseline_Agent**: A separate agent that, for each Tier 2 task, writes its own conventional test suite in the usual coupled way (it sees the spec and the implementation at the Pre_Fix_Snapshot), with no locked harness, formal oracles, or Mutation_Gate. It runs as an Agent_Step using the Builder model.
- **Pre_Fix_Snapshot**: The git commit of the Builder's first attempt on a task that compiles and type-checks, recorded before any verification-driven fix.
- **Showcase_Report**: The generated report comparing hardened and vanilla outcomes per oracle, tier, and task.
- **Langfuse**: The tracing service (cloud, or self-hosted via `LANGFUSE_HOST`) to which the Verification_MCP submits one trace per Agent_Step and per deterministic verification stage, with token and cost fields filled only when Kiro exposes them.
- **Verifier_Compiler**: The agent that compiles EARS requirements and stubs into the locked property harness in two passes: Pass 1 to a property IR, and Pass 2 to executable tests. It runs as an Agent_Step using the Verifier model.
- **Builder**: The agent that implements a task and may write only `src/` and `tests/unit/`, plus `transport/` for tasks tagged `transport-layer` in tasks.md; it never writes `tests/properties/`. It runs as an Agent_Step using the Builder model.
- **Mutation_Gate**: Diff-scoped AST mutation testing. Tier 2 requires the locked harness to kill at least 85% of the mutants of changed lines.
- **Defer_Reason**: The cause recorded on a deferred Continuity_Ledger entry: USER_PIN, HIGH_CRITICAL_DEFERRED, APPROVAL_TIMEOUT, GATE_UNAVAILABLE, or CALIBRATION_QUESTION.

## Requirements

### Requirement 1: Canonical Semantic Payload Schema

**User Story:** As a CAPME developer, I want one versioned schema that separates conclusions, structure, provenance, and proposed mutations, so that every renderer works from the same verifiable data instead of prose.

#### Acceptance Criteria

1. THE CSP_Pipeline SHALL accept a CSP only when the CSP contains the required fields `csp_version`, `message_id`, `epistemic_summary`, `spoken_projection`, `provenance_ledger`, and `audit_claims`, and treat `visual_topology`, `comparative_matrix`, and `hitl_proposal` as optional.
2. WHEN a CSP is received, THE CSP_Pipeline SHALL accept `csp_version` only if the value has the form MAJOR.MINOR.PATCH of non-negative integers, its MAJOR equals the supported major number, and its MINOR is greater than or equal to the supported minimum minor number.
3. IF `csp_version` fails the check in criterion 2, THEN THE CSP_Pipeline SHALL reject the CSP and emit a SYSTEM_ERROR CSP of kind VERSION_MISMATCH with the headline "That response was malformed. Please retry."
4. THE CSP_Pipeline SHALL require `message_id` to be an RFC 4122 version-4 UUID.
5. THE CAPME SHALL use `message_id` as the deduplication key for a CSP in the CAPME_Bridge, Audio_Transport, and Continuity_Ledger, and SHALL use the pair (`message_id`, `cue`) as the deduplication key in the Earcon_Engine, so that a verified `earcon.cue` sent under Requirement 2 criterion 8 is not discarded as a duplicate of the draft cue.
6. THE CSP_Pipeline SHALL require `epistemic_summary` to contain `dominant_derivation` (an EpistemicDerivation), `has_unresolved_conflict` (boolean), and `earcon_cue` (an Earcon).
7. THE CSP_Pipeline SHALL require `spoken_projection` to contain `bluf_headline` of 12 to 32 words inclusive (words counted as whitespace-delimited tokens), a `voice_options_prompt` string, and `grammar_triggers` as a list of {`phrase`, `mapped_action_id`} entries with at most 3 distinct `mapped_action_id` values.
8. WHERE `visual_topology` is present, THE CSP_Pipeline SHALL require each node to contain an `id` unique within `visual_topology`, `status` ∈ {NOMINAL, WARNING, CRITICAL, CONFLICT}, `criticality_weight` ∈ [0, 1], `epistemic_type` (an EpistemicDerivation), and `provenance_span_ids`; each edge to contain `source` and `target` that each equal the `id` of a node in the same `visual_topology`, and `weight` ∈ [0, 1] defaulting to 1.0; and `topology_kind` to be a value from an enumerated set that includes TEMPORAL_TIMELINE.
9. WHERE `comparative_matrix` is present, THE CSP_Pipeline SHALL require each attribute to carry a positive integer `priority_rank` that is unique within the matrix.
10. THE CSP_Pipeline SHALL require each `provenance_ledger` entry to contain a `span_id` unique within `provenance_ledger`, a `source_title`, and integer `byte_start` and `byte_end` with 0 ≤ `byte_start` < `byte_end` ≤ the source length in bytes.
11. WHEN a CSP passes validation, THE CSP_Pipeline SHALL set the verbatim text of each ProvenanceSpan to the source bytes [`byte_start`, `byte_end`) and discard any span text supplied by the LLM.
12. IF the source identified by a ProvenanceSpan's `source_title` cannot be retrieved by the CSP_Pipeline, or the source bytes [`byte_start`, `byte_end`) are not valid UTF-8, THEN THE CSP_Pipeline SHALL reject the CSP as a SYSTEM_ERROR of kind SCHEMA_FAILURE.
13. THE CSP_Pipeline SHALL require each `audit_claims` entry to contain `statement`, `derivation` (an EpistemicDerivation), and `cited_span_ids`.
14. IF any node `provenance_span_ids` value or claim `cited_span_ids` value references a `span_id` absent from `provenance_ledger`, THEN THE CSP_Pipeline SHALL reject the CSP as a SYSTEM_ERROR of kind SCHEMA_FAILURE.
15. WHERE `hitl_proposal` is present, THE CSP_Pipeline SHALL require the fields `target_resource`, `target_scope`, `state_before`, `state_after`, and `human_rationale`, and discard any `risk_tier` or `reversible` value supplied by the LLM before Jev_Core classification.
16. WHEN Belnap aggregation under Requirement 11 completes for a CSP that is not a SYSTEM_ERROR, THE CSP_Pipeline SHALL set `earcon_cue` from `dominant_derivation` as DIRECT_EXTRACTION → CHIME_VERIFIED, MULTI_HOP_INFERENCE → TONE_INFERRED, SPECULATIVE_EXTRAPOLATION → TONE_SPECULATIVE, and CONFLICT_DETECTED → ALERT_CONFLICT, unless criterion 17 or Requirement 12 criterion 9 applies.
17. IF a CSP contains a `hitl_proposal` whose Jev_Core-assigned `risk_tier` is LOW, MEDIUM, or HIGH_CRITICAL, `has_unresolved_conflict` is false, and `dominant_derivation` is not CONFLICT_DETECTED, THEN THE CSP_Pipeline SHALL set `earcon_cue` to PROMPT_HITL.
18. IF the LLM output cannot be parsed as JSON, THEN THE CSP_Pipeline SHALL emit a SYSTEM_ERROR CSP of kind PARSE_FAILURE with the headline "I couldn't read that response. Please retry."
19. IF the LLM output parses as JSON but fails schema validation, THEN THE CSP_Pipeline SHALL emit a SYSTEM_ERROR CSP of kind SCHEMA_FAILURE with the headline "That response was malformed. Please retry."
20. THE CSP_Pipeline SHALL represent a SYSTEM_ERROR CSP with `csp_version` set to the supported version, a newly generated version-4 UUID `message_id`, a `system_error` object {`kind` ∈ {PARSE_FAILURE, SCHEMA_FAILURE, VERSION_MISMATCH}, `reason`}, `spoken_projection.bluf_headline` set to the headline given for that kind in criterion 3, 18, or 19, an empty `voice_options_prompt`, empty `grammar_triggers`, `dominant_derivation` and `earcon_cue` set to null, empty `provenance_ledger` and `audit_claims`, and no optional fields, and SHALL exempt a SYSTEM_ERROR CSP from criteria 6, 7, 16, and 17.
21. THE CSP_Pipeline SHALL serialize CSP objects to JSON conforming to the CSP schema.
22. FOR ALL valid CSP objects, serializing then parsing then serializing SHALL produce a byte-identical JSON document, and parsing the result SHALL produce a CSP equal to the original (round-trip property).

### Requirement 2: LLM Provider and CSP Generation

**User Story:** As a CAPME operator, I want every model response to arrive as a validated CSP, with a fast earcon and a clear fallback on failure, so that I never act on malformed output.

#### Acceptance Criteria

1. THE CSP_Pipeline SHALL request all language-model completions through the LLM_Provider interface.
2. WHERE no LLM_Provider implementation is configured, THE CSP_Pipeline SHALL use the Anthropic implementation.
3. THE LLM_Provider SHALL send a system prompt instructing the model to output exactly one CSP JSON object conforming to the supported `csp_version`.
4. THE LLM_Provider SHALL instruct the model to emit top-level fields in the order `epistemic_summary`, `spoken_projection`, then the remaining fields, with `earcon_cue` as the first key of `epistemic_summary`.
5. THE CSP_Pipeline SHALL validate each streamed top-level field against the CSP schema before the CAPME_Bridge releases any part of that field to a client.
6. WHEN the streamed `epistemic_summary` yields a complete `earcon_cue` value that is a valid Earcon, THE CAPME_Bridge SHALL send that value as a draft `earcon.cue` before the rest of `epistemic_summary` is validated (the only exception to criterion 5), such that the Earcon_Engine writes the first Earcon sample within 200 ms of the first token of the CSP stream arriving at the backend.
7. IF the first key of the streamed `epistemic_summary` is not `earcon_cue`, or its value is not a valid Earcon, THEN THE CAPME_Bridge SHALL send no draft `earcon.cue` for that stream and, unless the CSP is a SYSTEM_ERROR, SHALL send the verified `earcon.cue` before sending `csp.ready`.
8. IF the verified `earcon_cue` computed under Requirements 11 and 12 differs from the draft cue already sent, THEN THE CAPME_Bridge SHALL send a second `earcon.cue` with the verified cue before sending `csp.ready`.
9. IF a CSP fails validation, THEN THE CSP_Pipeline SHALL request a regeneration from the LLM_Provider, up to 2 retries per user turn.
10. IF the second retry also fails validation, THEN THE CSP_Pipeline SHALL emit the SYSTEM_ERROR CSP defined in Requirement 1 for the kind of the last failure, using kind SCHEMA_FAILURE for failures under Requirement 10 criteria 1 and 2, and make no further LLM_Provider request for that user turn.
11. IF an LLM_Provider request returns an error, or no token arrives within 30 s of the request or within 30 s of the previous token, THEN THE CAPME SHALL count that attempt against the 2-retry limit of criterion 9 and, after the last allowed attempt fails, send a `notice` with code LLM_UNAVAILABLE and send no `csp.ready` for that user turn.
12. WHEN a CSP validation failure occurs, THE CSP_Pipeline SHALL log `message_id`, the failure reason, and the retry count (0, 1, or 2).
13. WHEN a `control` event with action `capme_enable` is received, THE CAPME_Bridge SHALL enable CSP generation for that session.
14. WHEN a `control` event with action `capme_disable` is received, THE CAPME_Bridge SHALL disable CSP generation for that session and deliver each subsequent LLM response as one `notice` event with code PLAIN_RESPONSE and the response text in `text`, sending no `csp.ready` or `earcon.cue` for those responses.
15. WHEN a session starts, THE CAPME_Bridge SHALL set CSP generation to enabled for that session.

### Requirement 3: CAPME_Bridge and Wire_Protocol

**User Story:** As a CAPME client developer, I want an acknowledged, replayable, deduplicated event protocol, so that no CSP, approval, or ledger update is lost or applied twice across reconnects.

#### Acceptance Criteria

1. THE Wire_Protocol SHALL wrap every event in an envelope `{v, id, type, ts, payload}` where `v` is the integer protocol version, `id` is a version-4 UUID, `type` is the event type string, `ts` is epoch milliseconds as an integer, and `payload` is a JSON object.
2. THE Wire_Protocol SHALL define the backend-to-client events `csp.ready` {`message_id`, `csp`, `render_cell`}, `earcon.cue` {`message_id`, `cue`}, `hitl.request` {`proposal_id`, `message_id`, `risk_tier`, `reversible`, `summary`, `allowed_surfaces`}, `ledger.update` {`entry`}, `pkm.change` {`change`} (a backend-originated PersonalKnowledgeModel or ALWAYS-rule change, see Requirement 20), and `notice` {`code`, `text`}.
3. THE Wire_Protocol SHALL define the client-to-backend events `text.input` {`text`}, `hitl.answer` {`proposal_id`, `decision` ∈ {APPROVE, DECLINE}, `surface` ∈ {VOICE, TAP, DESKTOP_DIFF}, `confirmation_step` ∈ {1, 2}}, `mode.state` {`cognitive_mode`, `device_class`, `manual_override`, `affect`: an AffectEstimate with `confidence` and `updated_at` as defined in Requirement 16 criterion 1, or null}, `feedback.event` (payload defined in Requirement 17 criterion 1), `pkm.snapshot` {`pkm`, `always_rules`} (see Requirement 20), `control` {`action` ∈ {stop, pause, resume, capme_enable, capme_disable}}, and `ack` {`id`}.
4. WHEN the CAPME_Bridge, the Desktop_Client, or the Android_App receives an envelope of any type other than `ack` whose `id` is a version-4 UUID, THE receiver SHALL send an `ack` carrying that envelope's `id`, including for envelopes rejected under criteria 10 and 11.
5. THE CAPME_Bridge, the Desktop_Client, and the Android_App SHALL each journal every non-`ack` envelope they send until they receive an `ack` for that envelope's `id`.
6. WHEN a client reconnects, THE CAPME_Bridge SHALL replay every journaled envelope for that client in original send order before sending new envelopes.
7. WHEN the Desktop_Client or the Android_App reconnects to the CAPME_Bridge, THE reconnecting client SHALL resend every journaled client-to-backend envelope in original send order before sending new envelopes.
8. WHEN the CAPME_Bridge, the Desktop_Client, or the Android_App receives an envelope whose `id` was already processed, THE receiver SHALL discard the envelope without reprocessing and send an `ack` for that `id`.
9. WHEN a receiver gets an envelope with an unknown `type`, THE receiver SHALL acknowledge and ignore the envelope.
10. IF an envelope's `v` differs from the receiver's supported protocol version, THEN THE receiver SHALL discard the envelope without processing its payload and, where the receiver is the CAPME_Bridge, send the sender a `notice` with code PROTOCOL_VERSION_MISMATCH.
11. IF an envelope of a known type carries a payload that fails that type's schema, THEN THE receiver SHALL discard the envelope without processing its payload and, where the receiver is the CAPME_Bridge, send the sender a `notice` with code INVALID_PAYLOAD.
12. IF a received message is not a JSON object containing `v`, `id`, `type`, `ts`, and `payload` with the types defined in criterion 1, THEN THE receiver SHALL discard the message without sending an `ack` and, where the receiver is the CAPME_Bridge, send the sender a `notice` with code INVALID_ENVELOPE.
13. FOR ALL valid envelopes, serializing then parsing SHALL produce an envelope equal to the original (round-trip property).

### Requirement 4: Audio Transport Integration

**User Story:** As a user in Kinetic or Glanceable mode, I want CAPME headlines spoken through the existing voice pipeline, so that barge-in, stop phrases, and deduplication behave exactly as they do today.

#### Acceptance Criteria

1. WHILE the Render_Cell of a CSP is KINETIC_MOBILE, KINETIC_DESKTOP, GLANCEABLE_MOBILE, or GLANCEABLE_DESKTOP, WHEN the CAPME_Bridge sends `csp.ready` for that CSP, THE CAPME_Bridge SHALL call `VoiceGateway.say(bluf_headline, key=message_id)`.
2. THE CAPME_Bridge SHALL pass `bluf_headline` to the Audio_Transport verbatim, without invoking HeuristicSummarizer.
3. IF `bluf_headline` is absent, empty, or contains only whitespace, THEN THE CAPME_Bridge SHALL skip the `VoiceGateway.say` call for that CSP and still send `csp.ready`.
4. THE CAPME_Bridge SHALL use the SpeechQueue 0.6 s gap detection, barge-in, and key deduplication without modification.
5. THE CAPME_Bridge SHALL receive ASR transcripts only through the `VoiceGateway.on_transcript` callback as `Transcript(text, turn_seq, during_bot)`.
6. WHEN a Transcript arrives for which `is_stop_phrase()` returns true, or a `control` event with action stop is received, THE CAPME_Bridge SHALL call `VoiceGateway.interrupt()`, cancel any in-flight LLM_Provider request for the current user turn, send no further `csp.ready` or `earcon.cue` for that turn, and not forward the Transcript to the Voice_Intent_Resolver.
7. WHILE a `control` pause has been received for a session and no later `control` resume has been received, THE CAPME_Bridge SHALL make no `VoiceGateway.say` calls for that session, continue sending `csp.ready` events, and call `VoiceGateway.interrupt()` once when the pause is received.
8. WHEN a Transcript arrives for which `is_digest_request()` returns true, THE CAPME_Bridge SHALL pass the Transcript to the Voice_Intent_Resolver tagged as a digest request.
9. IF `VoiceGateway.say` raises an error or the Audio_Transport has no connected audio session when a CSP is released, THEN THE CAPME_Bridge SHALL still send `csp.ready` for that CSP and send a `notice` with code AUDIO_UNAVAILABLE.
10. IF a task diff adds, modifies, deletes, or renames a file under `transport/` and the task is not tagged `transport-layer` in tasks.md, THEN THE PostTaskExec_Hook SHALL fail that task's verification gate.

### Requirement 5: Cognitive Mode and Device Class Detection

**User Story:** As a user moving between running, glancing, and sitting at a desk, I want CAPME to pick the right mode automatically and obey me when I override it, so that output always fits my attention.

#### Acceptance Criteria

1. WHEN the user selects a Cognitive_Mode through the UI toggle or a voice mode command resolved by the Voice_Intent_Resolver, THE Mode_Detector SHALL set that Cognitive_Mode and set `manual_override` to true.
2. WHILE `manual_override` is true, THE Mode_Detector SHALL hold the user-selected Cognitive_Mode and suspend automatic mode changes.
3. WHEN the user clears the manual override, THE Mode_Detector SHALL set `manual_override` to false and evaluate the automatic rules in criteria 4 to 7 within 500 ms, exempt from the limit in criterion 12.
4. WHILE a Desktop_Client is connected and its browser window has focus, THE Mode_Detector SHALL set the Cognitive_Mode to MODE_3_DEEP_AUDIT.
5. WHILE the phone screen is interactive and either the Android activity-recognition state is WALKING, RUNNING, ON_BICYCLE, or IN_VEHICLE or less than 20 s have elapsed since the screen most recently became interactive, THE Mode_Detector SHALL set the Cognitive_Mode to MODE_2_GLANCEABLE.
6. WHILE the phone screen is not interactive, headphones are connected, and the Android activity-recognition state is WALKING, RUNNING, ON_BICYCLE, or IN_VEHICLE, THE Mode_Detector SHALL set the Cognitive_Mode to MODE_1_KINETIC.
7. WHILE the Android activity-recognition state is STILL and the phone screen has stayed interactive for 20 s or longer since it most recently became interactive, THE Mode_Detector SHALL set the Cognitive_Mode to MODE_3_DEEP_AUDIT.
8. IF the Android activity-recognition state is unavailable because permission is denied or the service reports no state, THEN THE Mode_Detector SHALL treat the state as matching none of the states named in criteria 5 to 7.
9. WHEN none of the automatic rules in criteria 4 to 7 applies, THE Mode_Detector SHALL retain the current Cognitive_Mode.
10. THE Mode_Detector of each connected client SHALL set that client's Device_Class from the client type (Android_App → MOBILE_PORTRAIT_TOUCH, Desktop_Client → DESKTOP_LANDSCAPE) and maintain a separate Cognitive_Mode and `manual_override` for that client, applying criterion 4 only on the Desktop_Client and criteria 5 to 7 only on the Android_App.
11. WHEN a client connects and has no Cognitive_Mode from earlier in the same session, THE Mode_Detector SHALL set `manual_override` to false, evaluate the applicable rules of criteria 4 to 7, set the Cognitive_Mode to MODE_3_DEEP_AUDIT on the Desktop_Client or MODE_2_GLANCEABLE on the Android_App if no rule applies, and send a `mode.state` event within 500 ms of connecting.
12. THE Mode_Detector SHALL space automatic Cognitive_Mode changes on a client at least 10 s apart, re-evaluate criteria 4 to 7 when that 10 s interval ends, and exempt manual selections and the evaluation in criterion 3 from this limit.
13. WHEN the Cognitive_Mode or Device_Class changes, THE Mode_Detector SHALL send a `mode.state` event within 500 ms of the change.

### Requirement 6: Presentation Compiler 2D Mapping Registry

**User Story:** As a user, I want each CSP rendered with components chosen for my current mode and device, so that I get eyes-free audio while moving and a full audit workspace at my desk.

#### Acceptance Criteria

1. THE Presentation_Compiler SHALL map each (Cognitive_Mode, Device_Class) pair to exactly one of the six Render_Cells through a constant-time table lookup that returns the same Render_Cell for the same pair.
2. WHEN a CSP is received, THE Presentation_Compiler SHALL capture the current Cognitive_Mode and Device_Class and use the captured Render_Cell for the entire render of that CSP, regardless of `mode.state` changes during the render.
3. THE CAPME_Bridge SHALL include the Render_Cell identifier as `render_cell` in each `csp.ready` event.
4. WHILE the Render_Cell is KINETIC_MOBILE or KINETIC_DESKTOP, THE Presentation_Compiler SHALL render a pre-speech Earcon sent before the `VoiceGateway.say` call for the same `message_id`; an active voice loop that speaks `bluf_headline` and `voice_options_prompt` and keeps the microphone open for barge-in; `visual_topology` as a verbal causal summary; `comparative_matrix` as a verbal summary of the anomalous row and its top-1 metric; `provenance_ledger` as a spoken `source_title` and timestamp on the voice command "Source?"; and `hitl_proposal` as the voice confirmation gate of Requirement 13.
5. WHILE the Render_Cell is KINETIC_MOBILE or KINETIC_DESKTOP, THE Presentation_Compiler SHALL render zero visual components.
6. WHILE the Render_Cell is GLANCEABLE_MOBILE, THE Presentation_Compiler SHALL render a full-width top banner pill with an 18 pt bold status label; synchronized TTS with a subtitle bar; a top-down (TD) pruned micro-stack at 100% portrait width with no pan or zoom; a single hero KPI card for the `priority_rank` 1 metric of the critical entity; a source badge showing only the count as "[N Sources Verified]"; and a thumb-zone binary dock spanning the band from 0.75H to 0.95H (H = viewport height, y increasing downward) holding 64 dp "Swipe to Approve" and "Pin for Desk" controls.
7. WHILE the Render_Cell is GLANCEABLE_DESKTOP, THE Presentation_Compiler SHALL render a HUD corner status badge with a synchronized audio cue; synchronized TTS with a HUD caption; a left-to-right (LR) pruned flow with large KPI badges; dual KPI delta cards for the top 2 entities and top 2 metrics; a source badge with the primary `source_title`; and a HUD action bar bound to Spacebar for approve and P for "Pin for Desk".
8. WHILE the Render_Cell is DEEP_AUDIT_MOBILE, THE Presentation_Compiler SHALL render a tappable header summary bar that opens a conflict summary sheet; speech muted by default, with `bluf_headline` as a top callout box; a top-down folded DAG with NOMINAL branches collapsed into "[+N Nominal]" pills; a swipeable entity deck of one full-width card per entity; tappable epistemic chips that open a bottom sheet covering 50% of the viewport height; and a unified inline diff card with a Before/After toggle pill and swipe-to-confirm.
9. WHILE the Render_Cell is DEEP_AUDIT_DESKTOP, THE Presentation_Compiler SHALL render a persistent epistemic telemetry header with filter toggles per EpistemicDerivation; speech muted by default, with `bluf_headline` as an executive summary banner; a full multi-branch LR interactive canvas with pan, zoom, inline edge metrics, and live filtering; a full multi-column sortable matrix with all rows and columns visible; a hover-linked split inspector that highlights the verbatim ProvenanceSpan within 100 ms of hover; and a side-by-side split diff modal with `state_before` on the left and `state_after` on the right.
10. THE Presentation_Compiler SHALL colour headers and status pills from `dominant_derivation`, and node badges from the node `epistemic_type`, as green for DIRECT_EXTRACTION, amber for MULTI_HOP_INFERENCE and SPECULATIVE_EXTRAPOLATION, red for CONFLICT_DETECTED, and grey for a SYSTEM_ERROR CSP whose `dominant_derivation` is null.
11. WHEN a `hitl.request` is received, THE Presentation_Compiler SHALL take the active surfaces as {VOICE} for KINETIC_MOBILE and KINETIC_DESKTOP, {VOICE, TAP} for GLANCEABLE_MOBILE and GLANCEABLE_DESKTOP, {TAP} for DEEP_AUDIT_MOBILE, and {DESKTOP_DIFF} for DEEP_AUDIT_DESKTOP, and render an approve control or voice approval prompt only for an active surface listed in `allowed_surfaces`.
12. IF no active surface is listed in `allowed_surfaces`, THEN THE Presentation_Compiler SHALL render no approve control, no voice approval prompt, and, on Render_Cells that render visual components, only the "Pin for Desk" control.
13. IF an optional CSP field is absent, THEN THE Presentation_Compiler SHALL omit the components for that field and render the remaining components.

### Requirement 7: Glanceable Graph Pruning

**User Story:** As a user glancing at my phone or a HUD, I want graphs reduced to the few nodes that matter with causal links preserved, so that I can read them in one glance without losing a conflict.

#### Acceptance Criteria

1. WHILE the Cognitive_Mode is MODE_2_GLANCEABLE, WHEN a CSP contains `visual_topology`, THE Graph_Pruner SHALL retain every node whose `status` ∈ {CRITICAL, CONFLICT, WARNING}, whose `epistemic_type` is CONFLICT_DETECTED, or whose `criticality_weight` ≥ 0.75, where a CONFLICT node is any node with `status` CONFLICT or `epistemic_type` CONFLICT_DETECTED.
2. THE Graph_Pruner SHALL apply the cap K_max = 3 with top-down (TD) layout on MOBILE_PORTRAIT_TOUCH and K_max = 4 with left-to-right (LR) layout on DESKTOP_LANDSCAPE, except where criterion 4 requires more kept nodes.
3. WHEN the retained set exceeds K_max, THE Graph_Pruner SHALL keep all CONFLICT nodes first, then the remaining retained nodes in descending `criticality_weight`, breaking ties by ascending node `id`, until K_max nodes are kept.
4. IF the number of CONFLICT nodes exceeds K_max, THEN THE Graph_Pruner SHALL keep every CONFLICT node and no other node.
5. IF `visual_topology` contains at least one node and no node meets criterion 1, THEN THE Graph_Pruner SHALL keep only the node with the highest `criticality_weight`, breaking ties by ascending node `id`.
6. WHEN the kept set is final, THE Graph_Pruner SHALL replace every simple directed path between two kept nodes whose intermediate nodes are all unkept with a single bridge edge labelled "via +k steps", where k ≥ 1 is the number of intermediate nodes, with weight equal to the Bottleneck_Semiring value (minimum edge weight) of the path selected under criterion 7.
7. WHEN more than one such path connects the same ordered pair of kept nodes, THE Graph_Pruner SHALL select the path that maximises the Bottleneck_Semiring path value (⊗ = min over the path's edge weights, ⊕ = max across paths), breaking ties by fewest intermediate nodes and then by lexicographic order of node `id` sequences.
8. WHERE `topology_kind` is TEMPORAL_TIMELINE, THE Graph_Pruner SHALL label each bridge edge with the Allen relation set computed by the Allen_Verifier as the composition of the relations along the collapsed chain, or with the full set of 13 Allen relations if any edge on the chain has no computable relation.
9. FOR ALL input graphs, a kept node u SHALL reach a kept node v in the pruned graph if and only if u reaches v in the input graph (reachability invariant).
10. FOR ALL input graphs, pruning the same graph for the same Device_Class twice SHALL produce identical output (determinism).
11. FOR ALL input graphs and both Device_Classes, every CONFLICT node in the input SHALL appear in the pruned output (conflict preservation).
12. THE Graph_Pruner SHALL complete pruning within 1 ms at the 99th percentile for graphs of at most 200 nodes and at most 1,000 edges.

### Requirement 8: Viewport Non-Occlusion and Thumb Zone

**User Story:** As a user, I want critical nodes kept clear of overlays and approval controls within thumb reach, so that I never miss a warning or stretch to approve a change.

#### Acceptance Criteria

1. WHEN the Presentation_Compiler produces a layout for DEEP_AUDIT_MOBILE or GLANCEABLE_DESKTOP, THE Viewport_Verifier SHALL compute, for each pair of a checked node bounding box (a node with `status` CRITICAL or CONFLICT, `epistemic_type` CONFLICT_DETECTED, or currently pulsed under Requirement 10 criterion 5) and an overlay rectangle, the Allen relation on the x axis and the Allen relation on the y axis.
2. THE Viewport_Verifier SHALL classify a node as occluded when neither its x-axis relation nor its y-axis relation to an overlay is in {<, >, m, mi}.
3. THE Viewport_Verifier SHALL treat the 50% bottom sheet as the overlay on DEEP_AUDIT_MOBILE and the HUD corner status badge as the overlay on GLANCEABLE_DESKTOP.
4. IF a node is occluded by a bottom-anchored overlay, THEN THE Viewport_Verifier SHALL translate the camera so the content moves up by Δy = v_y⁺ − D_y⁻ + margin, where v_y⁺ is the node's bottom edge, D_y⁻ is the overlay's top edge, and margin is 8 dp on MOBILE_PORTRAIT_TOUCH and 8 px on DESKTOP_LANDSCAPE.
5. IF a node is occluded by a top-anchored overlay, THEN THE Viewport_Verifier SHALL translate the camera so the content moves down by Δy = D_y⁺ − v_y⁻ + margin, where D_y⁺ is the overlay's bottom edge and v_y⁻ is the node's top edge.
6. IF no single translation clears every checked node, THEN THE Viewport_Verifier SHALL apply the translation that clears the longest prefix of the checked nodes ordered CONFLICT nodes first, then descending `criticality_weight`, then ascending node `id`, counting a node as cleared only if it is unoccluded and lies entirely inside the viewport, and log a VIEWPORT_UNRESOLVED event listing the nodes still occluded.
7. WHILE the Device_Class is MOBILE_PORTRAIT_TOUCH, THE Viewport_Verifier SHALL require the approve and "Pin for Desk" tap targets to lie entirely inside the Thumb_Zone.
8. IF an approve or "Pin for Desk" tap target lies partly or wholly outside the Thumb_Zone, THEN THE Viewport_Verifier SHALL reposition the target inside the Thumb_Zone before the layout is rendered.
9. THE Viewport_Verifier SHALL require approve and "Pin for Desk" tap targets on MOBILE_PORTRAIT_TOUCH to measure at least 64 dp in width and height.
10. THE Viewport_Verifier SHALL complete all checks for one layout within 1 ms at the 99th percentile for layouts of at most 200 nodes and at most 10 overlay rectangles.

### Requirement 9: Earcon Engine

**User Story:** As a user who cannot look at a screen, I want a distinct short sound for each epistemic status and for pending decisions, so that I know how far to trust an answer before it is spoken.

#### Acceptance Criteria

1. THE Earcon_Engine on the Android_App SHALL synthesise Earcons locally at runtime and play them through AudioTrack as 32-bit float PCM at 44,100 Hz.
2. THE Earcon_Engine on the Desktop_Client SHALL synthesise and play Earcons through the Web Audio API.
3. THE Earcon_Engine SHALL play CHIME_VERIFIED as 523 Hz and 659 Hz sine waves sounding simultaneously for 160 ms.
4. THE Earcon_Engine SHALL play TONE_INFERRED as a 330 Hz triangle wave for 220 ms.
5. THE Earcon_Engine SHALL play TONE_SPECULATIVE as a 330 Hz triangle wave at half the peak amplitude of TONE_INFERRED for 120 ms.
6. THE Earcon_Engine SHALL play ALERT_CONFLICT as two 120 ms pulses, each of 440 Hz and 622 Hz sounding simultaneously, separated by a 60 ms gap, for 300 ms in total.
7. THE Earcon_Engine SHALL play PROMPT_HITL as 523 Hz, 659 Hz, and 784 Hz tones in sequence, each 93.3 ms long, for 280 ms in total.
8. THE Earcon_Engine SHALL produce each Earcon duration within ±1 ms of the value specified in criteria 3 to 7.
9. WHEN an `earcon.cue` is received, THE Earcon_Engine SHALL write the first sample of the Earcon to the audio output buffer within 5 ms.
10. WHEN a later `earcon.cue` arrives for a `message_id` whose earlier cue was already received, THE Earcon_Engine SHALL, as an exception to the `message_id` deduplication of Requirement 1 criterion 5, stop the earlier cue if it is still playing and play the later cue if its `cue` differs from the earlier one, and discard the later cue if its `cue` is identical.
11. THE Earcon_Engine on the Android_App SHALL route Earcons to the earpiece or the speaker according to the current speaker state in `VoiceCallService.voiceState`.
12. IF the CAPME mute toggle is on, the client's audio output volume is 0, or Do Not Disturb is active when an `earcon.cue` arrives, THEN THE Earcon_Engine SHALL discard the cue without later playback.
13. WHILE the Cognitive_Mode is MODE_3_DEEP_AUDIT, IF the Deep Audit Earcons setting is off (the default), THEN THE Earcon_Engine SHALL discard each received `earcon.cue` without playback.
14. IF the CSP for an `earcon.cue` carries a `system_error` object, THEN THE Earcon_Engine SHALL discard the cue.

### Requirement 10: Spoken Output HCI Constraints

**User Story:** As a user listening while moving, I want each spoken turn short enough to hold in working memory and shorter still when I am physically strained, so that I can act on it without replaying it.

#### Acceptance Criteria

1. IF the estimated speech duration of `bluf_headline`, computed as its word count × 60 ÷ the configured Kokoro speaking rate in words per minute, is 15 s or longer, THEN THE CSP_Pipeline SHALL treat the CSP as failing validation under Requirement 2.
2. WHILE the latest AffectEstimate has Arousal_phys > 0.55, THE CSP_Pipeline SHALL set the `bluf_headline` word ceiling to 32 − 20 × (Arousal_phys − 0.55) / 0.45 rounded half up to an integer, and treat a longer `bluf_headline` as failing validation under Requirement 2.
3. WHILE the latest AffectEstimate is null or has Arousal_phys ≤ 0.55, THE CSP_Pipeline SHALL apply the 32-word ceiling.
4. WHILE the Cognitive_Mode is MODE_2_GLANCEABLE, THE Presentation_Compiler SHALL render only the components listed for the active Render_Cell in Requirement 6 and only the graph nodes in the kept set produced by the Graph_Pruner under Requirement 7.
5. WHILE the Cognitive_Mode is MODE_2_GLANCEABLE, WHEN client playback of `bluf_headline` audio begins for a CSP containing `visual_topology`, THE Presentation_Compiler SHALL start pulsing the primary node (the first kept node when ordered CONFLICT nodes first, then descending `criticality_weight`, then ascending node `id`) within 100 ms, and stop the pulse within 100 ms of playback ending or being interrupted by barge-in or a stop phrase.

### Requirement 11: Epistemic Verification and Belnap Aggregation

**User Story:** As a user auditing an answer, I want each claim's derivation computed from its cited evidence and combined so that conflicts always surface, so that fluent text cannot hide weak or contradictory support.

#### Acceptance Criteria

1. WHEN a CSP contains `audit_claims`, THE Jev_Core SHALL assign each claim an EpistemicDerivation from the claim statement and the verbatim text of its cited ProvenanceSpans, replacing the derivation drafted by the LLM, with precedence CONFLICT_DETECTED set by the Allen_Verifier under Requirement 12 over SPECULATIVE_EXTRAPOLATION set under criterion 2 or 7 over the results of criteria 3, 4, and 6.
2. IF the Jev_Core entailment probability for a claim and one of its cited spans is below 0.50, THEN THE Jev_Core SHALL remove that span from the claim's `cited_span_ids`, evaluate criteria 3, 4, and 6 against the remaining cited spans, and, if no cited span remains, set the claim derivation to SPECULATIVE_EXTRAPOLATION unless the derivation is CONFLICT_DETECTED.
3. WHEN the atomic propositions of a claim are a subset of the propositions of a single cited span, THE Jev_Core SHALL set the claim derivation to DIRECT_EXTRACTION.
4. WHEN the atomic propositions of a claim are a subset of the union of two or more cited spans and of no single cited span, THE Jev_Core SHALL set the claim derivation to MULTI_HOP_INFERENCE.
5. IF the Jev_Core is unavailable or returns no derivation for a claim, THEN THE CSP_Pipeline SHALL set that claim's derivation to SPECULATIVE_EXTRAPOLATION unless it is CONFLICT_DETECTED, and continue releasing the CSP.
6. WHEN the atomic propositions of a claim partially overlap the union of its cited spans' propositions, THE Jev_Core SHALL set the claim derivation to SPECULATIVE_EXTRAPOLATION.
7. IF the propositions of a cited span are disjoint from the propositions of the claim, THEN THE Jev_Core SHALL remove that span from the claim's `cited_span_ids` before the CSP is released and, if no cited span remains, set the claim derivation to SPECULATIVE_EXTRAPOLATION unless the derivation is CONFLICT_DETECTED.
8. THE Belnap_Verifier SHALL map each claim `derivation` and each node `epistemic_type` as DIRECT_EXTRACTION → T, SPECULATIVE_EXTRAPOLATION → ⊥, and CONFLICT_DETECTED → ⊤, and map a node whose `epistemic_type` is MULTI_HOP_INFERENCE to T.
9. THE Belnap_Verifier SHALL map a MULTI_HOP_INFERENCE claim to the knowledge-order meet ⊗_k of the criterion 8 values of its inference path, defined as the non-MULTI_HOP_INFERENCE claims and the `visual_topology` nodes that share at least one `span_id` with the claim's `cited_span_ids`, and to ⊥ when the path is empty.
10. THE Belnap_Verifier SHALL set `dominant_derivation` to the knowledge-order join ⊕_k of the Belnap values of all claims and all `visual_topology` nodes, converted back as ⊤ → CONFLICT_DETECTED, ⊥ → SPECULATIVE_EXTRAPOLATION, and T → DIRECT_EXTRACTION when every T contributor is DIRECT_EXTRACTION and MULTI_HOP_INFERENCE otherwise.
11. THE Belnap_Verifier SHALL produce CONFLICT_DETECTED only from the value ⊤.
12. WHEN a CSP has no claims and no nodes, THE Belnap_Verifier SHALL set `dominant_derivation` to SPECULATIVE_EXTRAPOLATION.
13. FOR ALL Belnap values x, x ⊕_k ⊤ SHALL equal ⊤ (conflict absorption).
14. FOR ALL lists of claims and nodes, every permutation of the list SHALL produce the same `dominant_derivation` (commutativity and associativity of ⊕_k).
15. FOR ALL lists of claims and nodes in which no claim `derivation` and no node `epistemic_type` is CONFLICT_DETECTED, `dominant_derivation` SHALL NOT be CONFLICT_DETECTED (no conflict from ⊥ or T).
16. THE CAPME SHALL preserve CONFLICT_DETECTED on every claim, node, and `dominant_derivation` across every learning update, preference rule, feedback event, and approval decision, and change it only through Allen_Verifier reclassification under Requirement 12 criterion 10.

### Requirement 12: Bi-Temporal Conflict Detection

**User Story:** As a user, I want CAPME to tell genuine contradictions apart from facts that changed over time, so that an old value is shown as history rather than flagged as a conflict.

#### Acceptance Criteria

1. WHEN a CSP's `provenance_ledger` contains two or more ProvenanceSpans with the same (`entity_key`, `claim_predicate`), THE Allen_Verifier SHALL compute, for each pair of those spans, the Allen relation between their valid-time intervals [`valid_from`, `valid_to`).
2. THE Allen_Verifier SHALL treat an absent `valid_from` as −∞ and an absent `valid_to` as +∞.
3. IF a ProvenanceSpan has both `valid_from` and `valid_to` and `valid_from` ≥ `valid_to`, THEN THE CSP_Pipeline SHALL reject the CSP as a SYSTEM_ERROR of kind SCHEMA_FAILURE.
4. WHEN the two spans have different `value` and the relation is in {o, oi, s, si, d, di, f, fi, =}, THE Allen_Verifier SHALL mark the claims citing those spans CONFLICT_DETECTED, set each `visual_topology` node citing those spans to `epistemic_type` CONFLICT_DETECTED and `status` CONFLICT, and set `has_unresolved_conflict` to true.
5. WHEN the two spans have different `value` and the relation is in {<, >, m, mi}, THE Allen_Verifier SHALL classify the pair as TEMPORAL_EVOLUTION and add a `precedes` edge from each `visual_topology` node citing the earlier span to each node citing the later span, adding no edge when `visual_topology` is absent or either span is cited by no node.
6. WHEN the two spans have the same `value`, THE Allen_Verifier SHALL classify the pair as CONSISTENT.
7. FOR ALL span pairs sharing (`entity_key`, `claim_predicate`), THE Allen_Verifier SHALL assign exactly one of CONFLICT_DETECTED, TEMPORAL_EVOLUTION, or CONSISTENT (classification completeness).
8. THE Allen_Verifier SHALL classify each span pair within 1 ms at the 99th percentile.
9. WHILE `has_unresolved_conflict` is true, THE CSP_Pipeline SHALL set `earcon_cue` to ALERT_CONFLICT.
10. WHEN a ProvenanceSpan is added for the same (`entity_key`, `claim_predicate`) as a pair classified CONFLICT_DETECTED, THE Allen_Verifier SHALL reclassify every pair for that key and set `has_unresolved_conflict` to false only if no pair remains classified CONFLICT_DETECTED.

### Requirement 13: Deterministic Mutation Risk Gate

**User Story:** As a user approving changes by voice while moving, I want risk decided by deterministic rules and high-risk changes held for my desk, so that a misheard "yes" can never execute a dangerous change.

#### Acceptance Criteria

1. WHEN a CSP contains a `hitl_proposal`, THE Jev_Core SHALL assign a `risk_tier` ∈ {NONE, LOW, MEDIUM, HIGH_CRITICAL} and a `reversible` probability in [0, 1].
2. IF `reversible` is below 0.95, THEN THE Jev_Core SHALL raise the `risk_tier` to at least MEDIUM.
3. IF the `target_scope` intersects any configured Critical_Scope, THEN THE Jev_Core SHALL set the `risk_tier` to HIGH_CRITICAL.
4. IF the Jev_Core is unavailable or exceeds its Requirement 21 timeout, THEN THE Mutation_Risk_Gate SHALL set the `risk_tier` to HIGH_CRITICAL.
5. THE Jev_Core SHALL compute `risk_tier` and `reversible` from the HITL_Proposal fields only, so that the same HITL_Proposal yields the same `risk_tier` for every AffectEstimate, urgency, and mood input.
6. THE Mutation_Risk_Gate SHALL route each HITL_Proposal by deterministic code with no model call.
7. THE Mutation_Risk_Gate SHALL set `allowed_surfaces` in `hitl.request` to [DESKTOP_DIFF] for HIGH_CRITICAL, [VOICE, TAP, DESKTOP_DIFF] for MEDIUM and LOW, and [] for NONE.
8. WHILE the Cognitive_Mode is MODE_1_KINETIC or MODE_2_GLANCEABLE, WHEN a HIGH_CRITICAL HITL_Proposal arrives, THE Mutation_Risk_Gate SHALL defer the HITL_Proposal to the Continuity_Ledger with `defer_reason` HIGH_CRITICAL_DEFERRED and speak "Pinned for desk — high-risk change queued".
9. IF an APPROVE `hitl.answer` for a HIGH_CRITICAL HITL_Proposal has a `surface` other than DESKTOP_DIFF, arrives on any connection other than a Desktop_Client connection whose Render_Cell is DEEP_AUDIT_DESKTOP, or has a `confirmation_step` that does not record the confirm action of the side-by-side split diff modal, THEN THE Mutation_Risk_Gate SHALL reject the answer, execute no mutation, keep the HITL_Proposal deferred in the Continuity_Ledger, and send a `notice` indicating the approval was rejected.
10. FOR ALL HIGH_CRITICAL HITL_Proposals and all sequences of `hitl.answer` events, THE Mutation_Risk_Gate SHALL execute the HITL_Proposal only after an APPROVE that meets none of the rejection conditions of criterion 9, so that no VOICE or TAP answer, single or repeated, executes a HIGH_CRITICAL HITL_Proposal.
11. WHEN a MEDIUM HITL_Proposal is answered by voice, THE Mutation_Risk_Gate SHALL require the Double_Confirmation_Dialogue: read the request, receive a first yes, read back the change, and receive a second yes in a user turn whose `turn_seq` is greater than that of the first yes and that begins after the read-back ends.
12. WHILE a Double_Confirmation_Dialogue is in progress, THE Mutation_Risk_Gate SHALL ignore every Transcript with `during_bot` = true or received while the bot is speaking.
13. WHEN a LOW HITL_Proposal receives a single verbal approve, THE Mutation_Risk_Gate SHALL execute the HITL_Proposal.
14. WHEN a LOW or MEDIUM HITL_Proposal receives an APPROVE `hitl.answer` with `surface` TAP or DESKTOP_DIFF from a Render_Cell that renders visual components, THE Mutation_Risk_Gate SHALL execute the HITL_Proposal.
15. WHEN a NONE HITL_Proposal arrives, THE Mutation_Risk_Gate SHALL execute the HITL_Proposal without an approval prompt.
16. IF no `hitl.answer` arrives within 60 s of the `hitl.request`, or a Double_Confirmation_Dialogue receives no second yes within 60 s of the read-back ending, THEN THE Mutation_Risk_Gate SHALL defer the HITL_Proposal to the Continuity_Ledger with `defer_reason` APPROVAL_TIMEOUT and execute no mutation.
17. WHEN a DECLINE `hitl.answer` is received, THE Mutation_Risk_Gate SHALL cancel the HITL_Proposal and write a Continuity_Ledger entry with status DECLINED.
18. IF a `hitl.answer` arrives for a HITL_Proposal that has already been executed or declined, THEN THE Mutation_Risk_Gate SHALL discard the answer, execute no further mutation, and send a `notice` indicating the proposal is already decided.
19. IF the Mutation_Risk_Gate is unavailable, THEN THE CAPME_Bridge SHALL defer the HITL_Proposal to the Continuity_Ledger with `defer_reason` GATE_UNAVAILABLE and execute no mutation.

### Requirement 14: Continuity_Ledger and Pin for Desk

**User Story:** As a user who defers decisions while moving, I want every pinned or deferred item kept until I resolve it at my desk, so that nothing raised in a voice session is lost or decided twice.

#### Acceptance Criteria

1. THE Continuity_Ledger SHALL store each entry with the fields `entry_id` (version-4 UUID), `message_id` (null only when `defer_reason` is CALIBRATION_QUESTION), `proposal_id` (nullable), `bluf_headline` (holding the question text when `defer_reason` is CALIBRATION_QUESTION), `csp_ref` (null only when `defer_reason` is CALIBRATION_QUESTION), `status`, `defer_reason` (a Defer_Reason, nullable), `voice_note_transcript` (nullable), `created_at`, and `resolved_at` (nullable).
2. THE Continuity_Ledger SHALL set `status` to exactly one of PINNED_UNRESOLVED, RESOLVED, SUPERSEDED, or DECLINED, and record the cause of a deferral only in `defer_reason`.
3. THE Continuity_Ledger SHALL store every entry in Memory_Tier L3.
4. IF a write to Memory_Tier L3 for an entry creation or status change fails, THEN THE Continuity_Ledger SHALL leave the stored entry exactly as it was before the write, and THE CAPME_Bridge SHALL send a `notice` with code LEDGER_WRITE_FAILED and no `ledger.update` event for that change.
5. WHEN the Voice_Intent_Resolver dispatches PIN_FOR_DESK or the user activates a "Pin for Desk" control, THE Continuity_Ledger SHALL create an entry for the most recently released CSP of the session with status PINNED_UNRESOLVED, `defer_reason` USER_PIN, and `proposal_id` set to that CSP's HITL_Proposal if one is awaiting a decision, or null otherwise.
6. IF an entry creation under criterion 5 or 7 is requested for a `message_id` that already has a PINNED_UNRESOLVED entry, THEN THE Continuity_Ledger SHALL create no new entry and keep the existing entry unchanged.
7. WHEN a HITL_Proposal is deferred under Requirement 13 criterion 8, 16, or 19, THE Continuity_Ledger SHALL create an entry with status PINNED_UNRESOLVED and the `defer_reason` named in that criterion.
8. WHEN an entry is created from a voice turn and the Jev_Core `contains_pin_memo` Score for that Transcript is 0.70 or higher, THE Continuity_Ledger SHALL store the Transcript text in `voice_note_transcript`.
9. WHEN a new user turn arrives and the Jev_Core `pin_superseded_by_turn` Score for a PINNED_UNRESOLVED entry and that turn is 0.90 or higher, THE Continuity_Ledger SHALL set the entry status to SUPERSEDED and set `resolved_at`.
10. WHEN the HITL_Proposal of a PINNED_UNRESOLVED entry is approved through a surface in its `allowed_surfaces` and executed by the Mutation_Risk_Gate under Requirement 13, or the user marks the entry resolved in the Desktop_Client, THE Continuity_Ledger SHALL set the entry status to RESOLVED and set `resolved_at`.
11. WHEN a DECLINE `hitl.answer` is received for the HITL_Proposal of a PINNED_UNRESOLVED entry, THE Continuity_Ledger SHALL set the entry status to DECLINED and set `resolved_at`.
12. THE Continuity_Ledger SHALL retain each PINNED_UNRESOLVED entry across sessions and backend restarts until the entry status becomes RESOLVED, SUPERSEDED, or DECLINED.
13. THE Continuity_Ledger SHALL permit status transitions only from PINNED_UNRESOLVED to RESOLVED, SUPERSEDED, or DECLINED.
14. IF a status change is requested for an entry whose status is RESOLVED, SUPERSEDED, or DECLINED, THEN THE Continuity_Ledger SHALL reject the change and keep the entry unchanged.
15. WHEN a Desktop_Client connects, THE CAPME_Bridge SHALL send each PINNED_UNRESOLVED entry to that Desktop_Client as one `ledger.update` event per entry, with HIGH_CRITICAL_DEFERRED entries first and entries within each group in ascending `created_at` order.
16. WHEN a Continuity_Ledger entry is created or its status changes, THE CAPME_Bridge SHALL send a `ledger.update` event carrying the entry.
17. FOR ALL sequences of status-change requests, each Continuity_Ledger entry SHALL change status at most once after creation, and an entry in RESOLVED, SUPERSEDED, or DECLINED SHALL keep that status (terminal-state invariant).

### Requirement 15: Kinetic Voice Intent Resolution

**User Story:** As a user speaking commands while running, I want my words mapped to the right action or a short clarification, so that a misheard phrase never triggers the wrong action.

#### Acceptance Criteria

1. WHEN a Transcript with `during_bot` = false arrives and was not handled as a stop under Requirement 4 criterion 6, THE Voice_Intent_Resolver SHALL make one batched Jev_Core call that evaluates the `kinetic_voice_intent` Choice over the option set {EXPAND_WHY, READ_SOURCE, PIN_FOR_DESK, APPROVE_PROPOSAL, DECLINE_PROPOSAL, INLINE_FEEDBACK, SET_MODE, UNRECOGNIZED_NOISE} united with the `mapped_action_id` values of the `grammar_triggers` of the active CSP, and the Bool `is_new_request` (whether the Transcript is a new question or request rather than a command), where the active CSP is the most recently released CSP of the session, and no `mapped_action_id` values are added when no CSP has been released.
2. WHEN the highest option probability of `kinetic_voice_intent` is 0.80 or higher, THE Voice_Intent_Resolver SHALL dispatch the action of that option.
3. IF the highest option probability of `kinetic_voice_intent` is below 0.80, THEN THE Voice_Intent_Resolver SHALL apply `is_stop_phrase()` and then `is_digest_request()` to the Transcript, and dispatch `control` action stop if `is_stop_phrase()` returns true, or else re-speak the active CSP's `bluf_headline` and `voice_options_prompt` through `VoiceGateway.say` if `is_digest_request()` returns true.
4. IF neither matcher in criterion 3 returns true and the `is_new_request` probability is 0.80 or higher, THEN THE Voice_Intent_Resolver SHALL start a new user turn with the Transcript text under Requirement 2.
5. IF neither matcher in criterion 3 returns true and the `is_new_request` probability is below 0.80, THEN THE Voice_Intent_Resolver SHALL speak "Say again?" through `VoiceGateway.say` and treat a Transcript arriving within 5 s after that clarification ends as a retry of the same turn.
6. IF the retry Transcript of criterion 5 also resolves to no dispatched action, THEN THE Voice_Intent_Resolver SHALL discard it without a spoken response, so that at most one "Say again?" is spoken per user turn.
7. IF the Jev_Core call of criterion 1 returns an error or exceeds its timeout from Requirement 21, THEN THE Voice_Intent_Resolver SHALL apply the matchers of criterion 3 and, if neither matcher returns true, start a new user turn with the Transcript text under Requirement 2.
8. WHEN a Transcript with `during_bot` = true arrives, THE Voice_Intent_Resolver SHALL discard the Transcript unless `is_stop_phrase()` returns true, in which case Requirement 4 criterion 6 applies.
9. WHEN the Voice_Intent_Resolver dispatches UNRECOGNIZED_NOISE, THE Voice_Intent_Resolver SHALL discard the Transcript without a spoken response.
10. WHEN the Voice_Intent_Resolver dispatches APPROVE_PROPOSAL, THE Voice_Intent_Resolver SHALL pass a `hitl.answer` with decision APPROVE and surface VOICE to the Mutation_Risk_Gate for handling under Requirement 13 and execute no mutation itself.
11. WHEN the Voice_Intent_Resolver dispatches DECLINE_PROPOSAL, THE Voice_Intent_Resolver SHALL pass a `hitl.answer` with decision DECLINE and surface VOICE to the Mutation_Risk_Gate for handling under Requirement 13 criterion 17.
12. IF the Voice_Intent_Resolver dispatches EXPAND_WHY, READ_SOURCE, or PIN_FOR_DESK while no CSP is active, or APPROVE_PROPOSAL or DECLINE_PROPOSAL while no HITL_Proposal is awaiting a decision, THEN THE Voice_Intent_Resolver SHALL speak a response of at most 8 words stating that nothing is pending and dispatch no action.
13. WHEN the Voice_Intent_Resolver dispatches SET_MODE, THE Voice_Intent_Resolver SHALL pass the requested Cognitive_Mode to the Mode_Detector as a manual selection under Requirement 5 criterion 1.
14. WHEN the Voice_Intent_Resolver dispatches INLINE_FEEDBACK, THE Voice_Intent_Resolver SHALL pass the Transcript to the Feedback_Router for handling under Requirement 17.
15. THE Voice_Intent_Resolver SHALL dispatch each Transcript within the dispatch budget at the 95th percentile, measured from Transcript arrival at the `VoiceGateway.on_transcript` callback to dispatch, where the dispatch budget is 800 ms WHERE `CAPME_ENV` is `dev` or `test` and 150 ms WHERE `CAPME_ENV` is `prod`.
16. WHEN the Voice_Intent_Resolver starts a new user turn under criterion 4 or criterion 7, THE CSP_Pipeline SHALL treat the resulting HITL_Proposals exactly as any other turn, so that a new turn executes no mutation without the Mutation_Risk_Gate.

### Requirement 16: Affect Estimation and Privacy Perimeter

**User Story:** As a user, I want my physical state computed on my phone, only a summary sent to the backend, and my text read only from what I already send, so that CAPME adapts to me without collecting my raw sensor data.

#### Acceptance Criteria

1. THE Affect_Estimator SHALL compute Arousal_phys, Fatigue_cog, and the timing, retry, and barge-in parts of Frustration_ui and Urgency_task on the Android_App from on-phone motion sensors, interaction timings, and retry and barge-in counts, using deterministic formulas defined in design.md with no classifier call, and produce an AffectEstimate together with `confidence` ∈ [0, 1] and `updated_at` (epoch milliseconds).
2. WHILE a session is active, THE Affect_Estimator SHALL produce a new AffectEstimate at least once every 10 s, and THE Android_App SHALL send a `mode.state` event carrying it within 500 ms of its `updated_at`.
3. THE Affect_Estimator SHALL produce each AffectEstimate within 15 ms at the 95th percentile on a reference device with a Snapdragon 7-series or newer system-on-chip.
4. THE Android_App SHALL keep raw biometric, motion, and behavioural telemetry on the phone and transmit affect data only as the AffectEstimate with `confidence` and `updated_at` in the `affect` field of `mode.state` events.
5. THE Android_App SHALL stream speech audio to the backend for ASR through the Audio_Transport, and this speech audio stream is outside the privacy perimeter of criterion 4.
6. IF the `confidence` of an estimate is below 0.40, THEN THE Android_App SHALL send `affect` as null in the `mode.state` event.
7. WHEN a `text.input` event or a Transcript arrives, THE Jev_Core SHALL evaluate in one batched call the Bool `is_semantic_reask` and the Choice `message_stance` ∈ {VENTING, ASKING, DECIDING, EXPLICIT_STANCE_CMD}, with a state containing the new text and the previous 3 user inputs of the session.
8. THE Jev_Core SHALL build the state of the criterion 7 call only from `text.input` payloads and ASR Transcripts that the CAPME_Bridge has received.
9. WHEN the criterion 7 call returns, THE CAPME SHALL form the effective AffectEstimate from the latest phone AffectEstimate by adding 0.25 to Frustration_ui when the `is_semantic_reask` probability is 0.75 or higher, adding 0.30 to Frustration_ui when `message_stance` is VENTING, and adding 0.20 to Urgency_task when `message_stance` is DECIDING, capping each component at 1.0.
10. IF the latest phone AffectEstimate is null, THEN THE CAPME SHALL apply the text-based adjustments of criterion 9 to a zero vector with `confidence` 0.5, so that text evidence alone can raise Frustration_ui and Urgency_task while Arousal_phys and Fatigue_cog stay 0.
11. IF the criterion 7 call returns an error or exceeds its call-site timeout, THEN THE CAPME SHALL use the latest phone AffectEstimate unchanged as the effective AffectEstimate.
12. THE CAPME SHALL use the effective AffectEstimate as the latest AffectEstimate in every backend component.
13. IF the latest AffectEstimate held by the backend has an `updated_at` more than 30 s before the current backend time, THEN THE CAPME SHALL treat the latest AffectEstimate as null.
14. WHEN a skip signal (a stop-phrase or barge-in Transcript received during playback of a `bluf_headline`) is recorded as negative salience evidence, THE Feedback_Router SHALL scale the negative update weight by w_skip = max(0, 1 − Arousal_phys^1.5) using the latest AffectEstimate, and use w_skip = 1 when the latest AffectEstimate is null.
15. THE Mutation_Risk_Gate SHALL exclude the AffectEstimate from every input to `risk_tier` and `allowed_surfaces`, consistent with Requirement 13 criterion 5.

### Requirement 17: Feedback Routing and Epistemic Firewall

**User Story:** As a user giving feedback, I want style feedback to change only style and correctness feedback to change only calibration, so that my approval of a format can never alter what CAPME reports as true.

#### Acceptance Criteria

1. THE Wire_Protocol SHALL define the `feedback.event` payload as {`message_id`, `element_ref`, `target` ∈ {PRESENTATION, SELECTION, KNOWLEDGE, CORRECTNESS}, `kind` ∈ {TOO_LONG, TOO_SHORT, WRONG_TIME, WRONG_MODE, NOT_USEFUL, MISSED_ITEM, ALREADY_KNEW, WRONG}, `scope` ∈ {THIS_ONCE, THIS_CONTEXT, ALWAYS}, `strength` ∈ {MILD, STRONG}, `knob`}, where `message_id` is the `message_id` of the CSP the feedback is about; `element_ref` is null or {`element_kind` ∈ {CLAIM, NODE, MATRIX_ATTRIBUTE}, `element_key`}, with `element_key` being the zero-based index into that CSP's `audit_claims` for CLAIM, a `visual_topology` node `id` for NODE, or a `comparative_matrix` attribute `priority_rank` for MATRIX_ATTRIBUTE; and `knob` ∈ {headline_words, option_count, detail_depth, pacing} is required when `target` is PRESENTATION and null otherwise.
2. IF a `feedback.event` names a `message_id` absent from the CSP history, carries an `element_ref` that identifies no claim, node, or matrix attribute of that CSP, or has `target` CORRECTNESS with an `element_ref` that is null or whose `element_kind` is not CLAIM or NODE, THEN THE Feedback_Router SHALL reject the event and apply no policy or calibration change, and THE CAPME_Bridge SHALL send a `notice` with code INVALID_PAYLOAD.
3. WHEN natural-language feedback is received, THE Jev_Core SHALL classify the feedback into a `feedback.event` payload as defined in criterion 1, with `message_id` set to the `message_id` of the most recently released CSP of the session.
4. THE Feedback_Router SHALL route each `feedback.event` to exactly one destination: PRESENTATION to the self-evolution layer L1 stance policy, SELECTION to the self-evolution layer L2 salience policy, KNOWLEDGE to the PersonalKnowledgeModel, and CORRECTNESS to the self-evolution layer L5 truth calibration.
5. WHEN the Feedback_Router processes a CORRECTNESS event, THE Feedback_Router SHALL leave the stance policy and the salience policy unchanged.
6. WHEN the Feedback_Router processes a PRESENTATION, SELECTION, or KNOWLEDGE event, THE Feedback_Router SHALL leave every EpistemicDerivation, ProvenanceSpan, `has_unresolved_conflict` flag, and confidence value unchanged.
7. WHEN the Feedback_Router applies an event whose `scope` is THIS_ONCE, THE Feedback_Router SHALL store the adjustment as a session override in Memory_Tier L1 and discard the override when the session ends.
8. WHEN the Feedback_Router applies an event whose `scope` is THIS_CONTEXT, THE Feedback_Router SHALL update the policy entry for the (Cognitive_Mode, Android activity-recognition state) pair active when the event was received, using the activity-recognition state UNKNOWN when no Android activity-recognition state is available.
9. WHEN the Feedback_Router applies an event whose `scope` is ALWAYS, THE Feedback_Router SHALL write a pinned rule, through the Android_App under the Requirement 20 sync rule, that the statistical learners of Requirement 18 leave unchanged.
10. THE Feedback_Router SHALL apply a MILD event as evidence of magnitude 1 and a STRONG event as evidence of magnitude 3, in the direction set by `kind`.
11. WHEN an explicit feedback adjustment is applied, THE CAPME SHALL deliver a confirmation of at most 12 words within 2 s: spoken through `VoiceGateway.say` while the Render_Cell is KINETIC_MOBILE, KINETIC_DESKTOP, GLANCEABLE_MOBILE, or GLANCEABLE_DESKTOP, and on-screen while the Render_Cell is DEEP_AUDIT_MOBILE or DEEP_AUDIT_DESKTOP.
12. WHEN an explicit feedback adjustment is applied, THE Feedback_Router SHALL write a Policy_Evolution_Diff entry whose revert action restores the prior policy value in one step.
13. FOR ALL PRESENTATION, SELECTION, and KNOWLEDGE events, the truth-bearing state (derivations, provenance, conflict flags, and confidence values) before processing SHALL equal the truth-bearing state after processing (firewall invariant).
14. FOR ALL explicit adjustments, applying the adjustment and then its Policy_Evolution_Diff revert SHALL produce a policy equal to the policy before the adjustment (round-trip property).

### Requirement 18: Layered Self-Evolution (L1–L5)

**User Story:** As a user, I want CAPME to learn how I like information presented while keeping truth-bearing content governed only by verified calibration, so that personalisation never weakens accuracy.

#### Acceptance Criteria

1. THE CAPME SHALL learn the self-evolution layer L1 presentation stance with a linear Thompson sampling contextual bandit.
2. FOR ALL bandit states and contexts, THE CAPME SHALL select a layer L1 headline length within [12, 32] words, with the affect ceiling of Requirement 10 criterion 2 applied on top.
3. THE CAPME SHALL update the self-evolution layer L2 `criticality_weight` and `priority_rank` priors by offline batch updates only.
4. WHEN a layer L2 batch update is proposed, THE CAPME SHALL replay the logged CSPs of the previous 30 days and activate the update only if the replayed recall of items later flagged MISSED_ITEM is greater than or equal to the recall under the current priors.
5. IF the 30-day replay window of criterion 4 contains no item flagged MISSED_ITEM, THEN THE CAPME SHALL keep the current layer L2 priors and leave the proposed update inactive.
6. THE PersonalKnowledgeModel SHALL compute the familiarity of each concept k as F_k(t) = F_k(t_0) · e^(−λ_k · Δt), where F_k(t_0) ∈ [0, 1], Δt is the number of days since the concept was last referenced in a released CSP or a KNOWLEDGE `feedback.event`, λ_core = 0.002/day, λ_arch = 0.015/day, and λ_transient = 0.055/day.
7. WHEN a CSP request references a concept whose F_k(t) is below 0.50 or that is absent from the PersonalKnowledgeModel, THE CSP_Pipeline SHALL include in the request sent through the LLM_Provider an instruction that names the concept and asks for a definition of at most 25 words.
8. THE CAPME SHALL version each self-evolution layer L4 prompt and exemplar set, activate a new version only after every check in the layer L4 regression suite passes, and keep the active version unchanged when any check fails.
9. THE CAPME SHALL include in the layer L4 regression suite a check that every input containing a CONFLICT_DETECTED claim or node yields `dominant_derivation` CONFLICT_DETECTED, and a check that every `bluf_headline` contains 12 to 32 words.
10. THE CAPME SHALL limit self-evolution layer L5 learning to isotonic-regression calibration of Jev_Core probabilities and record the Brier score of each calibration version on its verified-outcome labels.
11. WHEN a new layer L5 calibration version is produced, THE CAPME SHALL activate it only if its Brier score on verified-outcome labels held out from its fitting is less than or equal to the Brier score of the active version on the same labels.
12. THE CAPME SHALL take layer L5 labels only from verified outcomes: an operator-marked WRONG claim with a correction, or a recorded incident or rollback for a risk decision.
13. IF a candidate layer L5 label derives from an approve or decline decision or from presentation feedback, THEN THE CAPME SHALL discard the label.
14. THE CAPME SHALL retain the 3 previous versions of every learned artifact in layers L1 to L5 and support rollback to the immediately previous version in one step.

### Requirement 19: Calibration Question Budget and Preference Reconciliation

**User Story:** As a user, I want CAPME to ask me about my preferences rarely and only when I am calm, so that calibration never interrupts me when I am busy or stressed.

#### Acceptance Criteria

1. THE CAPME SHALL ask at most 2 proactive calibration questions per calendar day in the user's configured time zone, counting a question when it is spoken or displayed, and not when it is discarded or stored in the Continuity_Ledger.
2. WHILE the latest AffectEstimate is non-null and has Arousal_phys > 0.55, Frustration_ui > 0.40, or Urgency_task > 0.60, THE CAPME SHALL discard each candidate proactive calibration question without asking or storing it, overriding criterion 3.
3. WHILE the Cognitive_Mode is MODE_1_KINETIC, WHEN a candidate calibration question is generated, THE Continuity_Ledger SHALL store the question as an entry with status PINNED_UNRESOLVED and `defer_reason` CALIBRATION_QUESTION.
4. WHEN the Jev_Core `behavior_contradicts_preference` Score is 0.85 or higher on each of 5 or more consecutive turns in which the same stated pinned rule was applied, THE Continuity_Ledger SHALL create one entry with status PINNED_UNRESOLVED and `defer_reason` CALIBRATION_QUESTION holding a reconciliation prompt that states the observed counts and the proposed change (for example "You expanded 8 of the last 10 diagrams. Show 4 nodes by default?").
5. WHILE a reconciliation prompt for a stated rule is unresolved, THE CAPME SHALL queue no further reconciliation prompt for that rule.
6. THE CAPME SHALL keep each stated pinned rule unchanged until the user accepts a reconciliation prompt for that rule.
7. WHEN the user accepts a reconciliation prompt, THE CAPME SHALL apply the proposed change, write a Policy_Evolution_Diff entry for the change, and set the prompt's Continuity_Ledger entry to RESOLVED.
8. WHEN the user declines a reconciliation prompt, THE CAPME SHALL keep the stated pinned rule unchanged, set the prompt's Continuity_Ledger entry to DECLINED, and reset the consecutive-turn count of criterion 4 for that rule to 0.

### Requirement 20: Memory Tiers

**User Story:** As a CAPME developer, I want each kind of data to live in one defined tier with a known latency, so that storage, retention, and retrieval behave predictably.

#### Acceptance Criteria

1. THE CAPME SHALL store the current CSP, Cognitive_Mode, AffectEstimate, and THIS_ONCE overrides in Memory_Tier L1, held separately on the Android_App and the backend, and clear Memory_Tier L1 when the session ends.
2. THE Android_App SHALL store the PersonalKnowledgeModel JSON and pinned ALWAYS rules in Memory_Tier L2 so that both survive an Android_App restart.
3. WHEN the Android_App connects to the CAPME_Bridge, and WHEN the PersonalKnowledgeModel or a pinned ALWAYS rule changes in Memory_Tier L2, THE Android_App SHALL send a full snapshot of the PersonalKnowledgeModel and the pinned ALWAYS rules to the backend as a `pkm.snapshot` event within 1 s.
4. THE backend SHALL hold the latest snapshot as a read-only copy, replace it whole on each new snapshot, and send every backend-originated change (KNOWLEDGE events under Requirement 17 criterion 4, ALWAYS rules under Requirement 17 criterion 9, and accepted reconciliation prompts under Requirement 19 criterion 7) to the Android_App as a `pkm.change` event, the Android_App's Memory_Tier L2 copy being authoritative.
5. IF the backend holds no snapshot, THEN THE CAPME SHALL treat the PersonalKnowledgeModel and the set of pinned ALWAYS rules as empty in every backend component.
6. THE CAPME SHALL store the Continuity_Ledger, CSP history, Policy_Evolution_Diff entries, staged policy changes, and the Wire_Protocol journal in Memory_Tier L3.
7. THE CAPME SHALL store bi-temporal ProvenanceSpans, salience priors, and Jev_Core decision telemetry in Memory_Tier L4.
8. THE CAPME SHALL assign each data item exactly one home Memory_Tier, and the backend read-only snapshot of Memory_Tier L2 data is a replica, not a home tier.
9. THE CAPME SHALL complete reads and writes within these 95th-percentile latencies: backend Memory_Tier L1 within 5 ms, Memory_Tier L3 within 50 ms, and Memory_Tier L4 within 200 ms on the backend reference hardware defined in design.md; Android_App Memory_Tier L1 within 5 ms and Memory_Tier L2 within 20 ms on the reference device of Requirement 16 criterion 3.
10. WHEN a PersonalKnowledgeModel item is read or promoted between Memory_Tiers, THE PersonalKnowledgeModel SHALL apply the forgetting decay of Requirement 18 criterion 6 before returning or promoting the item.

### Requirement 21: Jev_Classifier Interface and tev1 via Ollama

**User Story:** As a CAPME developer, I want one classifier interface with typed primitives, declared timeouts, and safe defaults, so that every classification is auditable and a classifier failure always falls back to the safe outcome.

#### Acceptance Criteria

1. THE Jev_Classifier SHALL provide a Choice primitive that returns a probability distribution over a closed option set whose probabilities sum to 1 within ±1e-6.
2. THE Jev_Classifier SHALL provide a Score primitive that returns a continuous value in [0, 1] and a probability distribution over discrete levels.
3. THE Jev_Classifier SHALL provide a Bool primitive that returns `probability_true` in [0, 1].
4. THE Jev_Classifier SHALL attach `confidence` in [0, 1] and `model_version` to every result.
5. WHEN a call carries a batch of questions over one input state, THE Jev_Classifier SHALL evaluate the batch in that single call and return one result per question in request order.
6. IF a batch call returns an error or exceeds the call-site timeout, THEN THE calling component SHALL apply the call-site safe default to every question in the batch.
7. WHERE `CAPME_ENV` is `dev` or `test`, THE Jev_Classifier SHALL send every call to Ollama's `/v1/systemone` endpoint at `OLLAMA_HOST` with model `tev1`.
8. IF `CAPME_ENV` is `dev` or `test` and a hosted Jev provider is configured, THEN THE CAPME SHALL refuse to start and report the conflicting setting.
9. WHERE `CAPME_ENV` is `prod`, THE Jev_Classifier SHALL use the provider and model named by `JEV_PROVIDER` and `JEV_MODEL`, defaulting to Ollama and `tev1`.
10. THE Jev_Classifier SHALL map Bool to the API type `noul`, and SHALL normalize a Score answer from its level index s on an n-level scale to s / (n − 1) in [0, 1] before returning it.
11. THE Jev_Classifier SHALL record `model_version` as the model name and the Ollama model digest.
12. WHEN the CAPME backend starts, THE Jev_Classifier SHALL send a warm-up call to `tev1` with an Ollama keep-alive of at least 30 minutes, and THE CAPME_Bridge SHALL report the classifier as not ready until the warm-up call succeeds.
13. WHILE the Jev_Classifier is not ready, THE calling component SHALL apply its call-site safe default without sending the call.
14. IF Ollama is unreachable or `tev1` is not installed at startup, THEN THE CAPME SHALL start, report the Jev_Classifier as not ready with the reason, and apply call-site safe defaults until a retried warm-up (every 30 s) succeeds.
15. THE CAPME SHALL declare a timeout and a safe default for every Jev_Classifier call site.
16. THE CAPME SHALL apply these Jev_Classifier call-site timeouts, configurable per environment: WHERE `CAPME_ENV` is `dev` or `test` — Mutation_Risk_Gate 1000 ms, Voice_Intent_Resolver 600 ms, and every other call site 1000 ms; WHERE `CAPME_ENV` is `prod` — Mutation_Risk_Gate 150 ms, Voice_Intent_Resolver 100 ms, and every other call site the value declared in design.md, each overridable by configuration.
17. IF a Jev_Classifier call returns an error or exceeds the call-site timeout of criterion 16, THEN THE calling component SHALL apply the call-site safe default: Mutation_Risk_Gate → `risk_tier` HIGH_CRITICAL and `reversible` 0.0; Voice_Intent_Resolver → matchers, then a new user turn when neither matcher returns true (Requirement 15); claim derivation → SPECULATIVE_EXTRAPOLATION; span entailment → probability 0.0, so the citation is removed under Requirement 11 criterion 2; `contains_pin_memo` → false; `pin_superseded_by_turn` → false; `behavior_contradicts_preference` → false; feedback classification under Requirement 17 criterion 3 → no policy change, the feedback recorded as unclassified, and no confirmation spoken or shown; text-based affect components → phone AffectEstimate used unchanged.
18. WHEN a Jev_Classifier call completes, THE CAPME SHALL log the decision to Memory_Tier L4 with a hash of the inputs, the outputs, `model_version`, and latency in milliseconds.
19. THE calling component SHALL apply each Jev_Classifier result without waiting for the Memory_Tier L4 decision-log write of criterion 18 to complete.
20. THE Jev_Classifier SHALL return classification results only, and deterministic code in the calling component SHALL make every threshold comparison and gate decision.
21. THE CAPME SHALL maintain a labelled evaluation set for each Jev_Classifier question used in production code (at minimum `kinetic_voice_intent`, `is_new_request`, claim derivation, span entailment, `risk_tier`, `reversible`, `is_semantic_reask`, `message_stance`, `contains_pin_memo`, `pin_superseded_by_turn`, `behavior_contradicts_preference`, and feedback classification), with at least 50 labelled examples per question, stored under `verification/jev_eval/`.
22. WHEN the model name or Ollama model digest of the Jev_Classifier changes, THE CAPME SHALL run every evaluation set of criterion 21 against the new model and record per question: accuracy, Brier score, expected calibration error, and p50 and p95 latency.
23. IF the accuracy of a question on its evaluation set is below the per-question minimum declared in design.md, THEN THE CAPME SHALL apply that question's safe default in place of every classifier result for that question and report the question as degraded.
24. THE CAPME SHALL record each evaluation run of criterion 22 in the Verification_Log as an event with `oracle_type` JEV_EVAL.

### Requirement 22: Desktop_Client

**User Story:** As a user at my desk, I want a browser workspace that shows my pinned items and lets me review and approve high-risk changes with a full diff, so that risky decisions happen with complete information.

#### Acceptance Criteria

1. THE CAPME_Bridge SHALL serve the Desktop_Client over HTTPS from the same host as the CAPME backend.
2. IF the TLS certificate or private key for HTTPS is not configured or cannot be loaded, THEN THE CAPME_Bridge SHALL refuse to start, report which item failed, and serve no Desktop_Client content over plain HTTP.
3. THE Desktop_Client SHALL exchange Wire_Protocol events with the CAPME_Bridge over a WebSocket authenticated with the bearer token of Requirement 23.
4. IF the Desktop_Client's WebSocket connection to the CAPME_Bridge closes without a user-initiated disconnect, THEN THE Desktop_Client SHALL show a disconnected indicator, disable every approve and confirm control, and retry the connection with the same bearer token at intervals of at most 5 s until the connection is restored.
5. THE Desktop_Client SHALL render the GLANCEABLE_DESKTOP and DEEP_AUDIT_DESKTOP Render_Cells as specified in Requirement 6 criteria 7 and 9.
6. WHILE the side-by-side split diff modal shows a HIGH_CRITICAL HITL_Proposal, THE Desktop_Client SHALL enable the confirm control only after both the `state_before` and `state_after` panes have been displayed continuously for at least 2 s since the modal was most recently opened.
7. WHEN the user clicks the enabled confirm control in the side-by-side split diff modal, THE Desktop_Client SHALL send a `hitl.answer` with decision APPROVE, surface DESKTOP_DIFF, and a `confirmation_step` recording the explicit confirm action.
8. WHEN the Desktop_Client receives the Continuity_Ledger entries sent under Requirement 14 criterion 15, THE Desktop_Client SHALL list the entries in the DEEP_AUDIT_DESKTOP workspace in the order received.
9. WHILE the Render_Cell is GLANCEABLE_DESKTOP, a LOW or MEDIUM HITL_Proposal is awaiting a decision, and keyboard focus is not in a text-entry field, WHEN the user presses Spacebar, THE Desktop_Client SHALL send a `hitl.answer` for that HITL_Proposal with decision APPROVE and surface TAP.
10. WHILE the Render_Cell is GLANCEABLE_DESKTOP and keyboard focus is not in a text-entry field, WHEN the user presses P, THE Desktop_Client SHALL request a "Pin for Desk" entry for the currently displayed CSP under Requirement 14 criterion 5.
11. IF the user presses Spacebar while no HITL_Proposal is awaiting a decision or while the HITL_Proposal awaiting a decision is HIGH_CRITICAL, THEN THE Desktop_Client SHALL send no `hitl.answer` and leave the HITL_Proposal and its Continuity_Ledger entry unchanged.

### Requirement 23: Security and Secrets

**User Story:** As a CAPME operator, I want every connection authenticated and every secret kept out of code, logs, and traces, so that the system is not exposed on my network or through its telemetry.

#### Acceptance Criteria

1. THE CAPME_Bridge SHALL require a valid bearer token on every REST API request and every WebSocket connection, with the static Desktop_Client assets (HTML, scripts, styles, which contain no user data or secrets) as the only exemption.
2. IF a REST request or WebSocket connection carries a missing or invalid bearer token, THEN THE CAPME_Bridge SHALL respond with HTTP 401 and process no part of the request.
3. THE CAPME_Bridge SHALL compare bearer tokens in constant time.
4. WHERE no bind address is configured, THE CAPME_Bridge SHALL bind to the host's Tailscale address if the host has one, and to the loopback address 127.0.0.1 otherwise.
5. WHERE the bind address 0.0.0.0 is explicitly configured, THE CAPME_Bridge SHALL bind to 0.0.0.0.
6. THE CAPME SHALL read secrets (LLM API keys, the bearer token, and Langfuse keys) only from environment variables or from a secrets file excluded from git.
7. IF at startup the bearer token is unset, empty, or shorter than 32 characters, or the secrets file is tracked by git, THEN THE CAPME SHALL refuse to start and report which condition failed without printing any secret value.
8. THE CAPME SHALL keep every secret out of committed files, hook JSON files, logs, Verification_Log events, and Langfuse traces.
9. WHEN the CAPME writes a log line, or the Verification_MCP writes a Verification_Log event or submits a payload to Langfuse, THE writing component SHALL first replace every configured secret value and every substring matching a configured secret pattern with a redaction marker.
10. WHERE `LANGFUSE_HOST` is set, THE Verification_MCP SHALL send Langfuse traces to that host.
11. FOR ALL payloads containing a configured secret value, the redacted payload SHALL contain no substring equal to that secret value (redaction invariant).

### Requirement 24: Verification_MCP and Task Hooks

**User Story:** As a developer running spec tasks, I want verification enforced by an MCP server and pre/post task hooks, so that every Tier 2 task is checked against a locked harness and mutation gate before later tasks proceed.

#### Acceptance Criteria

1. THE Verification_MCP SHALL run as a standalone MCP server named `capme-verification`, registered in `.kiro/settings/mcp.json` as a local server using stdio transport.
2. THE Verification_MCP SHALL expose the MCP_Tool `run_stage0_consistency` taking `task_id` and returning `consistent` (boolean) and a list of contradictions, each with the two EARS clauses and the Allen relation in conflict.
3. THE Verification_MCP SHALL expose the MCP_Tool `lock_harness` taking `task_id`, and returning, for the harness files the Verifier_Compiler Agent_Step wrote under `tests/properties/` for that task, the property IR path, the harness file paths, and a SHA-256 hash for each file, or an error if no harness file exists.
4. THE Verification_MCP SHALL expose the MCP_Tool `run_locked_harness` taking `task_id` and returning `passed` (boolean), `harness_tampered` (boolean), and per-oracle results with counterexample and Hypothesis_Telemetry fields.
5. THE Verification_MCP SHALL expose the MCP_Tool `run_mutation_gate` taking `task_id`, the diff base and head commits, and the test suite to use (hardened or vanilla), and returning `mutation_kill_rate`, `surviving_mutants`, and `passed` (boolean).
6. THE Verification_MCP SHALL expose the MCP_Tool `run_vanilla_baseline` taking `task_id` and the Pre_Fix_Snapshot commit, running the test suite the Vanilla_Baseline_Agent Agent_Step wrote under `verification/vanilla/<task_id>/` against the Pre_Fix_Snapshot, and returning the per-task comparison fields of Requirement 26 criterion 10.
7. THE Verification_MCP SHALL expose the MCP_Tool `log_oracle_event` taking one event object and returning the `event_id` when the event passes the Requirement 25 schema, or a validation error otherwise.
8. THE Verification_MCP SHALL expose the MCP_Tool `submit_langfuse_trace` taking `task_id` and one trace payload for one Agent_Step or one deterministic verification stage, with token and cost fields null when Kiro does not expose them, and returning `langfuse_trace_id` or null.
9. THE Verification_MCP SHALL expose the MCP_Tool `record_arbiter_resolution` taking `task_id`, the resolution ∈ {SPEC_UPDATED, TEST_UPDATED, BOTH, WONTFIX}, and the rationale written by the Arbiter_Agent Agent_Step, checking that the files the step changed match the resolution, and returning the accepted resolution and changed files or a rejection.
10. THE Verification_MCP SHALL expose the MCP_Tool `generate_showcase_report` taking the Verification_Log path and returning the path of the written Showcase_Report.
11. THE PreTaskExec_Hook SHALL be defined in `.kiro/hooks/verification-pretask.json` with trigger PreTaskExec and a command action.
12. WHEN a task is about to execute, THE PreTaskExec_Hook SHALL read the task tier from the Tier_Registry.
13. IF the task ID is absent from the Tier_Registry, THEN THE PreTaskExec_Hook SHALL treat the task as Tier 2 and report a warning naming the task ID in the hook output.
14. IF the Tier_Registry is missing or cannot be parsed, or the Gate_Status_File exists but cannot be parsed, THEN THE PreTaskExec_Hook SHALL exit with code 2 and report which file failed.
15. IF the Gate_Status_File records any Tier 2 task that precedes the current task in tasks.md as FAILED, ARBITRATING, or RERUN, THEN THE PreTaskExec_Hook SHALL exit with code 2, blocking the task, where an absent Gate_Status_File records no task statuses and a task in RERUN may itself execute again.
16. WHEN a Tier 2 task is about to execute, THE PreTaskExec_Hook SHALL run `run_stage0_consistency` on the Allen path-consistency of the task's EARS timing clauses.
17. IF `run_stage0_consistency` reports a contradiction or returns an error, THEN THE PreTaskExec_Hook SHALL exit with code 2 and report either the clause pair and the Allen relation as a spec error or the tool error.
18. WHEN a Tier 2 task is about to execute, THE PreTaskExec_Hook SHALL check that every stub of the task raises NotImplementedError when called, and exit with code 2 naming each stub that does not (red-state check).
19. WHEN a Tier 2 task is about to execute, the checks of criteria 15 to 18 pass, and the Verifier_Compiler Agent_Step has finished writing the task's harness, THE PreTaskExec_Hook (or the equivalent orchestration step) SHALL run `lock_harness`, store the returned SHA-256 harness file hashes, and fail closed by exiting with code 2 if `lock_harness` returns an error or no harness files.
20. WHEN the Verifier_Compiler Agent_Step runs, THE Verifier_Compiler SHALL read only requirements.md, design.md, and the task's zero-logic stubs, as required by the Information_Barrier.
21. THE PostTaskExec_Hook SHALL be defined in `.kiro/hooks/verification-posttask.json` with trigger PostTaskExec and a command action, and SHALL record gate status in the Gate_Status_File instead of blocking.
22. WHEN a Tier 2 Builder Agent_Step finishes, THE PostTaskExec_Hook SHALL run `run_locked_harness` and `run_mutation_gate` with the hardened suite in that order, running each call regardless of the result of the earlier call, call `log_oracle_event` once per oracle result, and call `submit_langfuse_trace` once per Agent_Step and once per deterministic stage, with token and cost fields null when Kiro does not expose them.
23. WHEN a Tier 2 task finishes, THE PostTaskExec_Hook SHALL write PASSED to the Gate_Status_File only if the locked harness passes, `harness_tampered` is false, and the hardened Mutation_Gate kill rate is 0.85 or higher, and write FAILED otherwise, including when `run_locked_harness` or `run_mutation_gate` returns an error or when `run_mutation_gate` generates zero mutants.
24. IF the Builder's changes for a task of any tier modify a file outside `src/` and `tests/unit/`, other than files under `transport/` for a task tagged `transport-layer` in tasks.md, or modify any file under `tests/properties/`, THEN THE PostTaskExec_Hook SHALL write FAILED to the Gate_Status_File for that task regardless of the results of criteria 23, 25, and 26, and list the out-of-scope files in the hook output.
25. WHEN a Tier 0 task finishes, THE PostTaskExec_Hook SHALL run compiler and type checks, lint, and, for tasks tagged `ui-layout` in tasks.md, the Rectangle Algebra viewport property tests, and write PASSED to the Gate_Status_File only if every check passes, and FAILED otherwise.
26. WHEN a Tier 1 task finishes, THE PostTaskExec_Hook SHALL run schema validation and the Builder-written unit tests under `tests/unit/`, and write PASSED to the Gate_Status_File only if every check passes, and FAILED otherwise.
27. WHEN the same Tier 2 task records its third consecutive FAILED result, THE PostTaskExec_Hook SHALL set the task status to ARBITRATING so that the Arbiter_Agent Agent_Step runs next, and keep that status until `record_arbiter_resolution` accepts the Arbiter_Agent resolution and logs it in the Verification_Log, where, for an accepted TEST_UPDATED resolution, `record_arbiter_resolution` replaces the stored harness file hashes with the SHA-256 hashes of the harness files the Arbiter_Agent changed.
28. WHEN the accepted Arbiter_Agent resolution is BOTH, THE PostTaskExec_Hook SHALL discard every Arbiter_Agent change under the task's directories in `tests/properties/` and keep its design.md change and its other `tests/` changes, and on the RERUN a new Verifier_Compiler Agent_Step SHALL regenerate the task's harness from the updated design.md, after which `lock_harness` SHALL run again, so that the locked harness is derived only from the specification.
29. WHEN `record_arbiter_resolution` accepts a resolution, THE Verification_MCP SHALL set the task status to RERUN and reset that task's consecutive-failure count to 0 for SPEC_UPDATED, TEST_UPDATED, or BOTH, and set the task status to WAIVED for WONTFIX, where a WAIVED task does not block later tasks and is listed as waived in the Showcase_Report.
30. THE Verifier_Compiler SHALL write harnesses in Python with Hypothesis for Python code, in Kotlin with Kotest property testing for Android_App code, and in TypeScript with fast-check for Desktop_Client code.
31. IF a Langfuse submission returns an error, Langfuse keys are unset, or Langfuse gives no response within 10 s, THEN THE Verification_MCP SHALL return null from `submit_langfuse_trace`, log the event with `langfuse_trace_id` null, and let the hook continue.
32. THE Verification_MCP SHALL read its configuration from the environment variables `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST`, `VERIFICATION_LOG_PATH`, `VERIFICATION_PROJECT_ID`, `VERIFICATION_BUILDER_MODEL`, `VERIFICATION_VERIFIER_MODEL`, and `VERIFICATION_ARBITER_MODEL`, and use `verification/log/verification_log.jsonl` when `VERIFICATION_LOG_PATH` is unset.
33. IF `VERIFICATION_PROJECT_ID` is unset or empty, THEN THE Verification_MCP SHALL refuse to start and report the missing variable.
34. THE CAPME SHALL run the Verifier_Compiler, every Builder attempt, the Vanilla_Baseline_Agent, and the Arbiter_Agent as separate Agent_Steps inside Kiro, each with its own context and its Model_Role's model, and THE Verification_MCP and the task hooks SHALL make no LLM calls.
35. IF `VERIFICATION_BUILDER_MODEL`, `VERIFICATION_VERIFIER_MODEL`, or `VERIFICATION_ARBITER_MODEL` is unset, or any two of the three are equal, THEN THE Verification_MCP SHALL refuse to start and report which condition failed.
36. THE Verification_MCP SHALL record, in every Verification_Log event produced for or after an Agent_Step, the Model_Role and declared model of that Agent_Step.
37. FOR EACH Tier 2 task, THE CAPME SHALL run, in order: the Verifier_Compiler Agent_Step; the deterministic Stage 0, red-state, and harness-lock checks; up to 3 Builder Agent_Steps, each followed by the deterministic gate of criterion 23; the Arbiter_Agent Agent_Step after the third consecutive FAILED result; and the Vanilla_Baseline_Agent Agent_Step followed by the deterministic vanilla run; and design.md SHALL define whether this order is driven by Kiro spec tasks with hooks or by a Kiro Workflow.
38. WHEN the Vanilla_Baseline_Agent Agent_Step for a Tier 2 task finishes, THE CAPME SHALL run `run_vanilla_baseline`, then `run_mutation_gate` with the vanilla suite on the same diff, and call `log_oracle_event` for the VANILLA_BASELINE summary event.
39. WHERE design.md selects a Kiro Workflow as the orchestration mechanism, every criterion of this requirement that names the PreTaskExec_Hook or the PostTaskExec_Hook SHALL apply to the deterministic workflow step that performs the same check, and the blocking behaviour (exit code 2) SHALL be realised by that step failing and stopping the run.
40. IF a Builder Agent_Step writes, creates, or deletes any file under `tests/properties/`, THEN THE CAPME SHALL block the write before it happens where the orchestration mechanism allows it, and in every case THE PostTaskExec_Hook SHALL write FAILED to the Gate_Status_File for that attempt.
41. THE Verification_MCP SHALL namespace every Verification_Log event and Langfuse trace by `VERIFICATION_PROJECT_ID`, so that any project can register the same server.
42. THE Verifier_Compiler SHALL write tests that exercise Jev_Classifier behaviour to call `tev1` through local Ollama, and SHALL NOT replace `tev1` with a mock or recorded responses in those tests, and SHALL warm `tev1` once per test session before the first classifier test so that cold-load time is excluded from latency measurements.
43. WHERE a test targets deterministic code that consumes Jev_Classifier results (for example the Mutation_Risk_Gate, Belnap_Verifier, or Voice_Intent_Resolver dispatch logic), THE Verifier_Compiler MAY write that test to supply generated classifier results through the Jev_Classifier interface, so that the property holds for every possible classifier output.

### Requirement 25: Verification_Log Schema

**User Story:** As a developer evaluating the hardened pipeline, I want every oracle result recorded in one append-only, schema-checked log, so that the Showcase_Report can be rebuilt from trustworthy data.

#### Acceptance Criteria

1. THE Verification_MCP SHALL append events to the Verification_Log at the path given by `VERIFICATION_LOG_PATH`, defaulting to `verification/log/verification_log.jsonl`, as one JSON object per line, each line ending in a single newline.
2. WHEN the Verification_MCP appends an event, THE Verification_MCP SHALL preserve every existing Verification_Log line byte for byte.
3. WHEN two or more appends are requested concurrently, THE Verification_MCP SHALL write each event as one complete line, so that every line of the Verification_Log parses as exactly one JSON object.
4. IF an event fails the schema of this requirement, THEN THE `log_oracle_event` MCP_Tool SHALL reject the event and write no bytes to the Verification_Log.
5. IF an event's `event_id` equals the `event_id` of an existing Verification_Log line, THEN THE `log_oracle_event` MCP_Tool SHALL reject the event and write no bytes to the Verification_Log.
6. THE Verification_MCP SHALL require every event to contain the fields `event_id` (version-4 UUID), `ts_utc` (ISO-8601), `project_id`, `task_id`, `task_title`, `tier` (0, 1, or 2), `stage` (integer 0 to 6), `oracle_type`, `mr_class`, `requirement_ids`, `oracle_name`, `outcome`, `counterexample`, `hypothesis_examples_tried`, `hypothesis_shrink_steps`, `stage_wall_clock_ms`, `mutation_kill_rate`, `surviving_mutants`, `vanilla_shadow_missed`, `false_positive_reason`, `arbiter_resolution`, `token_cost_usd`, `langfuse_trace_id`, and `notes`.
7. THE Verification_MCP SHALL require `oracle_type` ∈ {PBT_INVARIANT, METAMORPHIC, ALLEN_TEMPORAL, RECTANGLE_ALGEBRA, SET_CONTAINMENT, BELNAP_BILATTICE, BOTTLENECK_SEMIRING, MUTATION_GATE, STAGE0_CONTRADICTION, ARBITER_DISPUTE, VANILLA_BASELINE, JEV_EVAL}, `mr_class` ∈ {null, INVERTIVE, IDEMPOTENT, PERMUTATIVE, ADDITIVE, INCLUSIVE, DIFFERENTIAL}, and `outcome` ∈ {CAUGHT_BUG, PASSED, FALSE_POSITIVE, ARBITER_INVOKED, SPEC_DISPUTE}.
8. THE Verification_MCP SHALL require `event_id`, `ts_utc`, `project_id`, `task_id`, `task_title`, `tier`, `stage`, `oracle_type`, `requirement_ids`, `oracle_name`, and `outcome` to be non-null, and every other field of criterion 6 to be present with an explicit null when the field has no value.
9. IF an event has `outcome` CAUGHT_BUG and an `oracle_type` of PBT_INVARIANT, METAMORPHIC, ALLEN_TEMPORAL, RECTANGLE_ALGEBRA, SET_CONTAINMENT, BELNAP_BILATTICE, or BOTTLENECK_SEMIRING, THEN THE Verification_MCP SHALL reject the event unless `counterexample`, `hypothesis_examples_tried`, and `hypothesis_shrink_steps` are non-null.
10. WHEN the vanilla comparison for a Tier 2 task completes, THE Verification_MCP SHALL append one per-task summary event with `oracle_type` VANILLA_BASELINE that contains every field of criterion 6 plus the comparison fields of Requirement 26 criterion 10, where the comparison fields are valid only on VANILLA_BASELINE events.
11. FOR ALL valid Verification_Log events, serializing then parsing SHALL produce an event equal to the original (round-trip property).
12. FOR ALL sequences of appends, the Verification_Log before each append SHALL be a byte prefix of the Verification_Log after that append (append-only invariant).

### Requirement 26: Vanilla Baseline and Showcase_Report

**User Story:** As a developer presenting the hardened pipeline, I want a like-for-like comparison against a conventional test suite on the same code, so that the report shows which bugs the hardened pipeline caught that vanilla testing would have missed.

#### Acceptance Criteria

1. WHEN the Vanilla_Baseline_Agent Agent_Step for a Tier 2 task runs, THE Vanilla_Baseline_Agent SHALL write a test suite for the task using the Builder model, with a prompt of the same scope as the Builder's task prompt, and with its token use recorded when Kiro exposes it, working from requirements.md, design.md, and the implementation as they exist at the task's Pre_Fix_Snapshot commit.
2. THE Vanilla_Baseline_Agent SHALL operate under an Information_Barrier, so that its readable inputs exclude the locked harness files, the property IR, hardened counterexamples and Hypothesis_Telemetry, the Verification_Log, the Gate_Status_File, Langfuse traces of the hardened pipeline, `DISPUTE_RESOLUTION.md`, and every file change made by the Arbiter_Agent.
3. WHEN the Builder's first attempt on a Tier 2 task compiles and type-checks, THE Verification_MCP SHALL record that commit as the task's Pre_Fix_Snapshot.
4. IF no Pre_Fix_Snapshot exists for a Tier 2 task, or the Vanilla_Baseline_Agent produces no runnable test suite in its Agent_Step, THEN THE Verification_MCP SHALL append the VANILLA_BASELINE summary event with every vanilla comparison field set to null and the reason in `notes`.
5. THE Verification_MCP SHALL run the vanilla test suite against the Pre_Fix_Snapshot of the task.
6. THE Verification_MCP SHALL write the vanilla test suite and its run, coverage, and mutation results only under `verification/vanilla/<task_id>/`, outside `tests/properties/`, and exclude that directory from the hardened harness and hardened Mutation_Gate runs.
7. THE PostTaskExec_Hook SHALL compute every Gate_Status_File status without reading vanilla results, so that a vanilla pass, failure, error, or timeout leaves the task's gate status unchanged.
8. WHEN a hardened oracle logs a CAUGHT_BUG event, THE Verification_MCP SHALL set `vanilla_shadow_missed` to true when the hardened oracle fails on the Pre_Fix_Snapshot and every vanilla test passes on it, to false when the hardened oracle fails on the Pre_Fix_Snapshot and at least one vanilla test fails on it, and to null with the reason in `notes` in every other case (no Pre_Fix_Snapshot, vanilla suite not run or not completed, or hardened oracle passing on the Pre_Fix_Snapshot).
9. THE Verification_MCP SHALL run the Mutation_Gate with the vanilla test suite on the same diff as the hardened Mutation_Gate run and record `vanilla_mutation_kill_rate` alongside the hardened kill rate.
10. THE Verification_MCP SHALL record for each Tier 2 task the comparison fields `vanilla_test_count`, `vanilla_tests_passed`, `vanilla_tests_failed`, `vanilla_line_coverage_pct`, `vanilla_branch_coverage_pct`, `vanilla_mutation_kill_rate`, `vanilla_execution_time_ms`, `vanilla_test_type_breakdown` {`unit`, `integration`, `example_based`}, `vanilla_cost_usd`, `hardened_pbt_examples_tried`, `hardened_mutation_kill_rate`, `hardened_execution_time_ms`, `hardened_cost_usd`, and `pre_fix_snapshot`.
11. WHEN `generate_showcase_report` runs, THE Verification_MCP SHALL write the Showcase_Report to `verification/log/summary_report.md`.
12. THE Showcase_Report SHALL contain an executive summary, an aggregate table, and one table per Tier 2 task, each table with the columns Metric | Vanilla SDD | Hardened Pipeline and the rows tests executed, PBT examples, line coverage, branch coverage, mutation kill rate, bugs caught, false negatives, false positives, execution time, and cost, where bugs caught (hardened) is the count of CAUGHT_BUG events, bugs caught (vanilla) is the count of CAUGHT_BUG events with `vanilla_shadow_missed` false, vanilla false negatives is the count of CAUGHT_BUG events with `vanilla_shadow_missed` true, hardened false negatives is reported as "not measured", and hardened false positives is the count of FALSE_POSITIVE events.
13. THE Showcase_Report SHALL break down bugs caught by tier, `oracle_type`, `mr_class`, stage, and requirement ID.
14. THE Showcase_Report SHALL contain one section per caught bug with the shrunk counterexample, requirement mapping, stage, timing, and a "Would vanilla have caught this?" column derived from `vanilla_shadow_missed`.
15. THE Showcase_Report SHALL list every Arbiter_Agent dispute with its resolution.
16. THE Showcase_Report SHALL contain a Limitations section stating the number of tasks compared, the declared model of each Model_Role, that the hardened arm combines a separate Verifier model with the Builder model while the vanilla arm uses the Builder model only, so that the measured difference reflects both the method and model diversity, that token budgets were not enforced to be equal, and that the results come from one project.
17. THE Verification_MCP SHALL generate the Showcase_Report only from the Verification_Log and Langfuse cost data, using `token_cost_usd` from the Verification_Log for any Agent_Step with no Langfuse cost and writing "n/a" in each cost cell where neither source has a value.
18. FOR ALL Verification_Logs and Langfuse cost data, generating the Showcase_Report twice from the same inputs SHALL produce byte-identical reports (determinism).
19. THE Vanilla_Baseline_Agent SHALL follow the same Jev_Classifier test rules as Requirement 24 criteria 42 and 43 so that both arms test against `tev1`.
