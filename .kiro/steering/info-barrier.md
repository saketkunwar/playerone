---
inclusion: always
---

# Information barrier: who may read and write what

Source: requirements.md Req 24.20, 24.24, 24.40, 26.2; design.md "Barrier enforcement and its limits".

This file is guidance. Kiro agents run with your filesystem permissions and are not sandboxed (design.md, "Barrier enforcement and its limits"). Violations are detected after the fact by the PostTaskExec hook, not prevented. The hooks and `.kiro/settings/mcp.json` are not installed yet (tasks.md task 3), so until then nothing below is enforced by a gate.

## Rules by role

| Role | May read | May write | Never write |
|---|---|---|---|
| Builder | whole repo, including the locked harness after locking | `src/`, `tests/unit/`, plus `transport/` only for tasks tagged `transport-layer` | `tests/properties/`, `verification/`, `.kiro/` |
| Verifier_Compiler | `requirements.md`, `design.md`, the task's zero-logic stubs | `tests/properties/<lang>/<task id>/` | anything else, and it must not read `src/` implementations |
| Vanilla_Baseline_Agent | `requirements.md`, `design.md`, the implementation at the Pre_Fix_Snapshot | `verification/vanilla/<task_id>/` | everything else |
| Arbiter_Agent | whole repo | `tests/`, the spec's `design.md`, `DISPUTE_RESOLUTION.md` | `src/`, `requirements.md` |

The Vanilla_Baseline_Agent must not read the locked harness, the property IR, hardened counterexamples, Hypothesis_Telemetry, the Verification_Log, the Gate_Status_File, Langfuse traces, `DISPUTE_RESOLUTION.md`, or Arbiter changes (Req 26.2).

## Extra rules
- `src/capme_verification/` may change only in a task tagged `verification-layer` (design V-6, flagged for review).
- Hooks and the `capme-verification` MCP server make no LLM calls (Req 24.34).
- A Builder write, create or delete under `tests/properties/` makes that attempt FAILED (Req 24.40).

## How each rule is enforced
| Rule | Enforcement |
|---|---|
| Builder path scope | enforced elsewhere: PostTaskExec diff check (Req 24.24); not yet installed |
| No Builder writes to `tests/properties/` | enforced elsewhere: PreToolUse hook (Req 24.40) and PostTaskExec; not yet installed |
| Verifier reads only spec and stubs | advisory (prompt text) unless a custom agent permission rule is added in Phase 2 |
| Vanilla read exclusions | advisory; design.md builds a restricted view for the pipeline |
| Arbiter write scope | advisory unless a custom agent permission rule is added in Phase 2 |
