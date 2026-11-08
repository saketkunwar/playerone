---
name: run-the-gate
description: Step-by-step order for running the verification gate on one Tier 2 task with the capme-verification tools. Use when running, ordering or debugging Stage 0, harness lock, locked harness runs, the mutation gate or the vanilla run.
---

# Run the gate for one Tier 2 task

Source: requirements.md Req 24.16 to 24.23, 24.37, 24.38. Each step names who does it.

## Order
1. **Verifier_Compiler Agent_Step** (Verifier model) writes the harness under `tests/properties/<lang>/<task id>/`.
2. **Deterministic checks**, in this order. Stop at the first failure.
   1. `run_stage0_consistency(task_id)`. A contradiction or error is a spec error. Stop.
   2. Red-state check: every stub of the task raises `NotImplementedError`. Stop and name each stub that does not.
   3. `lock_harness(task_id)`. An error or no harness files is a failure. Stop.
3. **Builder Agent_Step** (Builder model), up to 3 attempts. After each attempt:
   1. `run_locked_harness(task_id)`.
   2. `run_mutation_gate(task_id, base, head, "hardened")`. Run it even if step 1 failed.
   3. `log_oracle_event` once per oracle result.
   4. `submit_langfuse_trace` once per Agent_Step and once per deterministic stage.
   5. Record PASSED or FAILED (rule below).
4. After the third consecutive FAILED, run the **Arbiter**. See `arbitrate-a-dispute`.
5. **Vanilla_Baseline_Agent Agent_Step** (Builder model), then `run_vanilla_baseline`, then `run_mutation_gate(..., "vanilla")` on the same diff, then `log_oracle_event` for the VANILLA_BASELINE summary.

## PASSED rule
PASSED only if the locked harness passes, `harness_tampered` is false, and the hardened kill rate is 0.85 or higher. Otherwise FAILED. A tool error and zero generated mutants both count as FAILED.

## Out-of-scope changes
If the Builder changed a file outside `src/` and `tests/unit/` (plus `transport/` for `transport-layer` tasks) or anything under `tests/properties/`, the task is FAILED whatever the other results were.

## Reminders
- The same agent never plays two roles in one context.
- Neither hooks nor the server call an LLM.
- A vanilla result never changes the gate status.
