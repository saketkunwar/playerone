# Workflow vs spec tasks plus hooks

Status: **recipe written, not run, not validated by Kiro's `validate_workflow`.** Nothing below is a measured result.

This is a comparison, not a replacement. The spec's default mechanism stays Kiro spec tasks plus hooks (design.md, Design Amendment A). Req 24.39 allows a Kiro Workflow as an alternative with no requirement change.

## Files

| Path | Purpose |
|---|---|
| `.kiro/workflows/capme-tier2-feature.workflow.json` | The recipe. Inputs: `task_id` (the (b) task, such as `12.2`), `component` (display name), `language` (`python`, `desktop` or `android`) |
| `.kiro/workflows/scripts/capme_step.py` | Adapter for the workflow `command` watch node (see "Why an adapter") |

Doc sources: https://kiro.dev/docs/workflows and https://kiro.dev/docs/workflows/authoring (read in full this session).

## Recipe shape

```
tier-lookup (watch: describe)          Req 24.12 to 24.14
verifier   (capme-verifier-compiler, gpt-5.6-luna)
repeat builder-attempts (max 3, stops when gate.json "stop" is true)
  checks-and-lock (watch: hook pre)    Req 24.15 to 24.19
  builder   (capme-builder, claude-sonnet-5.5, effort medium)
  gate      (watch: hook post)         Req 24.21 to 24.27
arbiter    (capme-arbiter, claude-opus-5.5)       guard: runs only if status is ARBITRATING
vanilla    (capme-vanilla-baseline, claude-sonnet-5.5, effort medium)   guard: runs only if status is PASSED
vanilla-run (watch: hook backfill)     Req 24.38
```

Model and effort are set on each step. The docs resolve the model in this order: step, workflow default, parent session, agent default. Without a step-level setting, the parent chat's model would override each agent's `model` field.

## Why an adapter

The docs describe no plain "run a command" step. The only documented way to run a program is a `watch` node with `handler: "command"`. That handler sends one JSON object on stdin and expects one JSON object on stdout, and treats exit 2 as a failed node. The pipeline hook CLI speaks a different protocol (Kiro hook stdin JSON; exit 2 blocks). `capme_step.py` translates between the two.

What the adapter does and does not do:
- Makes no LLM call.
- Only reads `verification/tier_registry.json` and `verification/gate_status.json`. It never writes them.
- Writes only `.kiro/workflow-output/<task_id>/gate.json`, which the recipe uses to decide when to stop the loop.
- Fails closed: any problem exits 2, which fails the node and stops the run. This is how Req 24.39 realises exit code 2 here.
- A FAILED gate status is a normal result, not a node failure, because PostTaskExec never blocks (Req 24.21).
- Offline tested only for its failure paths (missing bootstrap, bad task id, bad input). Its success paths are untested because `src/capme_verification/` does not exist yet.

Enforcement label: the adapter's stop-on-failure is **enforced elsewhere** (workflow runtime plus the pipeline's exit codes).

## Mapping of hook criteria (Req 24.11 to 24.29, and 24.40) to workflow steps

"Bundled" means the check runs inside the pipeline's `hook pre` or `hook post` command, as in the hook design, and the workflow step only invokes it. The design documents no standalone CLI for Stage 0, the red-state check or `lock_harness`.

| Req 24 criterion | What it requires | Workflow step | Status |
|---|---|---|---|
| 11 | PreTaskExec hook file `verification-pretask.json` | no file; replaced by `checks-and-lock`, which runs `hook pre` | mapped (24.39) |
| 12 | Read task tier from the Tier_Registry | `tier-lookup`, and again inside `hook pre` | mapped |
| 13 | Absent task: treat as Tier 2, warn | `tier-lookup` payload `warning`, passed to the Verifier prompt | mapped |
| 14 | Missing or unparsable registry or gate file: exit 2 | `tier-lookup` exits 2 for the registry. `hook pre` covers both files | mapped |
| 15 | Block when an earlier Tier 2 task is FAILED, ARBITRATING or RERUN | `checks-and-lock` (inside `hook pre`; exit 2 fails the node and stops the run) | mapped, bundled |
| 16 | Run `run_stage0_consistency` | `checks-and-lock` | mapped, bundled. TODO(verify): Stage 0 arrives only in tasks.md task 33.1 |
| 17 | Contradiction or tool error: exit 2 | `checks-and-lock` | mapped, bundled |
| 18 | Red-state check on stubs | `checks-and-lock` | mapped, bundled. TODO(verify): needs a `_Stubs:_` line (tasks.md Notes) |
| 19 | Run `lock_harness` after the Verifier step; fail closed | `verifier` runs first, then `checks-and-lock` | mapped, bundled. TODO(verify): the design's `pre` pseudocode still shows the superseded `generate_locked_harness`. Confirm `pre` calls `lock_harness` |
| 20 | Verifier reads only spec and stubs | `verifier` agent (`capme-verifier-compiler`) | mapped, **advisory** (see agents-notes.md) |
| 21 | PostTaskExec hook file; records status, does not block | no file; `gate` runs `hook post` and does not fail on FAILED | mapped (24.39) |
| 22 | Run locked harness, then mutation gate, log events, Langfuse traces | `gate` | mapped, bundled |
| 23 | PASSED only if harness passes, not tampered, kill rate 0.85 or higher | `gate` | mapped, bundled |
| 24 | Out-of-scope or `tests/properties/` change makes the task FAILED | `gate` (diff check in `hook post`) | mapped, bundled. TODO(verify): `base` is set by `pre` in every loop iteration, so each attempt is judged on its own diff |
| 25 | Tier 0 checks | none | **NOT MAPPED.** The recipe is Tier 2 only. A Tier 0 task needs another recipe or the hook route |
| 26 | Tier 1 checks | none | **NOT MAPPED.** Same reason |
| 27 | Third consecutive FAILED sets ARBITRATING, then the Arbiter runs | `gate` (hook sets ARBITRATING), loop stops on it, then `arbiter` | mapped, with a weaker guard (see below) |
| 28 | BOTH: discard Arbiter edits under `tests/properties/`, regenerate harness with a new Verifier step, lock again | the discard is done by the pipeline. The regeneration needs the recipe to run again | **CANNOT BE MAPPED in one run.** There is no way to loop back to `verifier` after `arbiter`. Relaunch the recipe; status RERUN lets it run |
| 29 | `record_arbiter_resolution` sets RERUN or WAIVED | `arbiter` calls the tool | mapped, but a WAIVED task skips `vanilla`, which differs from Req 24.37 (see below) |
| 40 | Block Builder writes to `tests/properties/` before they happen; always record FAILED | `capme-builder` has a native `fs_write` deny. FAILED is recorded by `gate` | mapped, **partly**. The deny does not cover shell commands. The design's PreToolUse hook is not part of a workflow |
| 24.37 | Run the whole sequence in order | the recipe order | mapped |
| 24.38 | Vanilla step, then `run_vanilla_baseline`, vanilla mutation gate, `log_oracle_event` | `vanilla`, then `vanilla-run` | mapped, **unconfirmed.** TODO(verify): design.md documents `hook backfill` only for vanilla suites of earlier waves (tasks.md task 32.2) |

## Known gaps and deviations

1. **No conditional node.** The documented node types are `step`, `sequence`, `repeat`, `parallel` and `watch`. To skip the Arbiter or the Vanilla step, I put a "GUARD FIRST" instruction at the start of their prompts. An Opus step and a Sonnet step therefore start even when they are not needed, and the guard is **advisory** (prompt text). The credit cost of an unneeded start is NOT YET MEASURED.
2. **Vanilla runs only after PASSED.** Req 24.37 does not say this. After an Arbiter resolution the code is not final, so the recipe skips vanilla and the adapter skips `vanilla-run`. WAIVED tasks therefore get no vanilla comparison.
3. **Tier 0 and Tier 1** are not covered (criteria 25 and 26).
4. **Single-run limit.** There is no loop back after the Arbiter. A second launch is required for RERUN.
5. **Pipeline CLI is unconfirmed.** `hook pre|post|backfill`, the payload fields `task_id` and `tasks_file`, and the layouts of the registry and gate files all come from design.md. `src/capme_verification/` does not exist yet. The design says the payload field names are confirmed during bootstrap against a captured payload.
6. **`hook pre` runs once per attempt.** Stage 0 and the red-state check therefore re-run on attempts 2 and 3. Whether that is harmless is TODO(verify).
7. **Failure status after a failed node.** The docs do not say what the run-level status is after a `command` watch fails (exit 2). TODO(verify) on the first run.
8. **Workflow agents.** The docs require a workflow step agent to be a bundled `wf-*` agent or one in `.kiro/agents/`. Whether Markdown agents with `permissions` and `includeMcpJson` load inside a workflow is TODO(verify).
9. **Workspace trust.** Workspace recipes load only when the workspace is trusted.
10. **Not validated by Kiro.** I could not call `validate_workflow` from here. I checked unique IDs, step count, nesting depth, required fields, template references, `stopCondition` path rules, model IDs and agent names with a local script only.
11. **Mutation sequencing.** Within one task the sequence is strictly linear, which matches design.md's rule that the dependency graph is sequential (V-2).

## Dry-run plan (do not run before the prerequisites are met)

**Candidate component: task 12.2, Allen_Verifier** (`capme/epistemic/allen.py` and `conflicts.py`, with the locked-test task 12.1 and the vanilla task 12.3).

Why: it is Python only, so no TypeScript or Kotlin mutation runner is needed. It is mostly pure logic (Allen relations and a composition table), so a locked property harness has clear properties (Properties 15, 16 and 17 in tasks.md). Its requirement list (7.8, 12.x) does not include the Jev_Classifier, so it should not need local Ollama or `tev1`. That last point is read from tasks.md only and is **not verified in design.md**.

Why not the others: the Mutation_Risk_Gate (task 13) and Voice_Intent_Resolver (task 19) consume classifier results, which adds the generated-classifier-output rules. The TypeScript and Kotlin Tier 2 components need their mutation runners first (tasks 16.1 and 25.1).

**Prerequisites**
1. tasks.md bootstrap is complete: `src/capme_verification/` built, hooks and `.kiro/settings/mcp.json` written (task 3), self-verification passed (task 4). Today none of this exists.
2. The Phase 3 Power is **not** installed, so the server is registered only once.
3. All eight environment variables are set by name in the shell that starts Kiro, with three different model values (see the bootstrap skill). Do not write values into files.
4. Enough of the earlier waves is done that 12.2 compiles. TODO(verify): whether `conflicts.py` needs the CSP models from task 6.2. The hook only blocks on earlier Tier 2 tasks that are FAILED, ARBITRATING or RERUN, not on tasks that were never run.
5. The `_Stubs:_` line for 12.2 is added to tasks.md by you (not by me) if you want the red-state check.
6. Workflows are enabled (confirmed by you) and the workspace is trusted.

**Steps**
1. Create `exp/workflow` and, for the control, `exp/spec-tasks`, both from the same commit with a clean working tree.
2. On `exp/workflow`, open a fresh session. Ask `validate_workflow` to check the recipe and report every error and warning, without launching.
3. Fix errors in the recipe (a new commit on this branch only).
4. Dry-run the adapter by hand against the real pipeline: `echo '{"cursor":null,"config":{"task_id":"12.2"}}' | python3 .kiro/workflows/scripts/capme_step.py describe`.
5. Launch with `task_id=12.2`, `component=Allen_Verifier`, `language=python`, after approving the plan preview. Watch the `Workflows` panel.
6. Record every row of the table below. Do not run the spec task for 12.2 in the same session.
7. On `exp/spec-tasks`, run tasks 12.1, 12.2 and 12.3 with the hooks, picking the model per task in the picker. Record the same rows.
8. Compare the two branches for the same component. Note the single-component, single-run limit in any claim.

## Comparison table

| Row | Spec tasks plus hooks | Workflow (`exp/workflow`) |
|---|---|---|
| Setup effort | NOT YET MEASURED | NOT YET MEASURED |
| How the model role is chosen | manual model picker per task (design.md, Design Amendment A) | agent `model` field plus `modelId` on each step. NOT YET MEASURED whether the agent model is honoured |
| Blocking behaviour | NOT YET MEASURED | NOT YET MEASURED |
| Parity with the hook criteria | NOT YET MEASURED | mapping above is a paper analysis. NOT YET MEASURED in a run |
| Credits used | NOT YET MEASURED | NOT YET MEASURED |
| Wall-clock time | NOT YET MEASURED | NOT YET MEASURED |
| Failures and surprises | NOT YET MEASURED | NOT YET MEASURED |

The "how the model role is chosen" row states the designed mechanism only. Which model each step actually used is NOT YET MEASURED.
