# Product: CAPME

Source: `.kiro/specs/capme-engine/requirements.md` (Introduction, Glossary).

CAPME (Context-Adaptive Presentation & Modality Engine) is a native presentation engine. The LLM emits a schema-validated Canonical Semantic Payload (CSP) instead of prose. A deterministic Presentation_Compiler projects each CSP onto the user's Cognitive_Mode and Device_Class.

Truth-bearing content (derivations, provenance, conflicts) is computed and verified by deterministic code and calibrated classifiers. Presentation preferences can be learned. Truth-bearing content changes only through calibration.

## Locked decisions
- The only reused code is the vendored audio transport in `transport/` (Pipecat pipeline: Silero VAD, Whisper ASR, Kokoro TTS over SmallWebRTC).
- LLMs are accessed through an `LLM_Provider` interface. Anthropic is the default implementation.
- The Desktop_Client is a web app served by the CAPME backend.
- The Jev_Classifier follows TypeSafe's Jev System One API. In development and in every test environment the only implementation is the `tev1` decision model served by local Ollama.
- All classification runs on the backend.
- Hardened verification with a vanilla baseline comparison is a first-class deliverable (Requirements 24 to 26).
- All LLM work, including verification, runs inside Kiro. The Verification_MCP and the task hooks make no LLM calls.

## Vocabulary
- Cognitive modes: MODE_1_KINETIC, MODE_2_GLANCEABLE, MODE_3_DEEP_AUDIT.
- Device classes: MOBILE_PORTRAIT_TOUCH (Android_App) and DESKTOP_LANDSCAPE (Desktop_Client).
- A manual mode override takes precedence over auto-detection.

## Model roles (three, fixed)
| Role | Model | Used by |
|---|---|---|
| Builder model | Claude Sonnet 5.5 (medium) | Builder, Vanilla_Baseline_Agent |
| Verifier model | GPT-5.6 Luna | Verifier_Compiler |
| Arbiter model | Claude Opus | Arbiter_Agent |

## Tiers
Each task has a tier (0, 1 or 2) set by the `_Tier: N_` line in `tasks.md`. Tier 2 tasks go through the locked harness and the Mutation_Gate (kill rate 0.85 or higher).
