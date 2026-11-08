---
name: capme-verification
description: Onboarding manual for the capme-verification MCP server and its nine tools. Use when a task mentions verification, the mutation gate, a locked harness, property tests, the vanilla baseline, an arbiter dispute or the showcase report.
---

# capme-verification: onboarding manual

Status: written from requirements.md Req 24 to 26 of the CAPME project. The server (`src/capme_verification/`) was not built when this was written (tasks.md task 3). Tool parameter names beyond those in the requirements are not confirmed. TODO(verify) against `schemas.py` once the server exists.

## What the server does
`capme-verification` is a local stdio MCP server. It checks work done by Kiro agents. It runs deterministic checks only: hashing, running test suites, mutation testing, schema checks, and report generation.

## The rule that matters most
**Hooks and the server never call an LLM** (Req 24.34). The Verifier_Compiler, Builder, Vanilla_Baseline_Agent and Arbiter_Agent are separate Kiro Agent_Steps with their own context and model. The server only checks what they produced. Do not add an LLM call to the server or a hook.

## The nine tools
| Tool | Use it when | Takes | Returns |
|---|---|---|---|
| `run_stage0_consistency` | Before a Tier 2 task starts. Checks the Allen path consistency of the task's EARS timing clauses | `task_id` | `consistent` and a list of contradictions |
| `lock_harness` | After the Verifier_Compiler has written the harness and the checks pass | `task_id` | property IR path, harness file paths, SHA-256 per file. Error if no harness exists |
| `run_locked_harness` | After each Builder attempt | `task_id` | `passed`, `harness_tampered`, per-oracle results with counterexamples |
| `run_mutation_gate` | After each Builder attempt, and again for the vanilla suite | `task_id`, diff base and head commits, suite (`hardened` or `vanilla`) | `mutation_kill_rate`, `surviving_mutants`, `passed` |
| `run_vanilla_baseline` | After the Vanilla_Baseline_Agent has finished | `task_id`, Pre_Fix_Snapshot commit | vanilla comparison fields |
| `log_oracle_event` | After each oracle result, and for the VANILLA_BASELINE summary | one event object | `event_id`, or a validation error |
| `submit_langfuse_trace` | Once per Agent_Step and once per deterministic stage | `task_id`, one trace payload | `langfuse_trace_id`, or null |
| `record_arbiter_resolution` | As the last action of the Arbiter_Agent | `task_id`, resolution, rationale | accepted resolution and changed files, or a rejection |
| `generate_showcase_report` | When you want the comparison report | Verification_Log path | path of the written report |

## Gate rules to remember
- A Tier 2 task is PASSED only if the locked harness passes, `harness_tampered` is false, and the hardened kill rate is 0.85 or higher. Anything else is FAILED, including tool errors and zero mutants (Req 24.23).
- Three consecutive FAILED results send the task to the Arbiter (Req 24.27).
- Vanilla results never change a gate status (Req 26.7).
- `submit_langfuse_trace` returns null if Langfuse is unset, errors, or takes more than 10 seconds. The pipeline continues (Req 24.31).

## Related guides
`run-the-gate`, `arbitrate-a-dispute`, `read-the-showcase-report`, `bootstrap-on-a-new-project`.
