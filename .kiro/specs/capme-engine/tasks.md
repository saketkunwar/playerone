# Implementation Plan: CAPME Engine

## Overview

The plan runs in six waves, and each wave leaves something runnable. Wave 0 builds the scaffold and the deterministic verification pipeline, then installs the hooks. Wave 1 is a text-only desktop slice: type a question in the Desktop_Client and get a verified CSP rendered. Waves 2 to 5 add voice, the Android_App, learning layers, and the remaining verification and reporting pieces.

Each Tier 2 component uses the three-task pattern from design.md "Design Amendment A": (a) locked tests by the Verifier model, (b) implementation by the Builder model, and (c) optional vanilla tests by the Builder model. Component numbers refer to design.md "Components and Interfaces"; property numbers refer to design.md "Correctness Properties".

Languages: Python 3.12 (backend and `capme_verification`), TypeScript 5 (Desktop_Client), Kotlin 2 (Android_App).

## Tasks

### Wave 0: Scaffold and verification bootstrap

- [x] 1. Scaffold the repository under `src/`
  - _Tier: 1_
  - _Requirements: 24.24, 24.30_

  - [x] 1.1 Create the Python packaging and directory layout
    - `src/pyproject.toml` with packages `capme` and `capme_verification`, pinned deps (FastAPI, pydantic v2, aiosqlite, httpx, anthropic, mcp, Hypothesis, mutmut 2.5.x) and extra `dev`; empty package skeletons per design "Repository layout" and "Package layout"
    - Create `tests/unit/{python,desktop,android}`, `tests/properties/{python,desktop,android}`, and `verification/` subdirectories; `.venv` setup per design "Bootstrap order"
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 24.24, 24.30_

  - [x] 1.2 Create the empty Desktop_Client project in `src/desktop`
    - Vite + React 18 + TypeScript 5 with `tsc`, eslint, vitest, fast-check, and StrykerJS pinned as devDependencies
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 22.1, 24.30_

  - [x] 1.3 Create the empty Android_App project in `src/android`
    - Namespace `com.example`, application id `ai.capme.android`, vendored `transport/audio/android` as an extra source set, stub `MainActivity` and `IncomingCallActivity`, Kotest and `pl.droidsonroids.pitest` (design "Android package constraint"). The project now builds with Gradle 9.3.1 (wrapper in `src/android`), AGP 9.1.1, Kotlin and Compose compiler plugin 2.2.21, compileSdk/targetSdk 36 and minSdk 29, and `./gradlew :app:compileDebugKotlin` succeeds with the vendored transport sources compiled unmodified. The `io.getstream:stream-webrtc-android` 1.3.10 artifact supplies `org.webrtc`. Pitest, Kotest and the debug unit-test task are configured but no test has been run.
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 4.4, 4.10, 24.30_

  - [x] 1.4 Implement configuration, secrets loading, and redaction
    - `capme/config.py` Settings and `capme/security/redact.py` (component 20); secrets from env or secrets file only; startup refusal on weak bearer token
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 23.6, 23.7, 23.8, 23.9, 23.11_

  - [ ]* 1.5 Write unit tests for configuration and redaction
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 23.7, 23.11_

- [x] 2. Build the deterministic core of `capme_verification`
  - _Tier: 1_
  - _Requirements: 24.1, 24.3, 24.4, 24.5, 24.7, 25.1_

  - [x] 2.1 Implement VerificationSettings and the Verification_Log schema and writer
    - `config.py` (three distinct model env vars, `VERIFICATION_PROJECT_ID`), `log/schema.py`, `log/writer.py` with lock, tail check, and ID index (design "Verification_Log writer")
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 24.7, 24.32, 24.33, 24.35, 24.36, 24.41, 25.1, 25.2, 25.3, 25.4, 25.5, 25.6, 25.7, 25.8, 25.9, 25.11, 25.12_

  - [x] 2.2 Implement Tier_Registry sync and the Gate_Status_File
    - `tiers.py sync|lookup` parsing `_Tier:_`, `_Tags:_`, `_Stubs:_`, `_Requirements:_` lines; `gate_status.py` with `write_json_atomic`
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 24.12, 24.13, 24.14, 24.15_

  - [x] 2.3 Implement snapshots and the path-scope check
    - `snapshots.py` (base/head commits, `refs/capme/*`, temp worktrees, changed-line maps) and `scope.py` (V-2, V-6, `transport-layer` rule, `tests/properties/` writes)
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 4.10, 24.24, 24.40_

  - [x] 2.4 Implement `lock_harness` and `run_locked_harness`
    - `harness/hashes.py`, `harness/runner.py`, `harness/telemetry.py` for pytest, vitest, and Kotest; shared locked helpers (`capme-gate` Hypothesis profile and conftest that turns `tev1` skips into failures, `_telemetry.ts`, `CapmeProp.kt`)
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 24.3, 24.4, 24.30, 24.42, 25.9_

  - [x] 2.5 Implement the Python Mutation_Gate
    - `mutation/python_mutmut.py` and `mutation/normalize.py`; runs in a temp worktree, scoped to changed lines of `base..head` (V-3, V-4)
    - Update 2026-11-09: no longer part of the PASSED/FAILED gate; the runner is used by the on-demand report command `mutation_report` (docs/mutation-testing.md)
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 24.5, 24.23_

  - [x] 2.6 Implement the MCP server and the hook CLI
    - `server.py` registering the tools built so far; `hook.py pre|post` with Tier 0/1/2 gates, pessimistic FAILED (V-5), and no LLM calls
    - Dispatch on tags: `locked-tests` tasks run `lock_harness`; `vanilla-tests` tasks leave gate status unchanged; parent tasks without a decimal ID are not gated
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 24.1, 24.11, 24.12, 24.15, 24.21, 24.22, 24.23, 24.25, 24.26, 24.34, 24.37, 24.39_

  - [x] 2.7 Write unit tests for the verification core
    - Cover registry misses, unparsable state files, scope violations, duplicate event IDs, and incomplete log tails
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 24.13, 24.14, 24.24, 25.2, 25.5_

- [x] 3. Install the hooks
  - _Tier: 1_
  - _Requirements: 24.1, 24.11, 24.21, 24.40_

  - [x] 3.1 Write MCP registration, hook files, and the first Tier_Registry
    - `.kiro/settings/mcp.json`, `.kiro/hooks/verification-pretask.json`, `.kiro/hooks/verification-posttask.json`, a PreToolUse hook that denies writes under `tests/properties/` unless the task is tagged `locked-tests`, `verification/pipeline.toml`; run `tiers sync`
    - Writing outside `src/` is allowed only here, because no hook is active yet
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 24.1, 24.11, 24.21, 24.40_

- [x] 4. Self-verification of the bootstrap pipeline
  - _Tier: 2_
  - _Requirements: 23.8, 23.9, 23.11, 25.1, 25.2, 25.3, 25.4, 25.5, 25.6, 25.8, 25.11, 25.12_

  - [x] 4.1 (a) Write locked tests for redaction, Verification_Log writer, gate status, and path scope
    - Harness for task 4.2; Properties 44, 45, 46
    - _Tier: 2_
    - _Tags: locked-tests_
    - _Model: Verifier (GPT-5.6 Luna)_
    - _Requirements: 23.8, 23.9, 23.11, 25.1, 25.2, 25.3, 25.4, 25.5, 25.6, 25.8, 25.11, 25.12_
passes its locked harness and Mutation_Gate
    - Update 2026-11-09: the Mutation_Gate part of this task title is superseded; mutation testing is not part of the gate (docs/decisions/0001-mutation-testing-not-a-gate.md). 4.1 and 4.2 were recorded WAIVED by user override.
  - [x] 4.2 (b) Implement fixes until the bootstrap pipeline passes its locked harness and Mutation_Gate
    - _Tier: 2_
    - _Tags: verification-layer_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 23.8, 23.9, 23.11, 24.15, 24.24, 25.1, 25.2, 25.3, 25.4, 25.5, 25.6, 25.8, 25.11, 25.12_

  - [x] 4.3 (c) Write vanilla tests for the bootstrap pipeline
    - _Tier: 2_
    - _Tags: vanilla-tests_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 23.11, 25.12_

- [x] 5. Checkpoint: Wave 0
  - Run all gates and tests for the wave; ask the user if questions arise.
  - _Tier: 0_
  - _Model: Builder (Claude Sonnet 5.5)_
  - _Requirements: 24.23, 24.25, 24.26_

### Wave 1: Thin vertical slice (text, desktop)

- [x] 6. CSP models, validator, and stream scanner (components 1 and 2)
  - _Tier: 2_
  - _Requirements: 1.1, 1.22, 2.4, 2.5, 10.1_

  - [x] 6.1 (a) Write locked tests for CSP models, validator, and stream scanner
    - Harness for task 6.2; Properties 1, 3, 4, 5, 6
    - _Tier: 2_
    - _Tags: locked-tests_
    - _Model: Verifier (GPT-5.6 Luna)_
    - _Requirements: 1.2, 1.3, 1.7, 1.18, 1.19, 1.20, 1.21, 1.22, 2.4, 2.5, 2.6, 2.7, 9.14, 10.1, 10.2, 10.3_

  - [x] 6.2 (b) Implement CSP models, validator, and stream scanner
    - `capme/csp/` models, validator, errors, sources, stream_scanner, headline, earcon_rule
    - _Tier: 2_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 1.8, 1.9, 1.10, 1.11, 1.12, 1.13, 1.14, 1.15, 1.16, 1.17, 1.18, 1.19, 1.20, 1.21, 1.22, 2.5, 2.6, 2.7, 10.1, 10.2, 10.3_

  - [x] 6.3 (c) Write vanilla tests for CSP models, validator, and stream scanner
    - _Tier: 2_
    - _Tags: vanilla-tests_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 1.21, 1.22, 2.4, 2.5_

- [x] 7. Memory tiers (component 17)
  - _Tier: 1_
  - _Requirements: 20.1, 20.6, 20.7_

  - [x] 7.1 Implement L1, L3, and L4 storage
    - `capme/memory/l1.py`, `l3.py`, `l4.py`, and SQL migrations per design "L3 DDL" and "L4 DDL" (WAL, FTS5)
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 20.1, 20.6, 20.7, 20.8, 20.9_

  - [x] 7.2 Write unit tests for memory tiers
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 20.8, 20.9_

- [x] 8. Wire_Protocol envelope, journal, and deduplication (component 3)
  - _Tier: 2_
  - _Requirements: 3.1, 3.4, 3.5, 3.13_

  - [x] 8.1 (a) Write locked tests for the Wire_Protocol
    - Harness for task 8.2; Properties 2, 7, 8
    - _Tier: 2_
    - _Tags: locked-tests_
    - _Model: Verifier (GPT-5.6 Luna)_
    - _Requirements: 3.1, 3.4, 3.5, 3.6, 3.8, 3.13_

  - [x] 8.2 (b) Implement the Wire_Protocol
    - `capme/bridge/envelope.py`, `events.py`, `journal.py` (L3-backed)
    - _Tier: 2_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 3.1, 3.2, 3.4, 3.5, 3.6, 3.7, 3.8, 3.9, 3.10, 3.11, 3.12, 3.13_

  - [x] 8.3 (c) Write vanilla tests for the Wire_Protocol
    - _Tier: 2_
    - _Tags: vanilla-tests_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 3.4, 3.5, 3.13_

- [x] 9. CAPME_Bridge server and security (components 3, 5, 20)
  - _Tier: 1_
  - _Requirements: 3.2, 5.1, 23.1_

  - [x] 9.1 Implement auth, bind resolution, TLS, and startup checks
    - `capme/security/auth.py`, `bind.py`, `startup.py`; `capme/main.py`
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 22.1, 22.2, 23.1, 23.2, 23.3, 23.4, 23.5, 23.6, 23.7_

  - [x] 9.2 Implement the WebSocket server, sessions, REST handlers, and backend Mode_Detector
    - `capme/app.py`, `bridge/server.py`, `sessions.py`, `rest.py`; manual override, desktop focus rule, Device_Class, `mode.state`
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 2.13, 2.14, 2.15, 3.2, 3.4, 3.7, 5.1, 5.2, 5.3, 5.4, 5.9, 5.10, 5.11, 5.12, 5.13, 6.2, 6.3_

  - [x] 9.3 Write unit and integration tests for the bridge server
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 3.7, 5.12, 23.2, 23.3_

- [x] 10. Jev_Classifier (component 18)
  - _Tier: 2_
  - _Requirements: 21.1, 21.6, 21.7, 21.15_

  - [x] 10.1 (a) Write locked tests for Jev response mapping and call-site safe defaults
    - Harness for task 10.2; Properties 42, 43; classifier results injected through `JevClient`
    - _Tier: 2_
    - _Tags: locked-tests_
    - _Model: Verifier (GPT-5.6 Luna)_
    - _Requirements: 21.1, 21.2, 21.3, 21.4, 21.6, 21.10, 21.13, 21.17, 24.43_

  - [x] 10.2 (b) Implement the JevClient protocol, response mapping, and call-site registry
    - `capme/jev/client.py`, `callsites.py`, `calibrated.py`; every call site declares a timeout and safe default
    - _Tier: 2_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 21.1, 21.2, 21.3, 21.4, 21.5, 21.6, 21.10, 21.13, 21.15, 21.16, 21.17, 21.20_

  - [ ]* 10.3 (c) Write vanilla tests for Jev response mapping and safe defaults
    - _Tier: 2_
    - _Tags: vanilla-tests_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 21.6, 21.10_

  - [x] 10.4 Implement OllamaJevClient for `tev1`
    - `capme/jev/ollama.py`: `/v1/systemone` requests, warm-up and readiness, model digest, L4 decision logging off the hot path
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 21.7, 21.8, 21.9, 21.11, 21.12, 21.14, 21.18, 21.19_

  - [x] 10.5 Write `tev1` integration tests
    - Real `tev1` through local Ollama, warmed once per session; no mocks
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 21.12, 21.14, 24.42_

- [x] 11. Claim derivation and Belnap_Verifier (component 10)
  - _Tier: 2_
  - _Requirements: 11.1, 11.8, 11.10_

  - [x] 11.1 (a) Write locked tests for claim derivation and Belnap aggregation
    - Harness for task 11.2; Properties 9, 10, 11, 12, 14
    - _Tier: 2_
    - _Tags: locked-tests_
    - _Model: Verifier (GPT-5.6 Luna)_
    - _Requirements: 11.1, 11.2, 11.3, 11.4, 11.5, 11.6, 11.7, 11.8, 11.9, 11.10, 11.11, 11.12, 11.13, 11.14, 11.15, 21.17_

  - [x] 11.2 (b) Implement propositions, derivation, and Belnap_Verifier
    - `capme/epistemic/propositions.py`, `derivation.py`, `belnap.py`
    - _Tier: 2_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 11.1, 11.2, 11.3, 11.4, 11.5, 11.6, 11.7, 11.8, 11.9, 11.10, 11.11, 11.12, 11.13, 11.14, 11.15, 21.20_

  - [x] 11.3 (c) Write vanilla tests for claim derivation and Belnap aggregation
    - _Tier: 2_
    - _Tags: vanilla-tests_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 11.10, 11.13_

- [x] 12. Allen_Verifier and bi-temporal conflicts (component 11)
  - _Tier: 2_
  - _Requirements: 12.1, 12.4, 12.7_

  - [x] 12.1 (a) Write locked tests for Allen relations and bi-temporal conflicts
    - Harness for task 12.2; Properties 15, 16, 17
    - _Tier: 2_
    - _Tags: locked-tests_
    - _Model: Verifier (GPT-5.6 Luna)_
    - _Requirements: 7.8, 12.1, 12.2, 12.4, 12.5, 12.6, 12.7, 12.9_

  - [x] 12.2 (b) Implement Allen_Verifier and conflict classification
    - `capme/epistemic/allen.py` (relations, `COMP` table), `conflicts.py`
    - _Tier: 2_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 12.1, 12.2, 12.3, 12.4, 12.5, 12.6, 12.7, 12.8, 12.9, 12.10_

  - [x] 12.3 (c) Write vanilla tests for Allen relations and bi-temporal conflicts
    - _Tier: 2_
    - _Tags: vanilla-tests_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 12.1, 12.7_

- [x] 13. Mutation_Risk_Gate (component 12)
  - _Tier: 2_
  - _Requirements: 13.1, 13.6, 13.10_

  - [x] 13.1 (a) Write locked tests for the Mutation_Risk_Gate
    - Harness for task 13.2; Properties 23, 24, 25, 27
    - _Tier: 2_
    - _Tags: locked-tests_
    - _Model: Verifier (GPT-5.6 Luna)_
    - _Requirements: 13.2, 13.3, 13.4, 13.5, 13.6, 13.7, 13.9, 13.10, 13.17, 13.18, 16.15, 21.13, 21.17, 24.43_

  - [x] 13.2 (b) Implement the Mutation_Risk_Gate
    - `capme/hitl/scopes.py`, `risk.py`, `gate.py`, `executor.py` (D-7: pure function, no affect input)
    - _Tier: 2_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 13.1, 13.2, 13.3, 13.4, 13.5, 13.6, 13.7, 13.9, 13.10, 13.14, 13.15, 13.16, 13.17, 13.18, 13.19, 16.15_

  - [x] 13.3 (c) Write vanilla tests for the Mutation_Risk_Gate
    - _Tier: 2_
    - _Tags: vanilla-tests_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 13.9, 13.10_

- [x] 14. Continuity_Ledger (component 13)
  - _Tier: 2_
  - _Requirements: 14.1, 14.13, 14.15_

  - [x] 14.1 (a) Write locked tests for the Continuity_Ledger
    - Harness for task 14.2; Properties 28, 29, 30
    - _Tier: 2_
    - _Tags: locked-tests_
    - _Model: Verifier (GPT-5.6 Luna)_
    - _Requirements: 14.2, 14.5, 14.6, 14.7, 14.12, 14.13, 14.14, 14.15, 14.17_

  - [x] 14.2 (b) Implement the Continuity_Ledger and desktop hydration
    - `capme/ledger/ledger.py` on L3; hydration on Desktop_Client connect; `ledger.update` events
    - _Tier: 2_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 14.1, 14.2, 14.3, 14.4, 14.5, 14.6, 14.7, 14.8, 14.9, 14.10, 14.11, 14.12, 14.13, 14.14, 14.15, 14.16, 14.17_

  - [x] 14.3 (c) Write vanilla tests for the Continuity_Ledger
    - _Tier: 2_
    - _Tags: vanilla-tests_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 14.13, 14.17_

- [x] 15. LLM_Provider and CSP_Pipeline wiring (component 2)
  - _Tier: 1_
  - _Requirements: 2.1, 2.9, 2.10_

  - [x] 15.1 Implement the LLMProvider protocol and AnthropicProvider
    - `capme/llm/provider.py`, `anthropic_provider.py`, `capme/csp/prompts.py` (schema-bearing system prompt, field order)
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 2.1, 2.2, 2.3, 2.4, 2.11_

  - [x] 15.2 Implement CSP_Pipeline orchestration
    - `capme/csp/pipeline.py`: pre-assigned `message_id` (D-2), draft and verified earcon cues, retries, SYSTEM_ERROR, then derivation, Allen, Belnap, risk gate, ledger, and `csp.ready`
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 2.5, 2.6, 2.7, 2.8, 2.9, 2.10, 2.11, 2.12, 6.3, 11.1, 11.5, 12.9, 13.1, 13.19, 14.7, 14.16_

  - [ ]* 15.3 Write pipeline integration tests with a scripted fake LLM_Provider
    - Valid, malformed, version-mismatched, and slow stream fixtures
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 2.6, 2.8, 2.9, 2.10, 2.11_

- [x] 16. Desktop_Client (components 6–9, 19)
  - _Tier: 2_
  - _Requirements: 6.1, 7.1, 8.1, 22.3, 22.5_
needed before the first TypeScript Tier 2 gate
    - Update 2026-11-09: optional report tool only; mutation testing is not part of the gate, so a Tier 2 task in this language no longer needs this runner to pass.
  - [x] 16.1 Implement the TypeScript Mutation_Gate runner
    - `capme_verification/mutation/ts_stryker.py` using the shared normaliser; needed before the first TypeScript Tier 2 gate
    - _Tier: 1_
    - _Tags: verification-layer_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 24.5, 24.23_

  - [x] 16.2 Implement the Desktop_Client wire session
    - `src/desktop/src/wire/`: WebSocket client, IndexedDB journal, acks, dedupe, reconnect interval
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 3.4, 3.5, 3.6, 3.8, 3.12, 22.3, 22.4_

  - [x] 16.3 (a) Write locked tests for the TypeScript Graph_Pruner, Viewport_Verifier, and earcon dedupe
    - Harness for task 16.4; Properties 18, 19, 20, 21, 50 (TypeScript)
    - _Tier: 2_
    - _Tags: locked-tests, ui-layout_
    - _Model: Verifier (GPT-5.6 Luna)_
    - _Requirements: 1.5, 7.1, 7.2, 7.3, 7.4, 7.5, 7.6, 7.7, 7.9, 7.10, 7.11, 8.1, 8.2, 8.4, 8.5, 8.6, 8.7, 8.8, 8.9, 9.10_

  - [x] 16.4 (b) Implement the TypeScript Graph_Pruner, Viewport_Verifier, and earcon dedupe
    - `src/desktop/src/pruner/`, `viewport/`, `allen/`, earcon dedupe on `(message_id, cue)`
    - _Tier: 2_
    - _Tags: ui-layout_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 7.1, 7.2, 7.3, 7.4, 7.5, 7.6, 7.7, 7.8, 7.9, 7.10, 7.11, 7.12, 8.1, 8.2, 8.3, 8.4, 8.5, 8.6, 8.7, 8.8, 8.9, 8.10, 9.10_

  - [x] 16.5 (c) Write vanilla tests for the TypeScript Graph_Pruner, Viewport_Verifier, and earcon dedupe
    - _Tier: 2_
    - _Tags: vanilla-tests_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 7.11, 8.2, 9.10_

  - [x] 16.6 Implement the Presentation_Compiler and the desktop Render_Cells
    - `src/desktop/src/compiler/`: 3 × 2 registry, DEEP_AUDIT_DESKTOP and GLANCEABLE_DESKTOP components, status colours, absent optional fields
    - _Tier: 0_
    - _Tags: ui-layout_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 6.1, 6.2, 6.7, 6.9, 6.10, 6.11, 6.12, 6.13, 8.3, 10.4, 22.5_

  - [x] 16.7 Implement the desktop Earcon_Engine
    - Web Audio synthesis of the five Earcons, mute, DND, and Deep Audit setting; discard cues for SYSTEM_ERROR CSPs
    - _Tier: 0_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 9.2, 9.3, 9.4, 9.5, 9.6, 9.7, 9.8, 9.9, 9.12, 9.13, 9.14_

  - [x] 16.8 Implement the HITL diff modal, ledger panel, and Spacebar approval
    - 2 s confirm delay, single execution, hydrated PINNED_UNRESOLVED entries, GLANCEABLE_DESKTOP Spacebar rules
    - _Tier: 0_
    - _Tags: ui-layout_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 13.9, 14.10, 14.15, 22.6, 22.7, 22.8, 22.9, 22.10, 22.11_

  - [x] 16.9 Wire the text slice end to end
    - FastAPI serves the Vite build over HTTPS; `text.input` → CSP_Pipeline → `csp.ready` → rendered Render_Cell
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 6.3, 22.1, 22.3, 22.5_

  - [x] 16.10 Write a Playwright test for HIGH_CRITICAL desk approval
    - Hydration order, 2 s confirm enable, single execution, VOICE and TAP approvals rejected
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 13.9, 13.10, 14.15, 22.6, 22.7_

- [x] 17. Checkpoint: Wave 1
  - Run all gates and tests for the wave; ask the user if questions arise.
  - _Tier: 0_
  - _Model: Builder (Claude Sonnet 5.5)_
  - _Requirements: 24.23, 24.25, 24.26_

### Wave 2: Voice and Kinetic

- [x] 18. Audio integration (component 4)
  - _Tier: 1_
  - _Requirements: 4.1, 4.4, 4.5_

  - [x] 18.1 Implement the vendor loader shim and voice configuration
    - `capme/audio/vendor_loader.py` registers `voice_bridge` in `sys.modules` (D-11); `voice_config.py`; no edits under `transport/`
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 4.4, 4.10_

  - [x] 18.2 Implement the VoiceGateway adapter
    - `capme/audio/adapter.py`: `say(bluf_headline, key=message_id)`, interrupt, transcripts, stop and digest phrases, pause, no-audio fallback, D-12 notices
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 4.1, 4.2, 4.3, 4.4, 4.5, 4.6, 4.7, 4.8, 4.9_

  - [x]* 18.3 Write unit tests for the audio adapter
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 4.3, 4.6, 4.7, 4.9_

- [x] 19. Voice_Intent_Resolver dispatch (component 14)
  - _Tier: 2_
  - _Requirements: 15.1, 15.2, 15.3_

  - [x] 19.1 (a) Write locked tests for Voice_Intent_Resolver dispatch
    - Harness for task 19.2; Property 31 (injected classifier). Property 32 (real `tev1`) is checked with task 30.1 (DISPUTE_RESOLUTION.md, task 19.2)
    - _Tier: 2_
    - _Tags: locked-tests_
    - _Model: Verifier (GPT-5.6 Luna)_
    - _Requirements: 15.1, 15.2, 15.3, 15.4, 15.5, 15.6, 15.7, 15.10, 15.11, 15.16, 21.1, 21.21, 21.22, 21.23_

  - [x] 19.2 (b) Implement Voice_Intent_Resolver dispatch
    - `capme/voice/intent.py`: thresholds, single clarification, bot-time discard, intent handlers
    - _Tier: 2_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 15.1, 15.2, 15.3, 15.4, 15.5, 15.6, 15.7, 15.8, 15.9, 15.10, 15.11, 15.12, 15.13, 15.14, 15.15, 15.16_

  - [x] 19.3 (c) Write vanilla tests for Voice_Intent_Resolver dispatch
    - _Tier: 2_
    - _Tags: vanilla-tests_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 15.2, 15.3_

- [x] 20. Double_Confirmation_Dialogue (component 12)
  - _Tier: 2_
  - _Requirements: 13.11, 13.12_

  - [x] 20.1 (a) Write locked tests for the Double_Confirmation_Dialogue
    - Harness for task 20.2; Property 26
    - _Tier: 2_
    - _Tags: locked-tests_
    - _Model: Verifier (GPT-5.6 Luna)_
    - _Requirements: 13.11, 13.12, 13.16_

  - [x] 20.2 (b) Implement the Double_Confirmation_Dialogue
    - `capme/hitl/dialogue.py` per design "State diagram: Double_Confirmation_Dialogue"
    - _Tier: 2_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 13.11, 13.12, 13.13, 13.16_

  - [x] 20.3 (c) Write vanilla tests for the Double_Confirmation_Dialogue
    - _Tier: 2_
    - _Tags: vanilla-tests_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 13.11, 13.12_

- [x] 21. Kinetic rendering and voice wiring (D-5)
  - _Tier: 1_
  - _Requirements: 6.4, 6.5, 13.8_

  - [x] 21.1 Implement KineticRenderer and wire voice turns
    - `capme/bridge/kinetic_renderer.py`; Kinetic deferral of HIGH_CRITICAL to desk; voice pin, set-mode, and feedback intents reach their targets
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 6.4, 6.5, 10.2, 10.3, 13.8, 14.5, 15.9, 15.12, 15.13, 15.14_

  - [x] 21.2 Implement primary-node pulsing on the desktop
    - Start and stop pulse on `SPEECH_STARTED` and `SPEECH_ENDED` notices within 100 ms
    - _Tier: 0_
    - _Tags: ui-layout_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 4.1, 10.5_

  - [x] 21.3 Write the Kinetic turn end-to-end test
    - Scripted fake LLM_Provider with real `tev1`; draft earcon before validation, `say` call, retries, intent dispatch
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 2.6, 4.1, 15.1, 15.2, 15.3, 15.4, 15.5, 15.6, 15.7_

- [x] 22. Checkpoint: Wave 2
  - Run all gates and tests for the wave; ask the user if questions arise.
  - _Tier: 0_
  - _Model: Builder (Claude Sonnet 5.5)_
  - _Requirements: 24.23, 24.25, 24.26_

### Wave 3: Android_App

- [x] 23. Android transport and wire session (D-9)
  - _Tier: 1_
  - _Requirements: 3.4, 3.5, 3.12_

  - [x] 23.1 Apply the `transport-layer` change to `VoiceBridgeWebSocket`
    - `autoAck` flag, `incomingRaw`, no auto-ack of `ack`, `send(envelope)` overload; nothing else
    - _Tier: 1_
    - _Tags: transport-layer_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 3.4, 3.5, 3.12, 4.10_

  - [x] 23.2 Implement the Android WireSession
    - `com.example.capme.wire`: journal, dedupe, envelope validation, acks after validation, replay
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 3.4, 3.5, 3.6, 3.7, 3.8, 3.9, 3.10, 3.11, 3.12_

  - [x] 23.3 Write unit tests for the WireSession
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 3.4, 3.12_

- [x] 24. Mode detection and affect (components 5, 15)
  - _Tier: 2_
  - _Requirements: 5.5, 16.1, 16.4, 16.9_

  - [x] 24.1 Implement the Android Mode_Detector
    - Activity Recognition Transition API, screen and headphone state, 10 s spacing, `mode.state` within 500 ms
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 5.1, 5.5, 5.6, 5.7, 5.8, 5.10, 5.11, 5.12, 5.13_

  - [x] 24.2 Implement the phone Affect_Estimator
    - On-device formulas per component 15; skip signals; raw telemetry stays on the phone
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 16.1, 16.2, 16.3, 16.5, 16.14_

  - [x] 24.3 (a) Write locked tests for affect combination and the privacy perimeter
    - Harness for task 24.4; Properties 33 (Kotlin), 34 (Python)
    - _Tier: 2_
    - _Tags: locked-tests_
    - _Model: Verifier (GPT-5.6 Luna)_
    - _Requirements: 3.3, 16.4, 16.6, 16.9, 16.10, 16.11, 16.13_

  - [x] 24.4 (b) Implement affect combination and the privacy perimeter
    - `capme/affect/combine.py` with the batched text-affect Jev call; Kotlin outbound `mode.state` builder with the allowed keys only
    - _Tier: 2_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 3.3, 16.4, 16.6, 16.7, 16.8, 16.9, 16.10, 16.11, 16.12, 16.13, 16.15_

  - [x] 24.5 (c) Write vanilla tests for affect combination and the privacy perimeter
    - _Tier: 2_
    - _Tags: vanilla-tests_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 16.4, 16.13_

- [x] 25. Android rendering and earcons (components 6–9)
  - _Tier: 2_
  - _Requirements: 6.1, 7.1, 8.7, 9.1_

  - [x]* 25.1 Implement the Kotlin Mutation_Gate runner
    - `capme_verification/mutation/kotlin_pit.py` using the shared normaliser; needed before the first Kotlin Tier 2 gate
    - Update 2026-11-09: optional report tool only; mutation testing is not part of the gate, so a Tier 2 task in this language no longer needs this runner to pass.
    - The pitest plugin version (0.3.0) and PIT versions in `app/build.gradle.kts` were never exercised and must be verified against AGP 9.1.1 first
    - _Tier: 1_
    - _Tags: verification-layer_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 24.5, 24.23_

  - [x] 25.2 Implement the Android Earcon_Engine
    - AudioTrack 32-bit float PCM at 44,100 Hz, earpiece or speaker routing, mute, DND
    - _Tier: 0_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 9.1, 9.3, 9.4, 9.5, 9.6, 9.7, 9.8, 9.9, 9.11, 9.12, 9.13_

  - [x] 25.3 (a) Write locked tests for the Kotlin compiler, Graph_Pruner, Viewport_Verifier, and earcon dedupe
    - Harness for task 25.4; Properties 18, 19, 20, 21, 50 (Kotlin) and 22 (cross-port differential on `tests/unit/fixtures/render/`)
    - _Tier: 2_
    - _Tags: locked-tests, ui-layout_
    - _Model: Verifier (GPT-5.6 Luna)_
    - _Requirements: 1.5, 6.1, 6.6, 6.7, 6.8, 6.9, 6.10, 6.11, 6.12, 6.13, 7.1, 7.2, 7.3, 7.4, 7.5, 7.6, 7.7, 7.9, 7.10, 7.11, 8.1, 8.2, 8.4, 8.5, 8.6, 8.7, 8.8, 8.9, 9.10_

  - [x] 25.4 (b) Implement the Kotlin compiler, Graph_Pruner, Viewport_Verifier, and earcon dedupe
    - `com.example.capme.compiler`, `pruner`, `viewport`; same rendering spec and fixtures as the TypeScript port (D-4)
    - _Tier: 2_
    - _Tags: ui-layout_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 6.1, 6.6, 6.8, 6.10, 6.11, 6.12, 6.13, 7.1, 7.2, 7.3, 7.4, 7.5, 7.6, 7.7, 7.8, 7.9, 7.10, 7.11, 7.12, 8.1, 8.2, 8.3, 8.4, 8.5, 8.6, 8.7, 8.8, 8.9, 8.10, 9.10_

  - [x] 25.5 (c) Write vanilla tests for the Kotlin ports
    - _Tier: 2_
    - _Tags: vanilla-tests_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 7.11, 8.7, 9.10_

  - [x] 25.6 Implement the Compose Render_Cells
    - GLANCEABLE_MOBILE, DEEP_AUDIT_MOBILE (50% bottom sheet), Kinetic screen, Pin for Desk, Thumb_Zone approvals, primary-node pulse
    - _Tier: 0_
    - _Tags: ui-layout_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 6.2, 6.4, 6.6, 6.8, 8.3, 8.7, 8.8, 8.9, 10.4, 10.5, 14.5_

  - [x] 25.7 Wire the Android_App voice and session flow
    - `BridgeRtcClient.join` against the backend `/api/offer` routes; WireSession, Mode_Detector, and Affect_Estimator started with the call service
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 4.5, 5.13, 16.5_

  - [x]* 25.8 Write Android instrumentation tests
    - Earcon first-sample time and durations; outbound `mode.state` keys
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 9.1, 9.8, 9.9, 16.4, 16.6_

- [x] 26. Checkpoint: Wave 3
  - Run all gates and tests for the wave; ask the user if questions arise.
  - _Tier: 0_
  - _Model: Builder (Claude Sonnet 5.5)_
  - _Requirements: 24.23, 24.25, 24.26_

### Wave 4: Learning layers

> ON HOLD (2026-11-11, user decision). Work moves to the new spec `.kiro/specs/capme-agent-frontend/`. Do not start Wave 4 tasks until the user lifts the hold.

- [ ] 27. Feedback_Router, epistemic firewall, and L5 label filter (component 16)
  - _Tier: 2_
  - _Requirements: 17.4, 17.13, 18.12_

  - [ ] 27.1 (a) Write locked tests for the epistemic firewall and L5 label filter
    - Harness for task 27.2; Properties 13, 35, 36, 38
    - _Tier: 2_
    - _Tags: locked-tests_
    - _Model: Verifier (GPT-5.6 Luna)_
    - _Requirements: 11.16, 12.10, 17.4, 17.5, 17.6, 17.12, 17.13, 17.14, 18.12, 18.13_

  - [ ] 27.2 (b) Implement the Feedback_Router and L5 label filter
    - `capme/feedback/router.py` (routing, scopes, magnitudes, Policy_Evolution_Diff, revert); label filter in `evolution/calibration.py`
    - _Tier: 2_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 11.16, 17.1, 17.2, 17.3, 17.4, 17.5, 17.6, 17.7, 17.8, 17.9, 17.10, 17.11, 17.12, 17.13, 17.14, 18.12, 18.13_

  - [ ]* 27.3 (c) Write vanilla tests for the epistemic firewall
    - _Tier: 2_
    - _Tags: vanilla-tests_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 17.13, 17.14_

- [ ] 28. Self-evolution bounds: bandit, forgetting curve, versions, question budget (component 16)
  - _Tier: 2_
  - _Requirements: 18.1, 18.6, 18.14, 19.1_

  - [ ] 28.1 (a) Write locked tests for self-evolution bounds
    - Harness for task 28.2; Properties 37, 39, 40, 41
    - _Tier: 2_
    - _Tags: locked-tests_
    - _Model: Verifier (GPT-5.6 Luna)_
    - _Requirements: 10.2, 18.1, 18.2, 18.6, 18.14, 19.1, 19.2, 20.10_

  - [ ] 28.2 (b) Implement the L1 bandit, PKM forgetting curve, version retention, and question budget
    - `capme/evolution/bandit.py`, `pkm.py`, `versions.py`, `questions.py`
    - _Tier: 2_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 18.1, 18.2, 18.6, 18.14, 19.1, 19.2, 19.3, 20.10_

  - [ ]* 28.3 (c) Write vanilla tests for self-evolution bounds
    - _Tier: 2_
    - _Tags: vanilla-tests_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 18.2, 19.1_

- [ ] 29. Remaining learning layers and PKM sync (components 16, 17)
  - _Tier: 1_
  - _Requirements: 18.3, 18.8, 19.4, 20.2_

  - [ ] 29.1 Implement L2 selection and salience updates with 30-day replay
    - `capme/evolution/salience.py`
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 18.3, 18.4, 18.5_

  - [ ] 29.2 Implement L4 prompt versions, the regression suite, and L5 isotonic calibration
    - `capme/evolution/prompt_versions.py`, `regression_suite.py`, `calibration.py`
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 18.8, 18.9, 18.10, 18.11_

  - [ ] 29.3 Implement preference reconciliation and its REST actions
    - Reconciliation prompts, accept and decline, policy revert, feedback confirmations
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 17.11, 19.3, 19.4, 19.5, 19.6, 19.7, 19.8_

  - [ ] 29.4 Implement PersonalKnowledgeModel sync
    - Android Room `capme_l2.db`, snapshot push on connect and change, backend read-only copy, glossary requests for unfamiliar concepts
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 18.6, 18.7, 20.2, 20.3, 20.4, 20.5, 20.10_

  - [ ]* 29.5 Write unit tests for learning layers and PKM sync
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 18.5, 18.11, 19.5, 20.5_

- [ ] 30. Jev evaluation runner
  - _Tier: 1_
  - _Requirements: 21.21, 21.22_

  - [ ] 30.1 Implement the Jev evaluation runner
    - `capme_verification/jev_eval/`: eval sets, metrics, `jev_degraded.json`, one JEV_EVAL event per question
    - Also checks Property 32 (real `tev1` voice-intent accuracy) against `verification/jev_eval/kinetic_voice_intent.jsonl`, moved here from the task 19.2 harness (DISPUTE_RESOLUTION.md, task 19.2)
    - _Tier: 1_
    - _Tags: verification-layer_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 21.21, 21.22, 21.23, 21.24_

  - [ ]* 30.2 Write unit tests for the Jev evaluation runner
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 21.23, 21.24_

- [ ] 31. Checkpoint: Wave 4
  - Run all gates and tests for the wave; ask the user if questions arise.
  - _Tier: 0_
  - _Model: Builder (Claude Sonnet 5.5)_
  - _Requirements: 24.23, 24.25, 24.26_

### Wave 5: Remaining verification pieces and report

> ON HOLD (2026-11-11, user decision). Work moves to the new spec `.kiro/specs/capme-agent-frontend/`. Do not start Wave 5 tasks until the user lifts the hold.

- [ ] 32. Vanilla baseline run
  - _Tier: 2_
  - _Requirements: 26.1, 26.5, 26.7_

  - [ ] 32.1 (a) Write locked tests for vanilla independence and the shadow truth table
    - Harness for task 32.2; Properties 48, 49
    - _Tier: 2_
    - _Tags: locked-tests_
    - _Model: Verifier (GPT-5.6 Luna)_for the vanilla suites written in earlier waves
    - Update 2026-11-09: the vanilla mutation run is produced by the on-demand `mutation_report --suite vanilla`, not by the gate; Req 26.9 comparison numbers come from those reports.
    - _Requirements: 24.23, 26.4, 26.7, 26.8_

  - [ ] 32.2 (b) Implement `run_vanilla_baseline` and the vanilla Mutation_Gate run
    - `capme_verification/vanilla/` (barrier view, runner, coverage, shadow), Pre_Fix_Snapshot capture, VANILLA_BASELINE event, `hook backfill` for the vanilla suites written in earlier waves
    - _Tier: 2_
    - _Tags: verification-layer_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 24.6, 24.38, 25.10, 26.1, 26.2, 26.3, 26.4, 26.5, 26.6, 26.7, 26.8, 26.9, 26.10, 26.19_

  - [ ]* 32.3 (c) Write vanilla tests for the vanilla baseline run
    - _Tier: 2_
    - _Tags: vanilla-tests_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 26.7, 26.8_

- [ ] 33. Remaining gate stages
  - _Tier: 1_
  - _Requirements: 24.2, 24.8, 24.9_

  - [ ] 33.1 Implement Stage 0 and the red-state stub check
    - `stage0/extract.py`, `stage0/allen_pc.py`, `run_stage0_consistency`, `stubs.py`; Information_Barrier checks in the PreTaskExec flow
    - _Tier: 1_
    - _Tags: verification-layer_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 24.2, 24.16, 24.17, 24.18, 24.19, 24.20_

  - [ ] 33.2 Implement Langfuse tracing and the cost snapshot
    - `langfuse_client.py`: one trace per Agent_Step and stage, redaction, 10 s bound, `fetch-costs`
    - _Tier: 1_
    - _Tags: verification-layer_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 23.10, 24.8, 24.31, 24.41_

  - [ ] 33.3 Implement `record_arbiter_resolution`
    - ARBITRATING after the third FAILED, RERUN and WAIVED transitions, BOTH discards harness edits
    - _Tier: 1_
    - _Tags: verification-layer_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 24.9, 24.27, 24.28, 24.29_

  - [ ]* 33.4 Write unit tests for Stage 0, Langfuse, and arbiter recording
    - Include the cross-check of the Stage 0 composition table against `capme.epistemic.allen.COMP`
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 24.16, 24.27, 24.31_

- [ ] 34. Showcase_Report generator
  - _Tier: 2_
  - _Requirements: 26.11, 26.17_

  - [ ] 34.1 (a) Write locked tests for the Showcase_Report generator
    - Harness for task 34.2; Property 47
    - _Tier: 2_
    - _Tags: locked-tests_
    - _Model: Verifier (GPT-5.6 Luna)_
    - _Requirements: 26.17, 26.18_

  - [ ] 34.2 (b) Implement the Showcase_Report generator
    - `capme_verification/report/aggregate.py`, `render.py`, and `generate_showcase_report`
    - _Tier: 2_
    - _Tags: verification-layer_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 24.10, 26.10, 26.11, 26.12, 26.13, 26.14, 26.15, 26.16, 26.17, 26.18_

  - [ ]* 34.3 (c) Write vanilla tests for the Showcase_Report generator
    - _Tier: 2_
    - _Tags: vanilla-tests_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 26.18_

- [ ] 35. Final checkpoint
  - Run all gates and tests for the wave; ask the user if questions arise.
  - _Tier: 0_
  - _Model: Builder (Claude Sonnet 5.5)_
  - _Requirements: 24.23, 24.25, 24.26_

## Notes

- Tasks marked with `*` are optional. Skipping a (c) vanilla task drops that task from the Showcase_Report comparison; it does not affect gate status (Req 26.7).
- Superseded 2026-11-09: mutation testing is not part of the gate. A Tier 2 task passes when the locked harness passes, the harness is not tampered with and there are no out-of-scope changes (Req 24.23 as superseded; see docs/spec-change-proposals/mutation-gate.md). The TypeScript and Kotlin mutation runners (tasks 16.1 and 25.1) are optional report tools.
- Gate operation (2026-11-09): `hook post` takes the head snapshot, writes a pessimistic FAILED "gate in progress" and runs the gate in a detached worker (log: verification/runs/<task_id>/post_<attempt>.log); later tasks stay blocked until the worker finishes. Tasks 4.1, 4.2 and 6.2 are recorded WAIVED and 9.1 was set to PASSED by user decision (reasons are in verification/gate_status.json).
- Select the model named on each task's `_Model:_` line in Kiro's model picker; hooks record the declared model (Design Amendment A).
- Parent task `_Tier:_` lines give the highest tier among their sub-tasks. The hooks gate sub-tasks only (task 2.6).
- After bootstrap, any change under `src/capme_verification/` must carry the `verification-layer` tag (V-6).
- Deviations from the design "Tier assignment" table: Jev response mapping (task 10) and the self-evolution bounds (task 28) are Tier 2 so that Properties 42, 43, 37, 39, 40, and 41 run in a locked harness. Change the `_Tier:_` line to 1 to save credits.
- The TypeScript and Kotlin mutation runners (tasks 16.1 and 25.1) come before the first Tier 2 task in their language, because a Tier 2 gate with no mutation tool records FAILED (Req 24.23).
- Android builds need these environment variables (names only): `ANDROID_ROOT`, `JAVA_HOME` (JDK 17), `ANDROID_HOME` and `ANDROID_SDK_ROOT`, `GRADLE_USER_HOME`, and `PATH` entries for the JDK, Gradle 9.3.1 and platform-tools. `src/android/local.properties` (git-ignored) holds `sdk.dir`. The Android build and the Kotlin Mutation_Gate (task 25.1) are NOT YET MEASURED beyond the debug Kotlin compile, and pitest may not mutate Kotlin classes under AGP 9.
- Stage 0 and the red-state stub check arrive in task 33.1, so Tier 2 tasks in waves 0–4 run without them. Vanilla suites written in waves 0–4 are run by `hook backfill` in task 32.2.
- To enable the red-state check for a task, the user can add a `_Stubs:_` line to it, then run `tiers sync`.
- The dependency graph is strictly sequential. The PostTaskExec_Hook judges each task on the `base..head` diff (V-2), so two tasks running at once would mix their diffs.

## Task Dependency Graph


```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1"] },
    { "id": 1, "tasks": ["1.2"] },
    { "id": 2, "tasks": ["1.3"] },
    { "id": 3, "tasks": ["1.4"] },
    { "id": 4, "tasks": ["1.5"] },
    { "id": 5, "tasks": ["2.1"] },
    { "id": 6, "tasks": ["2.2"] },
    { "id": 7, "tasks": ["2.3"] },
    { "id": 8, "tasks": ["2.4"] },
    { "id": 9, "tasks": ["2.5"] },
    { "id": 10, "tasks": ["2.6"] },
    { "id": 11, "tasks": ["2.7"] },
    { "id": 12, "tasks": ["3.1"] },
    { "id": 13, "tasks": ["4.1"] },
    { "id": 14, "tasks": ["4.2"] },
    { "id": 15, "tasks": ["4.3"] },
    { "id": 16, "tasks": ["6.1"] },
    { "id": 17, "tasks": ["6.2"] },
    { "id": 18, "tasks": ["6.3"] },
    { "id": 19, "tasks": ["7.1"] },
    { "id": 20, "tasks": ["7.2"] },
    { "id": 21, "tasks": ["8.1"] },
    { "id": 22, "tasks": ["8.2"] },
    { "id": 23, "tasks": ["8.3"] },
    { "id": 24, "tasks": ["9.1"] },
    { "id": 25, "tasks": ["9.2"] },
    { "id": 26, "tasks": ["9.3"] },
    { "id": 27, "tasks": ["10.1"] },
    { "id": 28, "tasks": ["10.2"] },
    { "id": 29, "tasks": ["10.3"] },
    { "id": 30, "tasks": ["10.4"] },
    { "id": 31, "tasks": ["10.5"] },
    { "id": 32, "tasks": ["11.1"] },
    { "id": 33, "tasks": ["11.2"] },
    { "id": 34, "tasks": ["11.3"] },
    { "id": 35, "tasks": ["12.1"] },
    { "id": 36, "tasks": ["12.2"] },
    { "id": 37, "tasks": ["12.3"] },
    { "id": 38, "tasks": ["13.1"] },
    { "id": 39, "tasks": ["13.2"] },
    { "id": 40, "tasks": ["13.3"] },
    { "id": 41, "tasks": ["14.1"] },
    { "id": 42, "tasks": ["14.2"] },
    { "id": 43, "tasks": ["14.3"] },
    { "id": 44, "tasks": ["15.1"] },
    { "id": 45, "tasks": ["15.2"] },
    { "id": 46, "tasks": ["15.3"] },
    { "id": 47, "tasks": ["16.1"] },
    { "id": 48, "tasks": ["16.2"] },
    { "id": 49, "tasks": ["16.3"] },
    { "id": 50, "tasks": ["16.4"] },
    { "id": 51, "tasks": ["16.5"] },
    { "id": 52, "tasks": ["16.6"] },
    { "id": 53, "tasks": ["16.7"] },
    { "id": 54, "tasks": ["16.8"] },
    { "id": 55, "tasks": ["16.9"] },
    { "id": 56, "tasks": ["16.10"] },
    { "id": 57, "tasks": ["18.1"] },
    { "id": 58, "tasks": ["18.2"] },
    { "id": 59, "tasks": ["18.3"] },
    { "id": 60, "tasks": ["19.1"] },
    { "id": 61, "tasks": ["19.2"] },
    { "id": 62, "tasks": ["19.3"] },
    { "id": 63, "tasks": ["20.1"] },
    { "id": 64, "tasks": ["20.2"] },
    { "id": 65, "tasks": ["20.3"] },
    { "id": 66, "tasks": ["21.1"] },
    { "id": 67, "tasks": ["21.2"] },
    { "id": 68, "tasks": ["21.3"] },
    { "id": 69, "tasks": ["23.1"] },
    { "id": 70, "tasks": ["23.2"] },
    { "id": 71, "tasks": ["23.3"] },
    { "id": 72, "tasks": ["24.1"] },
    { "id": 73, "tasks": ["24.2"] },
    { "id": 74, "tasks": ["24.3"] },
    { "id": 75, "tasks": ["24.4"] },
    { "id": 76, "tasks": ["24.5"] },
    { "id": 77, "tasks": ["25.1"] },
    { "id": 78, "tasks": ["25.2"] },
    { "id": 79, "tasks": ["25.3"] },
    { "id": 80, "tasks": ["25.4"] },
    { "id": 81, "tasks": ["25.5"] },
    { "id": 82, "tasks": ["25.6"] },
    { "id": 83, "tasks": ["25.7"] },
    { "id": 84, "tasks": ["25.8"] },
    { "id": 85, "tasks": ["27.1"] },
    { "id": 86, "tasks": ["27.2"] },
    { "id": 87, "tasks": ["27.3"] },
    { "id": 88, "tasks": ["28.1"] },
    { "id": 89, "tasks": ["28.2"] },
    { "id": 90, "tasks": ["28.3"] },
    { "id": 91, "tasks": ["29.1"] },
    { "id": 92, "tasks": ["29.2"] },
    { "id": 93, "tasks": ["29.3"] },
    { "id": 94, "tasks": ["29.4"] },
    { "id": 95, "tasks": ["29.5"] },
    { "id": 96, "tasks": ["30.1"] },
    { "id": 97, "tasks": ["30.2"] },
    { "id": 98, "tasks": ["32.1"] },
    { "id": 99, "tasks": ["32.2"] },
    { "id": 100, "tasks": ["32.3"] },
    { "id": 101, "tasks": ["33.1"] },
    { "id": 102, "tasks": ["33.2"] },
    { "id": 103, "tasks": ["33.3"] },
    { "id": 104, "tasks": ["33.4"] },
    { "id": 105, "tasks": ["34.1"] },
    { "id": 106, "tasks": ["34.2"] },
    { "id": 107, "tasks": ["34.3"] }
  ]
}
```
