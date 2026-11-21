# Implementation Plan: CAPME Agent Front End

## Overview

The plan runs in seven waves; each leaves something runnable. Wave 0 makes the verification pipeline handle this second spec and settles the facts the design marks NOT YET VERIFIED. Wave 1 builds configuration, the Muse_Provider, the database migrations, the SourceStore and Projects. Wave 2 builds the agent core: kiro-cli over ACP, sessions, Turn_Records and wire events. Wave 3 adds the safety layer: the Permission_Bridge, work verification, ungated detection, budgets and recovery. Wave 4 adds presentation on both clients, the data-centric desk views, and voice. Wave 5 adds audit and operations tools and the catch-up report. Wave 6 is the live end-to-end run and the first real project.

Each Tier 2 component uses the engine's three-task pattern (engine design "Design Amendment A"): (a) locked tests by the Verifier model, (b) implementation by the Builder model, (c) vanilla tests by the Builder model. The (c) tasks are required, not optional. Component ids (A1 to A27) and property ids (A1 to A38) refer to this spec's `design.md`.

Until task 1 is done, the verification pipeline knows only the engine spec, so the Wave 0 tasks are Tier 1 and are checked by hand at the Wave 0 checkpoint.

Engine Waves 4 and 5 are on hold while this plan runs.

Languages: Python 3.12 (backend), TypeScript 5 (Desktop_Client), Kotlin 2 (Android_App).

Test runs follow `.kiro/steering/memory-budget.md`: one heavy job at a time, no parallel test runs, `kiro`, `muse` and `tev1` tests each run on their own, and `tev1` is unloaded after classifier tests.

## Tasks

### Wave 0: Pipeline and facts

- [x] 1. Multi-spec verification pipeline (component A24)
  - _Tier: 1_
  - _Tags: verification-layer_
  - _Requirements: 24.1, 24.2, 24.3, 24.4, 24.5, 24.6_

  - [x] 1.1 Registry, gate status and harness hashes keyed by spec, with migration
    - `capme_verification/tiers.py` v2 registry with `discover_specs`; Gate_Status_File and harness-hash v2 keyed `"<spec>/<task_id>"`; v1 → v2 migration with `.v1.bak`; Property A27 as a Hypothesis test, run by hand at the Wave 0 checkpoint
    - _Tier: 1_
    - _Tags: verification-layer_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 24.1, 24.2, 24.6_

  - [x] 1.2 Hooks, PreToolUse guard, slicer, step script and agent definitions
    - Active-task detection across all specs; harness directory rule with the added `<spec>` segment for non-engine specs (engine paths unchanged); `scripts/spec_slice.py --spec`; `capme_step.py` `spec` input and recipe input; Verifier, Vanilla and Arbiter definitions read the task's spec
    - _Tier: 1_
    - _Tags: verification-layer_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 24.3, 24.4, 24.5_

  - [x] 1.3 Backward-compatibility check
    - Replay one recorded engine gate run (a Tier 2 task from Wave 1 of the engine) after migration and compare the result; run the existing `capme_verification` tests unchanged
    - _Tier: 1_
    - _Tags: verification-layer_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 24.6_

- [x] 2. Settle the open facts
  - _Tier: 1_
  - _Requirements: 3.9, 3.10, 4.3, 4.6, 4.7, 5.2, 13.1_

  - [x] 2.1 kiro-cli ACP facts (tests marked `kiro`)
    - Against kiro-cli in a temporary git repo, record: `session/load` replay marking; `session/cancel` stop reason and pending-permission behaviour; `rawInput` shapes for execute, delete, move and fetch; whether a shell command asks permission; `mcpServers` in `session/new` with a stdio server; whether MCP output appears in `tool_call_update`; MCP tool naming for `--trust-tools` and the flag's value syntax; which of `session/set_mode` and `session/set_config_option` sets the mode; whether `systemd-run --user --scope` keeps the stdio pipes
    - Update `acp-spike.md` with results; any design change goes into `design.md` before task 11 starts
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 3.9, 3.10, 4.3, 4.6, 4.7, 13.1_

  - [x] 2.2 Muse streaming check (tests marked `muse`)
    - Stream one short completion from `muse-spark-1.3` through the `anthropic` SDK at `https://api.meta.ai`; record time to first token, usage fields, and the error types for a bad key; if streaming fails, record the Chat Completions fallback result
    - Update `design.md` A19 with the result
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 5.2, 5.8, 5.9, 5.11_

- [x] 3. Checkpoint: Wave 0
  - Run the engine gate and the `capme_verification` tests; run Property A27 by hand; sync the Tier_Registry for both specs and confirm the engine entries are unchanged; ask the user if questions arise.
  - _Tier: 0_
  - _Model: Builder (Claude Sonnet 5.5)_
  - _Requirements: 24.2, 24.6_

### Wave 1: Foundations

- [x] 4. Configuration (component A23)
  - `config.py` sections `[agent]`, `[muse]`, `[budgets]`, `[limits]` with ranges; unknown-key and range errors with key and line; `config/capme.example.toml` updated with every key, default and range
  - _Tier: 1_
  - _Model: Builder (Claude Sonnet 5.5)_
  - _Requirements: 23.1, 23.2, 23.3, 23.4_

- [x] 5. Muse_Provider (component A19)
  - _Tier: 2_
  - _Requirements: 5.2, 5.4, 5.6_

  - [x] 5.1 (a) Write locked tests for Muse key loading
    - Harness for task 5.2; Property A24
    - _Tier: 2_
    - _Tags: locked-tests_
    - _Model: Verifier (GPT-5.6 Luna)_
    - _Requirements: 5.4, 5.5, 5.6_

  - [x] 5.2 (b) Implement the Muse_Provider
    - `llm/muse_provider.py`: key loader, HTTPS base URL check, streaming and `complete_text`, error mapping (`retryable`, `retry_after`), usage reporting, key added to redaction; `get_provider` gains `muse`; CSP_Pipeline honours non-retryable errors and `Retry-After`
    - _Tier: 2_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 5.2, 5.3, 5.4, 5.5, 5.6, 5.7, 5.8, 5.9, 5.10, 5.11_

  - [x] 5.3 (c) Write vanilla tests for the Muse_Provider
    - _Tier: 2_
    - _Tags: vanilla-tests_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 5.4, 5.6, 5.8_

- [x] 6. Database migrations and engine model extensions (DA-4)
  - L3 `0002_agent.sql` and L4 `0002_sources.sql` as in design Data Models; engine ledger, proposal and wire models (Python, TypeScript, Kotlin) accept nullable `message_id`/`csp_ref` for agent entries, `agent_session_id`, and Defer_Reason UNGATED_ACTION; a test migrates a copy of a populated engine database and compares every pre-existing row; engine ledger tests still pass
  - _Tier: 1_
  - _Model: Builder (Claude Sonnet 5.5)_
  - _Requirements: 7.3, 7.4, 9.4, 10.3, 12.1, 12.7_

- [x] 7. SourceStore (component A9)
  - _Tier: 2_
  - _Requirements: 12.1, 12.6, 12.10_

  - [x] 7.1 (a) Write locked tests for the SourceStore
    - Harness for task 7.2; Properties A15, A16
    - _Tier: 2_
    - _Tags: locked-tests_
    - _Model: Verifier (GPT-5.6 Luna)_
    - _Requirements: 12.1, 12.6, 12.7, 12.8, 12.10_

  - [x] 7.2 (b) Implement the SourceStore
    - `sources/store.py` (`LocalFileSourceStore`, `SyncSourceView`), `extract.py` (text and `pypdf`), `segments.py`, `indexer.py` (incremental scan, skips, ignore patterns, retention); wire `textslice` and the voice path to the project-scoped view in place of `NoSources`; add `pypdf` to `src/pyproject.toml`
    - _Tier: 2_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 12.1, 12.2, 12.3, 12.4, 12.5, 12.6, 12.7, 12.8, 12.9, 12.10_

  - [x] 7.3 (c) Write vanilla tests for the SourceStore
    - _Tier: 2_
    - _Tags: vanilla-tests_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 12.4, 12.7, 12.10_

- [x] 8. Projects (component A4)
  - _Tier: 2_
  - _Requirements: 1.3, 1.5, 1.8_

  - [x] 8.1 (a) Write locked tests for Project validation and default Critical_Scopes
    - Harness for task 8.2; Property A23
    - _Tier: 2_
    - _Tags: locked-tests_
    - _Model: Verifier (GPT-5.6 Luna)_
    - _Requirements: 1.3, 1.4, 1.5, 20.4_

  - [x] 8.2 (b) Implement Projects
    - `agent/projects.py`: store, validation, `effective_scopes`, frozen per-turn copies; REST routes for create, edit, archive and unarchive accepted only from Desktop_Client connections; `project.list` event
    - _Tier: 2_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 1.8, 20.3, 20.4_

  - [x] 8.3 (c) Write vanilla tests for Projects
    - _Tier: 2_
    - _Tags: vanilla-tests_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 1.3, 1.4, 1.5_

- [x] 9. Checkpoint: Wave 1
  - Run all gates and tests for the wave; run the `muse` tests on their own; ask the user if questions arise.
  - _Tier: 0_
  - _Model: Builder (Claude Sonnet 5.5)_
  - _Requirements: 24.6_

### Wave 2: Agent core

- [x] 10. Agent models, backend protocol and the fake ACP agent (component A1)
  - `agent/models.py`, `agent/backend.py`, `agent/tool_table.py`; `tests/unit/fixtures/acp/fake_agent.py` with JSON scenarios (updates, permission requests, expected answers, crash points) built from the facts recorded in task 2.1
  - _Tier: 1_
  - _Model: Builder (Claude Sonnet 5.5)_
  - _Requirements: 2.1, 2.2, 2.3, 2.4, 2.5, 2.7_

- [x] 11. Kiro_ACP_Backend (component A2)
  - _Tier: 2_
  - _Requirements: 3.3, 3.5, 3.15_

  - [x] 11.1 (a) Write locked tests for ACP framing, argv and environment
    - Harness for task 11.2; Properties A1, A28, A29
    - _Tier: 2_
    - _Tags: locked-tests_
    - _Model: Verifier (GPT-5.6 Luna)_
    - _Requirements: 3.2, 3.3, 3.4, 3.5, 3.15_

  - [x] 11.2 (b) Implement the Kiro_ACP_Backend
    - `backends/kiro/acp.py`, `process.py` (scope prefix, env scrub, stderr ring, process table rows), `mapping.py`, `backend.py` (handshake, modes, prompt, cancel, load with replay suppression, stall timer, permission answers)
    - _Tier: 2_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.7, 3.8, 3.9, 3.10, 3.11, 3.12, 3.13, 3.14, 3.15, 4.3, 4.6, 4.7_

  - [x] 11.3 (c) Write vanilla tests for the Kiro_ACP_Backend
    - _Tier: 2_
    - _Tags: vanilla-tests_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 3.3, 3.7, 3.13_

- [x] 12. Turn_Record (component A5)
  - _Tier: 2_
  - _Requirements: 7.3, 7.6, 7.9_

  - [x] 12.1 (a) Write locked tests for the Turn_Record
    - Harness for task 12.2; Properties A6, A25 (record part)
    - _Tier: 2_
    - _Tags: locked-tests_
    - _Model: Verifier (GPT-5.6 Luna)_
    - _Requirements: 7.3, 7.4, 7.6, 7.7, 7.9_

  - [x] 12.2 (b) Implement the Turn_Record
    - `agent/turn_record.py`: canonical JSONL, line storage, close transaction with hashes, immutability triggers in use, redaction, truncation, SourceStore registration with line segments, L4 FTS indexing
    - _Tier: 2_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 7.1, 7.2, 7.3, 7.4, 7.5, 7.6, 7.7, 7.8, 7.9_

  - [x] 12.3 (c) Write vanilla tests for the Turn_Record
    - _Tier: 2_
    - _Tags: vanilla-tests_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 7.4, 7.9_

- [x] 13. Agent_Gateway and sessions (component A3)
  - _Tier: 2_
  - _Requirements: 4.4, 4.12, 18.4_

  - [x] 13.1 (a) Write locked tests for session exclusivity
    - Harness for task 13.2; Property A5
    - _Tier: 2_
    - _Tags: locked-tests_
    - _Model: Verifier (GPT-5.6 Luna)_
    - _Requirements: 4.4, 4.5, 4.12, 18.4_

  - [x] 13.2 (b) Implement the Agent_Gateway
    - `agent/gateway.py`, `agent/sessions.py`: session records, status machine, prompt queue, turn loop, idle suspension, resume, close, delete with kiro-cli option, titles, subscriber sets, process semaphore and memory floor
    - _Tier: 2_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 4.1, 4.2, 4.4, 4.5, 4.6, 4.7, 4.8, 4.9, 4.10, 4.11, 4.12, 16.1, 16.2, 18.4, 18.5, 18.6, 19.6_

  - [x] 13.3 (c) Write vanilla tests for the Agent_Gateway
    - _Tier: 2_
    - _Tags: vanilla-tests_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 4.4, 4.5, 4.8_

- [x] 14. Agent events on the Wire_Protocol (component A13)
  - _Tier: 2_
  - _Requirements: 6.5, 6.7, 6.8_

  - [x] 14.1 (a) Write locked tests for backend wire events
    - Harness for task 14.2; Properties A2 (Python), A3 (server replay), A4
    - _Tier: 2_
    - _Tags: locked-tests_
    - _Model: Verifier (GPT-5.6 Luna)_
    - _Requirements: 6.1, 6.2, 6.3, 6.5, 6.7, 6.8_

  - [x] 14.2 (b) Implement backend wire events
    - `bridge/agent_events.py`: payload models in the event registry, `agent.subscribe` replay from L3, chunk coalescer, extended `hitl.request`, `hitl.request.withdrawn`, `desk.open.request` → `desk.open`
    - _Tier: 2_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 6.1, 6.2, 6.3, 6.4, 6.5, 6.7, 6.8, 9.11, 16.3_

  - [x] 14.3 (a) Write locked tests for the client wire layers
    - Harness for task 14.4; Properties A2 and A3 (client applier) in TypeScript and Kotlin
    - _Tier: 2_
    - _Tags: locked-tests_
    - _Model: Verifier (GPT-5.6 Luna)_
    - _Requirements: 6.1, 6.6, 6.8_

  - [x] 14.4 (b) Implement the client wire layers
    - Desktop `src/agent/wire.ts` and Android `capme/agent/wire`: payload models, per-session applier with gap detection and re-subscribe, `merged_seq_to` handling, withdrawn approvals
    - _Tier: 2_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 6.1, 6.4, 6.6, 6.8, 9.11_

  - [x] 14.5 (c) Write vanilla tests for agent wire events
    - _Tier: 2_
    - _Tags: vanilla-tests_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 6.5, 6.6, 6.7_

- [x] 15. Direct_Backend (component A20)
  - `agent/backends/direct.py` on `CspPipeline.run_turn` with project-scoped retrieval; capabilities; usage to the Budget_Guard interface
  - _Tier: 1_
  - _Model: Builder (Claude Sonnet 5.5)_
  - _Requirements: 2.6, 5.1, 15.7_

- [x] 16. Span_Tool (component A10)
  - _Tier: 2_
  - _Requirements: 13.2, 13.3_

  - [x] 16.1 (a) Write locked tests for the Span_Tool
    - Harness for task 16.2; Property A17 and the Span_Tool part of Property A15
    - _Tier: 2_
    - _Tags: locked-tests_
    - _Model: Verifier (GPT-5.6 Luna)_
    - _Requirements: 13.2, 13.3, 13.4_

  - [x] 16.2 (b) Implement the Span_Tool
    - `agent/span_tool/__main__.py` (FastMCP stdio, read-only L4 URI), `sink.py` (per-session Unix socket, mode 0600, gateway-side checks), `mcpServers` entry in session start and load; Span_Tool tools in the read-only tool table
    - _Tier: 2_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 13.1, 13.2, 13.3, 13.4, 13.5, 13.6_

  - [x] 16.3 (c) Write vanilla tests for the Span_Tool
    - _Tier: 2_
    - _Tags: vanilla-tests_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 13.2, 13.3_

- [x] 17. Checkpoint: Wave 2
  - Run all gates and tests for the wave; run one `kiro` test that starts a session through the gateway, prompts, and resumes; ask the user if questions arise.
  - _Tier: 0_
  - _Model: Builder (Claude Sonnet 5.5)_
  - _Requirements: 4.7, 24.6_

- [x] 17.1 Wire the Turn_Record and Span_Tool into the Agent_Gateway turn loop (components A3, A5, A10)
  - Added after checkpoint 17: tasks 12.2 and 16.2 built `agent/turn_record.py` and `span_tool/sink.py` in isolation, and nothing in 13.2 creates a Turn_Record. In `agent/gateway.py`: open a Turn_Record at turn start (Req 7.1), append every Agent_Event in `seq` order, raw upstream messages and permission decisions as the turn runs through `flush_turn_record_lines` (7.2), close it at turn end with TURN_END, USAGE and `ended_at` (7.3, 7.5 to 7.8); keep replayed messages out of Turn_Records (4.7); start the per-session `SpanSink` with the session and stop it with the session, and record each returned span in the open Turn_Record (13.5). Rerun the gates of 12.2, 13.2 and 16.2 and the 12.2, 13.2 and 16.2 vanilla suites afterwards; extend the Wave 2 `kiro` checkpoint test to assert a stored Turn_Record exists after a live turn
  - _Tier: 1_
  - _Model: Builder (Claude Sonnet 5.5)_
  - _Requirements: 4.7, 7.1, 7.2, 7.3, 7.5, 7.6, 7.7, 7.8, 13.5_

### Wave 3: Safety and work verification

- [x] 18. Autonomy_Policy and Permission_Bridge (components A25, A6)
  - Amended 2026-11-13 (user-approved autonomy levels, Requirement 25): the Autonomy_Policy and its Policy_Profile come first, because the Permission_Bridge and ungated detection use its decisions.
  - _Tier: 2_
  - _Requirements: 9.1, 9.5, 9.7, 9.13, 19.7, 25.4, 25.12_

  - [x] 18.1 Settle the Policy_Profile facts (tests marked `kiro`)
    - Against kiro-cli in a temporary git repo, with `CAPME_KIRO_TEST_MODEL=claude-haiku-5.5`: a generated JSON profile in `~/.kiro/agents/` (name `capme-probe-<uuid>`, deleted afterwards) is listed as a mode and applied by `session/set_config_option`; whether a changed profile is re-read when the mode is re-selected in a running session; whether `effect: ask` exists; whether `exclude` works on an `fs_write` allow rule (a write to an excluded path must arrive as a permission request); how relative and absolute globs are anchored; that allowed actions still arrive as `tool_call` events with their input; whether kiro-cli times out an unanswered `session/request_permission`, and after how long
    - Record results in `acp-spike.md` and update the NOT YET VERIFIED items of design.md "Facts this design relies on" and A25 before task 18.3 starts
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 25.2, 25.11, 25.14_

  - [x] 18.2 (a) Write locked tests for the Autonomy_Policy
    - Harness for task 18.3; Properties A31, A33
    - _Tier: 2_
    - _Tags: locked-tests_
    - _Model: Verifier (GPT-5.6 Luna)_
    - _Requirements: 25.2, 25.3, 25.4, 25.5, 25.12_

  - [x] 18.3 (b) Implement the Autonomy_Policy and the Policy_Profile
    - `agent/autonomy.py`: `decide`, `split_commands`, `render_profile`, `write_profile` (atomic, mode 0600, under `~/.kiro/agents/`; Project `critical_scopes` excluded from the write allow rule, or the 18.1 fallback); Project fields `autonomy`, `routine_commands`, `hard_stop_commands`, `unlisted_action`, `max_turn_min`, and `max_hold_min` up to 1440 at ROUTINE and YOLO, with validation and desk-only edits; Kiro_ACP_Backend handshake step 3c applies and checks the profile (AGENT_POLICY_UNAVAILABLE, fail closed) and re-applies it after an autonomy change
    - _Tier: 2_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 3.2, 25.1, 25.2, 25.3, 25.4, 25.5, 25.11, 25.12, 25.14_

  - [x] 18.4 (c) Write vanilla tests for the Autonomy_Policy
    - _Tier: 2_
    - _Tags: vanilla-tests_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 25.3, 25.4, 25.5_

  - [x] 18.5 (a) Write locked tests for the Permission_Bridge
    - Harness for task 18.6; Properties A7, A8, A9, A10, A11
    - _Tier: 2_
    - _Tags: locked-tests_
    - _Model: Verifier (GPT-5.6 Luna)_
    - _Requirements: 9.1, 9.2, 9.3, 9.4, 9.5, 9.6, 9.7, 9.8, 9.9, 9.10, 9.13, 19.5, 19.7, 20.2, 25.6_

  - [x] 18.6 (b) Implement the Permission_Bridge
    - `agent/permission.py`: Agent_Action builder, HITL_Proposal digest and `clip300`, rationale templates, floors around `classify_risk`, `AgentPermissionExecutor` under `agent:`, decline callback, holds and expiry, request state machine with record-then-send ordering, approval views; autonomy decisions before the gate (DENY → `reject_once` and HARD_STOP_BLOCKED, ALLOW and `unlisted_action` ALLOW below HIGH_CRITICAL → `allow_once`, deferral → RUN_NEEDS_YOU, repeated at half of Max_Hold), each decision recorded in the Turn_Record with the profile hash
    - _Tier: 2_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 9.1, 9.2, 9.3, 9.4, 9.5, 9.6, 9.7, 9.8, 9.9, 9.10, 9.11, 9.12, 9.13, 19.5, 19.7, 20.2, 25.6, 25.7, 25.14_

  - [x] 18.7 (c) Write vanilla tests for the Permission_Bridge
    - _Tier: 2_
    - _Tags: vanilla-tests_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 9.5, 9.8, 9.13, 25.6_

- [x] 19. Work_Verifier (component A8)
  - _Tier: 2_
  - _Requirements: 11.1, 11.2, 11.6_

  - [x] 19.1 (a) Write locked tests for the Work_Verifier
    - Harness for task 19.2; Properties A13, A14
    - _Tier: 2_
    - _Tags: locked-tests_
    - _Model: Verifier (GPT-5.6 Luna)_
    - _Requirements: 11.1, 11.2, 11.6_

  - [x] 19.2 (b) Implement the Work_Verifier
    - `agent/work/diff.py` (git and non-git, limits, unified diffs as `workdiff/` sources), `agent/work/checks.py` (argv, cwd, timeout, scope cap, global lock, TIMEOUT and OUT_OF_MEMORY, `check/` sources, STALE rule, CHECK_UNCAPPED)
    - _Tier: 2_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 11.1, 11.2, 11.3, 11.4, 11.5, 11.6, 11.7, 11.8_

  - [x] 19.3 (c) Write vanilla tests for the Work_Verifier
    - _Tier: 2_
    - _Tags: vanilla-tests_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 11.1, 11.6, 11.8_

- [x] 19.4 Fix Work_Verifier defects found by the vanilla baseline (component A8)
  - _Tier: 1_
  - _Model: Builder (Claude Sonnet 5.5)_
  - _Requirements: 11.1, 11.2, 11.3, 11.4, 11.5, 11.6, 11.7, 11.8_

- [x] 20. Ungated action detection (component A7)
  - _Tier: 2_
  - _Requirements: 10.1, 10.2, 25.8_

  - [x] 20.1 (a) Write locked tests for ungated detection
    - Harness for task 20.2; Properties A12, A32
    - _Tier: 2_
    - _Tags: locked-tests_
    - _Model: Verifier (GPT-5.6 Luna)_
    - _Requirements: 10.1, 10.2, 25.8, 25.9, 25.13_

  - [x] 20.2 (b) Implement ungated detection
    - `agent/ungated.py`: tool-call and diff checks, ledger entries with UNGATED_ACTION, notice and ALERT_CONFLICT, `suspend` and `alert` handling in the gateway; at ROUTINE and YOLO, classification of every completed state-changing tool call as BRIDGE_APPROVED, POLICY_ALLOWED or UNGATED with the turn's Autonomy_Policy, Hard_Stop matches and unapproved changes inside Project `critical_scopes` recorded as Ungated_Actions, no notice for Policy_Allowed actions, RUN_FINISHED at turn end or RUN_NEEDS_YOU (AGENT_QUESTION) when the final message ends with a question, and the `max_turn_min` turn limit (TURN_TIME_LIMIT) excluding WAITING_ON_USER time
    - _Tier: 2_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 10.1, 10.2, 10.3, 10.4, 10.5, 25.8, 25.9, 25.10, 25.13_

  - [x] 20.3 (c) Write vanilla tests for ungated detection
    - _Tier: 2_
    - _Tags: vanilla-tests_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 10.1, 10.2, 10.4, 25.8_

- [x] 21. Budget_Guard and resource limits (component A17)
  - _Tier: 2_
  - _Requirements: 18.2, 18.3_

  - [x] 21.1 (a) Write locked tests for the Budget_Guard
    - Harness for task 21.2; Property A22
    - _Tier: 2_
    - _Tags: locked-tests_
    - _Model: Verifier (GPT-5.6 Luna)_
    - _Requirements: 18.1, 18.2, 18.3_

  - [x] 21.2 (b) Implement the Budget_Guard and limits
    - `agent/budget.py`, `agent/limits.py`: usage ledger, warnings once per day, prompt blocking for Kiro and Muse (Presenter included), memory floor from `MemAvailable`, context warning flag
    - _Tier: 2_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 18.1, 18.2, 18.3, 18.5, 18.6, 18.7_

  - [x] 21.3 (c) Write vanilla tests for the Budget_Guard
    - _Tier: 2_
    - _Tags: vanilla-tests_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 18.2, 18.3_

- [x] 22. Recovery (component A21)
  - `agent/recovery.py`: crash handling, no automatic resend, startup sweep of sessions, requests, proposals and ledger entries, orphan process kill from `agent_processes`, graceful shutdown in the FastAPI lifespan; tests with the fake ACP agent's crash points
  - _Tier: 1_
  - _Model: Builder (Claude Sonnet 5.5)_
  - _Requirements: 19.1, 19.2, 19.3, 19.4, 19.5, 19.6_

- [x] 22.1 Wire the Autonomy_Policy, Permission_Bridge, ungated detection, Budget_Guard and Recovery into the Agent_Gateway (components A3, A6, A7, A17, A21, A25)
  - Added after task 22: tasks 18, 20, 21 and 22 built `agent/autonomy.py`, the Permission_Bridge, ungated detection, the Budget_Guard and `agent/recovery.py` in isolation, and `agent/gateway.py` does not call them yet. In `agent/gateway.py`: route every upstream permission request through the Autonomy_Policy and Permission_Bridge, run ungated detection on tool calls, check the Budget_Guard on each turn and each tool call, and run the Recovery startup sweep and graceful shutdown from the FastAPI lifespan. Rerun the gates of 18, 20, 21 and 22 and their vanilla suites afterwards; extend the Wave 3 `kiro` checkpoint test accordingly
  - _Tier: 1_
  - _Model: Builder (Claude Sonnet 5.5)_
  - _Requirements: 3.2, 9.1, 9.2, 9.3, 9.4, 9.5, 9.6, 9.7, 9.8, 9.9, 9.10, 9.11, 9.12, 9.13, 10.1, 10.2, 10.3, 10.4, 10.5, 11.1, 11.2, 11.3, 11.4, 11.5, 11.6, 11.7, 11.8, 18.1, 18.2, 18.3, 18.5, 18.6, 18.7, 19.1, 19.2, 19.3, 19.4, 19.5, 19.6, 20.2, 25.1, 25.2, 25.3, 25.4, 25.5, 25.6, 25.7, 25.8, 25.9, 25.10, 25.11, 25.12, 25.13, 25.14_

- [x] 23. Checkpoint: Wave 3
  - Run all gates and tests for the wave; run one `kiro` test with an approved write, a declined write, an approved command and an ungated check; run one `kiro` test of a YOLO Project in which a write and a command run without a permission request, a Hard_Stop command is blocked, no Ungated_Action is recorded for the allowed actions, and RUN_FINISHED is sent; ask the user if questions arise.
  - _Tier: 0_
  - _Model: Builder (Claude Sonnet 5.5)_
  - _Requirements: 9.13, 10.1, 24.6, 25.8, 25.9_

- [x] 23.1 Record hardened false negatives found by the vanilla arm in the Verification_Log and Showcase_Report
  - Added after checkpoint 23 (user-approved 2026-11-13): in Wave 3 the vanilla baseline found five real Work_Verifier defects (task 19.4) and a live `kiro` test found one orchestrator defect, all after the Tier 2 gate PASSED (`docs/kiro-workflow.md`, "Defects the hardened pipeline missed"). The Verification_Log has no event or field for this: `Outcome` covers CAUGHT_BUG, PASSED, FALSE_POSITIVE, ARBITER_INVOKED and SPEC_DISPUTE, the VANILLA_BASELINE event carries only the comparison fields of engine Req 26.10, and the report's "false negatives" row (engine Req 26.12) counts vanilla misses only. Add a sanctioned way to record a hardened-arm false negative (task, requirement criterion, defect summary, which arm or test found it, fixing task), a report row and a per-bug section for it, and backfill the six Wave 3 defects through that path; keep `summary_report.md` generated and byte-identical for the same inputs (engine Req 26.18), and keep existing log lines readable (Req 24.7, 24.8)
  - _Tier: 1_
  - _Tags: verification-layer_
  - _Model: Builder (Claude Sonnet 5.5)_
  - _Requirements: 24.7, 24.8_
### Wave 4: Presentation and voice

- [x] 24. Turn_Facts and the Presenter (component A11)
  - _Tier: 2_
  - _Requirements: 8.1, 8.5_

  - [x] 24.1 (a) Write locked tests for Turn_Facts and the fact check
    - Harness for task 24.2; Properties A18, A19
    - _Tier: 2_
    - _Tags: locked-tests_
    - _Model: Verifier (GPT-5.6 Luna)_
    - _Requirements: 8.1, 8.2, 8.5_

  - [x] 24.2 (b) Implement Turn_Facts, CSP 1.1.0 and the Presenter
    - `agent/facts.py` (facts and the `facts/` source), Python CSP model `fact_assertion` and `SUPPORTED_CSP_VERSION = "1.1.0"`, `agent/presenter.py` (sources, segment budget, prompt section, fact check, Belnap and earcon recompute, `csp_citations`, failure and budget-blocked states, `on_demand`)
    - _Tier: 2_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 8.1, 8.2, 8.3, 8.4, 8.5, 8.6, 8.8, 17.1, 20.5_

  - [x] 24.3 (c) Write vanilla tests for the Presenter
    - _Tier: 2_
    - _Tags: vanilla-tests_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 8.5, 8.6_

  - [x] 24.4 Client CSP 1.1.0 models
    - TypeScript and Kotlin CSP models accept the optional `fact_assertion`; existing engine client tests and render fixtures still pass
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 8.4_

- [x] 25. Agent_View_Compiler and data-centric views (components A12, A26)
  - Amended 2026-11-13 (user-approved, Requirement 26): tasks 25.5 to 25.10 add the View_Spec, the Data_Catalog and the desktop View_Compiler before the desktop screens of task 26 are built on them.
  - _Tier: 2_
  - _Requirements: 14.1, 17.3, 26.4, 26.5_

  - [x] 25.1 (a) Write locked tests for the Agent_View_Compiler ports
    - Harness for tasks 25.2 and 25.3; Property A20 (TypeScript and Kotlin) on shared fixtures in `tests/unit/fixtures/agent_view/`
    - _Tier: 2_
    - _Tags: locked-tests, ui-layout_
    - _Model: Verifier (GPT-5.6 Luna)_
    - _Requirements: 8.7, 14.1, 14.2, 14.3, 14.4, 14.5, 17.3_

  - [x] 25.2 (b) Implement the TypeScript Agent_View_Compiler
    - `src/desktop/src/agent/compiler.ts`, `model.ts`; mobile cells through the engine Viewport_Verifier
    - _Tier: 2_
    - _Tags: ui-layout_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 8.6, 8.7, 10.6, 14.1, 14.2, 14.3, 14.4, 14.5, 14.6, 18.7_

  - [x] 25.3 (b) Implement the Kotlin Agent_View_Compiler
    - `com.example.capme.agent.AgentViewCompiler` and model; same fixtures as task 25.2
    - _Tier: 2_
    - _Tags: ui-layout_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 8.6, 8.7, 10.6, 14.1, 14.3, 14.4, 14.5, 14.6, 18.7_

  - [x] 25.4 (c) Write vanilla tests for the Agent_View_Compiler ports
    - _Tier: 2_
    - _Tags: vanilla-tests_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 14.1, 14.4_

  - [x] 25.5 (a) Write locked tests for the View_Spec validator and the Data_Catalog
    - Harness for task 25.6; Properties A34, A36 (session entries of design A26)
    - _Tier: 2_
    - _Tags: locked-tests_
    - _Model: Verifier (GPT-5.6 Luna)_
    - _Requirements: 26.1, 26.2, 26.3, 26.4_

  - [x] 25.6 (b) Implement the View_Spec, the Component_Registry, the session Data_Catalog and the view route
    - `capme/views/spec.py` (models of design A26, `export_schemas()` so the TypeScript types are generated), `registry.py` (kinds, accepted shapes, layout prop schemas, exported as `component_registry.json` for the desktop build), `catalog.py` (the six session entries), `validate.py` (schema, registry and limit checks, default-template fallback, never raises), `templates/session_summary.json`, `GET /api/agent/sessions/{sid}/views/{template_id}` returning the View_Document with `data_sha256`
    - _Tier: 2_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 26.1, 26.2, 26.3, 26.4, 26.10_

  - [x] 25.7 (c) Write vanilla tests for the View_Spec validator and the Data_Catalog
    - _Tier: 2_
    - _Tags: vanilla-tests_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 26.2, 26.4_

  - [x] 25.8 (a) Write locked tests for the View_Compiler
    - Harness for task 25.9; Property A35 (TypeScript, fast-check), with the View_Spec and View_Data types generated by task 25.6
    - _Tier: 2_
    - _Tags: locked-tests_
    - _Model: Verifier (GPT-5.6 Luna)_
    - _Requirements: 26.5, 26.6, 26.7, 26.8, 26.11_

  - [x] 25.9 (b) Implement the View_Compiler and the View_Components
    - `src/desktop/src/views/compile.ts` (pure `compileView`), `format.ts`, `components/` with one component per registry kind and the `fallback` table, `charts/svg.ts` (scales and ticks; no chart dependency), `graph/layout.ts` (layered layout), view actions to the existing routes (no approve, decline or pin), `text` through the Markdown settings of design A12 with an author label
    - _Tier: 2_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 26.5, 26.6, 26.7, 26.8, 26.9, 26.11, 26.12_

  - [x] 25.10 (c) Write vanilla tests for the View_Compiler
    - _Tier: 2_
    - _Tags: vanilla-tests_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 26.5, 26.6, 26.8_

- [x] 26. Desktop_Client agent screens
  - _Tier: 1_
  - _Requirements: 14.2, 14.7, 14.8_

  - [x] 26.1 Project home and Project editor
    - Project list, create, edit, archive, Source_Folders with labels, Critical_Scopes (defaults shown read-only), Check_Commands, budgets, ignore lists; session list per Project; pending approval counts
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 1.6, 14.8, 20.3_

  - [x] 26.2 Session view and approvals
    - Renders the Agent_View plan: timeline, side-by-side diff approval cards with the engine DESKTOP_DIFF two-step confirm, facts, CSP panel, checks with "run check", usage bar with compaction, raw panel; sanitized Markdown (`markdown-it`, `html: false`); `desk.open` banner; stop and stop-and-clear; mode picker from advertised modes; a Summary tab that renders the `session_summary` View_Template through the View_Compiler of task 25.9
    - _Tier: 0_
    - _Tags: ui-layout_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 2.8, 4.3, 4.6, 9.12, 14.2, 14.7, 16.3, 16.4, 18.7, 26.10_

  - [x] 26.3 Sources page, budget page and ungated review
    - Source list with skips and reasons; budget usage and limits with the "turn can overrun" note; UNGATED_ACTION review and resolve
    - _Tier: 0_
    - _Tags: ui-layout_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 10.4, 12.4, 18.2, 18.3_

- [x] 27. Android_App agent screens
  - Amended 2026-11-13 (user-approved): task 27.1 adds the connect screen first (Req 16.5–16.8), so the phone or a tablet can reach the backend; the former 27.1 and 27.2 are now 27.2 and 27.3.
  - _Tier: 1_
  - _Requirements: 14.3, 14.4, 16.3, 16.5_

  - [x] 27.1 Connect screen and stored connection (component A13)
    - `com.example.capme.connect` per the "Android connection setup" paragraph of design A13: connect screen (backend `https://` address, masked token, "Test connection" with CONNECTED, UNREACHABLE, TLS_FAILED, TOKEN_REJECTED, NOT_CAPME), `ConnectionStore` with the token encrypted under an Android Keystore AES-GCM key and excluded from backup, settings entry to change or delete; wire the stored values into `CapmeCallSession.start`; replace the `MainActivity` stub's start-up with "connect screen if no stored connection, else the Project list"; unit tests for the result mapping and the store (Keystore behind an interface); one manual run on the USB phone against the backend over Tailscale
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 16.5, 16.6, 16.7, 16.8, 20.1_

  - [x] 27.2 Project list and session start
    - Non-archived Projects, start or open sessions, backend choice; no create or edit
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 1.6, 2.8, 16.1, 16.2_

  - [x] 27.3 GLANCEABLE_MOBILE and DEEP_AUDIT_MOBILE session views
    - Compose rendering of the Agent_View plan: status label, headline, counters, thumb-zone approval dock, bottom-sheet deep audit with unified diffs, "Open on desk" sending `desk.open.request`
    - _Tier: 0_
    - _Tags: ui-layout_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 14.3, 14.4, 14.6, 14.7, 16.3_

- [x] 28. Voice and earcons (components A14, A15)
  - _Tier: 2_
  - _Requirements: 15.3, 15.4_

  - [x] 28.1 (a) Write locked tests for the milestone scheduler
    - Harness for task 28.2; Property A21
    - _Tier: 2_
    - _Tags: locked-tests_
    - _Model: Verifier (GPT-5.6 Luna)_
    - _Requirements: 15.3, 15.4_

  - [x] 28.2 (b) Implement agent voice
    - `agent/voice.py`: read-back controller with the 2 s send and stop phrases, fixed acknowledgements within the engine Req 15.15 budget, agent intents (stop, status, approve, decline, pin), milestone scheduler, Direct_Backend fallback when no session is open
    - _Tier: 2_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 15.1, 15.2, 15.3, 15.4, 15.5, 15.7_

  - [x] 28.3 Earcons AGENT_DONE and AGENT_FAILED
    - Enum values in Python, TypeScript and Kotlin; synthesis per design A15 on both clients; agent dedupe keys; earcon duration tests extended
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 15.6_

  - [x] 28.4 (c) Write vanilla tests for agent voice
    - _Tier: 2_
    - _Tags: vanilla-tests_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 15.1, 15.3, 15.4_

- [x] 29. Checkpoint: Wave 4
  - Run all gates and tests for the wave, including the Desktop and Android builds; open the Summary tab of a fake-agent session and check every tile and row against that session's Turn_Facts; one manual pass on the USB phone (glance view, approval tap, earcons); ask the user if questions arise.
  - _Tier: 0_
  - _Model: Builder (Claude Sonnet 5.5)_
  - _Requirements: 14.1, 15.6, 24.6, 26.10_

### Wave 5: Audit and operations

- [x] 30. Hydration, audit export, verify and the catch-up report (components A16, A27)
  - Amended 2026-11-13 (user-approved, Requirement 27): tasks 30.4 to 30.8 add the Project_Report on the A26 view layer and the audit navigation of task 30.2.
  - _Tier: 2_
  - _Requirements: 17.5, 17.6, 20.6, 27.8, 27.11_

  - [x] 30.1 (a) Write locked tests for audit export and verify
    - Harness for task 30.2; Property A30 and the bundle part of Property A25
    - _Tier: 2_
    - _Tags: locked-tests_
    - _Model: Verifier (GPT-5.6 Luna)_
    - _Requirements: 17.5, 17.6, 20.6_

  - [x] 30.2 (b) Implement hydration routes, export and verify
    - REST routes for stored turns, CSPs and source bytes; `capme/audit/export.py` (bundle, manifest, redaction, final secret scan), `verify.py`, `__main__.py`; deletion with snapshot garbage collection; desktop audit navigation from ledger entry to bytes and from action to decision and diff hash
    - _Tier: 2_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 17.1, 17.2, 17.4, 17.5, 17.6, 17.7, 20.6_

  - [x] 30.3 (c) Write vanilla tests for audit export and verify
    - _Tier: 2_
    - _Tags: vanilla-tests_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 17.6_

  - [x] 30.4 (a) Write locked tests for the Project_Report and the Report_Arranger
    - Harness for task 30.5; Properties A37, A38, and Property A36 for the project entries of design A27
    - _Tier: 2_
    - _Tags: locked-tests_
    - _Model: Verifier (GPT-5.6 Luna)_
    - _Requirements: 27.1, 27.3, 27.5, 27.6, 27.8, 27.11_

  - [x] 30.5 (b) Implement the Project_Report backend
    - L3 migration `0003_reports.sql` (`view_markers`, `project_reports`); the project Data_Catalog entries of design A27, including the `graph` of fail-then-pass chains; `capme/views/report.py` (window, store, reopen without recomputation, mark seen forward only); `capme/views/arranger.py` (prompt with section keys, shapes, alternatives and counts only; Arrangement validation and the digit rule; default arrangement; Budget_Guard as Presenter usage); View_Templates `catch_up`, `failures_and_fixes`, `what_changed`, `cost`; the routes of design A27
    - _Tier: 2_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 27.1, 27.3, 27.4, 27.5, 27.6, 27.8, 27.11, 20.5_

  - [x] 30.6 (c) Write vanilla tests for the Project_Report
    - _Tier: 2_
    - _Tags: vanilla-tests_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 27.1, 27.6, 27.11_

  - [x] 30.7 Desktop catch-up report page
    - Unseen counts on the project home; `views/ReportPage.tsx` with window picker (since last viewed or a date range), template picker, "default layout" label, "Written by the model, not verified" label on narratives, links from every row, point and node through the audit navigation of task 30.2, stored report list, and "Mark as seen"; rendered through the View_Compiler of task 25.9
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 27.2, 27.7, 27.9_

  - [x] 30.8 Agent-drawn Mermaid diagrams on the desk
    - Add `mermaid` at a pinned version to `src/desktop/package.json`, loaded lazily; `views/mermaid.tsx` with `securityLevel: 'strict'` and `htmlLabels: false`, the label "Diagram drawn by the agent", and code fallback on error; used for fenced `mermaid` blocks in the Agent_View timeline and in `text` View_Data with author AGENT
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 27.10, 14.7_

- [x] 31. Spec_Inspector (component A18)
  - _Tier: 2_
  - _Requirements: 21.1, 21.3_

  - [x] 31.1 (a) Write locked tests for the Spec_Inspector
    - Harness for task 31.2; Property A26
    - _Tier: 2_
    - _Tags: locked-tests_
    - _Model: Verifier (GPT-5.6 Luna)_
    - _Requirements: 21.1, 21.3, 21.4_

  - [x] 31.2 (b) Implement the Spec_Inspector
    - `capme/inspect/` parser, verdict, CLI (`--json`), `GET /api/projects/{id}/inspect`, project-home panel; reads v1 and v2 gate files
    - _Tier: 2_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 21.1, 21.2, 21.3, 21.4, 21.5, 21.6_

  - [x] 31.3 (c) Write vanilla tests for the Spec_Inspector
    - _Tier: 2_
    - _Tags: vanilla-tests_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 21.3, 21.5_

- [x] 32. Doctor and metrics (component A22)
  - `capme/doctor.py` with every check of design A22 and `GET /api/doctor`; per-turn metrics and permission waits; metrics page with p50 and p95 per Project and backend
  - _Tier: 1_
  - _Model: Builder (Claude Sonnet 5.5)_
  - _Requirements: 22.1, 22.2, 22.3, 22.4, 22.5_

- [x] 33. Checkpoint: Wave 5
  - Run all gates and tests for the wave; run the Doctor; export one session and verify it; run the Spec_Inspector on this repo; generate a catch-up report for a Project with several fake-agent sessions, reopen it and check it renders the same, then mark it seen; ask the user if questions arise.
  - _Tier: 0_
  - _Model: Builder (Claude Sonnet 5.5)_
  - _Requirements: 17.6, 21.6, 22.4, 27.8_

### Wave 6: Release

- [x] 34. End-to-end and live tests
  - _Tier: 1_
  - _Requirements: 9.13, 15.6, 16.3_

  - [x] 34.1 Desktop end-to-end (Playwright, fake ACP agent)
    - Start a session, approve a write on the desk, see facts and a Presenter CSP on an injected provider, export and verify the session
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 9.12, 14.2, 17.5_

  - [x] 34.2 Android instrumentation on the USB phone
    - Join a session, receive a MEDIUM permission request in GLANCEABLE_MOBILE, tap Approve, hear PROMPT_HITL then AGENT_DONE with engine Req 9.8 timing; "Open on desk" reaches the desktop
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 14.4, 15.6, 16.3_

  - [x] 34.3 Live kiro-cli and Muse run (tests marked `kiro` and `muse`)
    - A real session in a temporary git repo: approved write, declined write, approved command, HIGH_CRITICAL write deferred from KINETIC and approved at the desk, ungated check, Presenter on Muse, budget warning with a low test budget
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 8.3, 9.8, 9.13, 10.1, 18.2_

  - [x] 34.4 Security pass
    - Secret scan of logs, records, exports and the repo; bind and bearer-token checks; child environment check on a live child; Muse auth file mode check
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 3.5, 5.6, 20.1, 20.6_

- [ ] 35. First real project
  - Run the Evidence Desk from `docs/midpoint-application.md` as a Project: Source_Folder `pre-plans/` (PDFs), questions on desk and phone, a comparison, a planted conflict, a critical-scope action with double confirmation; then this repo as a second Project with the Spec_Inspector and a small real coding task through kiro-cli
  - Write measured numbers (latency p50 and p95, credits and tokens per turn, Presenter success rate) and every problem found to `docs/agent-frontend-first-project.md`; anything not measured is written as NOT YET MEASURED
  - _Tier: 0_
  - _Model: Builder (Claude Sonnet 5.5)_
  - _Requirements: 12.2, 14.8, 21.6, 22.2_

- [ ] 36. Final checkpoint
  - Run all gates and tests of both specs (memory-budget broad check, three separate commands); confirm every Tier 2 task of this spec has a PASSED gate entry; run the Spec_Inspector on this repo; ask the user if questions arise.
  - _Tier: 0_
  - _Model: Builder (Claude Sonnet 5.5)_
  - _Requirements: 21.3, 24.6_

- [ ] 37. Android app usability (added 2026-11-18 at the user's request after the first phone run)
  - The user found the Android_App hard to use: the connect screen hides its first field, the token must be typed by hand, and the other screens were built to meet requirement checks, not for a person holding a phone. This task keeps every existing requirement (thumb-zone controls, glance limits, token masking and Keystore storage).

  - [ ] 37.1 Connect screen
    - Proper layout (app bar, system and keyboard insets, scrolling); address pre-filled for debug builds from a Gradle property; token filled by paste, a debug-only adb launch extra, or a QR scan of the desk's connect code, never built into the APK; address and token under an Advanced section; one Connect button that tests and saves in one step; plain-language errors
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 16.5, 16.6, 16.8_

  - [ ] 37.2 Screen-by-screen upgrade of the remaining screens (design agreed with the user first)
    - Screenshot every screen on the device, list the problems, agree a design with the user, then build; keep thumb-zone and glance rules or change the spec on purpose
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 14.4, 14.5, 16.1_

- [ ] 38. Catch-up report you can audit and recover from (added 2026-11-20 at the user's request after the report failed with "request failed (500)")
  - Fix the report, write the records it needs, add a model-written narrative whose every claim is checked against the stored records, link every item to its evidence, and add a per-session brief. Requirement 28 and design A28 are additive: Requirement 27 and its Arrangement narrative stay as the fallback.

  - [x] 38.1 Name the failure and reproduce it
    - Report routes map an unexpected exception to `REPORT_FAILED: <type>` and a locked database to `REPORT_BUSY`, with the traceback in the log; the L3 store waits for the lock and writes off the event loop; the page shows the status and detail and offers Retry
    - A test builds L3 with the real migrations and generates every template for an empty window, a populated window and a window with a concurrent writer
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 28.10_

  - [x] 38.2 Harden the generation path
    - Reports need no agent stack; the Arranger call has a 20 s timeout and a broken budget check falls back; fractional credits are kept; node titles and props survive arranging; the desktop validates a report response, shows a local message for a report it cannot draw, and says when nothing happened in the window
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 28.4, 28.10_

  - [x] 38.3 Spec amendment: Requirement 28 and design A28
    - Add Requirement 28, design A28, Properties A39 and A40 and the error rows; Requirement 27 is not changed
    - Run `python -m capme_verification.tiers sync`
    - _Tier: 0_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 28.1_

  - [x] 38.4 Record permission requests
    - Insert a RECEIVED row for every request, including `trusted_tools` and project reads (no proposal id); write the terminal state and `answered_at` in the write that precedes the answer, inside the fail-closed path of Req 19.5; `_answer` takes the target state so expiry, decline, deny and cancel differ
    - Row volume is NOT YET MEASURED; the report counts auto-answered rows and does not list them
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 28.1_

  - [x] 38.5 Record check runs and run them after a turn
    - `record_check_run` inserts at start and updates at end; a post-turn runner started from `end_turn` as its own task splits each check command with `shlex` and calls `run_check`; TIMEOUT, OUT_OF_MEMORY and REFUSED still get a row; the turn never waits
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 28.2_

  - [x] 38.6 Record budget warnings
    - `BudgetGuard` gets an optional `warning_sink`, called only when the warning is new; the stack writes `budget_warnings` with `INSERT OR IGNORE`
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 28.3_

  - [x] 38.7 Deterministic briefing
    - Bounded loader for prompt, stop reason, final message excerpt, commands and decisions from `turn_record_lines`; `compute_facts` accepts camelCase and snake_case keys; catalog entries `project.activity_log` and `project.session_cards`; refs with the session prefix on every row; session titles instead of ids
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 28.4_

  - [x] 38.8 Drill-down
    - Ref parser by kind, `OPEN_LEDGER` and `OPEN_CLAIM` actions, links on charts and graph nodes, an audit target in `Page` that `AuditPage` opens and marks, a check-run route, and `openTurn` in the session Summary tab; Back returns to the report
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 28.12_

  - [ ] 38.9 Verified narrative engine
    - Evidence_Digest, CSP request with timeout, budget gate and one retry, `validate_csp`, verification in the order record match, literal check, `derive()`; contradicted claims through `mark_claim_conflict` only; at most 8 claims, 3 propositions and 2 spans; Jev readiness check and label; CSP stored in `csp_history`; `question` hook
    - tev1 span-entailment latency is NOT YET MEASURED and is measured here
    - _Tier: 2_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 28.5, 28.6, 28.7, 28.8, 28.9, 28.10, 28.11, 28.14, 28.15_

  - [x] 38.10 Narrative in the report page
    - Summary header with the dropped count, three claim groups with basis labels, derivation styling for claims, claim to span to snapshot-bytes drill-down through the audit page
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 28.7, 28.8, 28.9, 28.12_

  - [x] 38.11 Session brief, backend
    - Template `session_brief`, catalog entries, and `load_session_state` with ids, per-row timestamps and refs
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 28.13_

  - [x] 38.12 Session brief in the session view
    - Render the brief above the tabs and refetch it when a turn ends
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 28.13_

  - [ ] 38.13 End to end and wiring
    - Extend the Playwright report test so the data comes from the real writers where possible, add Back and Forward steps, rebuild the desktop app, and run the checks as three separate commands
    - _Tier: 1_
    - _Model: Builder (Claude Sonnet 5.5)_
    - _Requirements: 28.12, 28.13_
