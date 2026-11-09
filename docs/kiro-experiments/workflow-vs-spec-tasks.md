# Workflow vs spec tasks plus hooks

Status (refreshed 2026-11-09): **recipe written, not run, not validated by Kiro's `validate_workflow`, and stale against the current pipeline.** The section "Required changes before a trial" lists what must change first. Nothing below is a measured result of the workflow.

This is a comparison, not a replacement. The spec's default mechanism stays Kiro spec tasks plus hooks (design.md, Design Amendment A). Req 24.39 allows a Kiro Workflow as an alternative with no requirement change.

Notation: `<HARNESS>` stands for the locked-harness directory, the `properties` directory under `tests/`. The PreToolUse guard matches that path as plain text in any tool input, so this doc does not spell it out (see R3).

## What is true now (repo state on 2026-11-09)

The recipe and adapter were written on 2026-11-08, before the verification pipeline existed. Since then:

- **Bootstrap done.** `src/capme_verification/` exists. Hook files `.kiro/hooks/verification-pretask.json`, `verification-posttask.json` and `verification-pretooluse.json` exist. `.kiro/settings/mcp.json` registers the `capme-verification` server. Tasks 1 (line 15), 2 (line 49), 3.1 (line 100) and 4 (line 107) are checked in `tasks.md`. The parent line for task 3 (line 96) is still unchecked although its only sub-task 3.1 is checked. Task 5, the Wave 0 checkpoint, is checked (line 130).
- **Tasks 5 to 11 were done on the spec-task route with the hooks.** The Tier 2 pairs completed that way, with outcomes from `verification/gate_status.json` and from the user's brief for this refresh:
  - 4.1 / 4.2: both WAIVED by user override (out-of-scope false positives from bookkeeping and log files; 4.2 mutation rate 1.0 on 3 mutants).
  - 6.1 / 6.2: 6.1 PASSED. 6.2 WAIVED by the user for credit cost at mutation kill rate 0.763 against 0.85 (`docs/mutation-testing.md`, section 3).
  - 8.1 / 8.2: both PASSED. The 8.2 mutation run timed out at 1800 s and was not blocking.
  - 10.1 / 10.2: both PASSED (10.4 and 10.5, Tier 1, also PASSED). The optional vanilla task 10.3 is not done (`tasks.md` line 237).
  - 11.1 / 11.2: both PASSED. The vanilla suite (task 11.3) found a deviation from Req 11.2 that the locked harness had missed; it was fixed (commit `cff4d00`).
- **Hooks are live.** The post-hook logs in `verification/runs/*/post_*.log` show gate workers running on 2026-11-09.
- **Environment variables.** In the process environment this session sees, `VERIFICATION_PROJECT_ID`, `VERIFICATION_BUILDER_MODEL`, `VERIFICATION_VERIFIER_MODEL` and `VERIFICATION_ARBITER_MODEL` are set (names checked, values not printed). `LANGFUSE_*` are not set. `mcp.json` references the model variables as `${...}`.
- **Mutation testing is no longer part of the gate** (`docs/decisions/0001-mutation-testing-not-a-gate.md`). PASSED now means: locked harness passed, harness not tampered with, no out-of-scope file touched (`hook.py` module docstring).
- **`hook post` is detached.** It takes the head snapshot, writes a pessimistic FAILED with reason "gate in progress", starts a background `post-worker` and returns (`hook.py`: `run_post_detached`, `_spawn_worker`).
- **Only one branch exists:** `main` (`git branch -a`). The `exp/workflow` and `exp/spec-tasks` branches named in the older plan were never created. The recipe and adapter are committed on `main` (commit `a996a34`).

Doc sources for the Kiro workflow format: https://kiro.dev/docs/workflows and https://kiro.dev/docs/workflows/authoring (read in full on 2026-11-08).

## Files

| Path | Purpose |
|---|---|
| `.kiro/workflows/capme-tier2-feature.workflow.json` | The recipe. Inputs: `task_id` (the (b) task, such as `12.2`), `component` (display name), `language` (`python`, `desktop` or `android`) |
| `.kiro/workflows/scripts/capme_step.py` | Adapter for the workflow `command` watch node (see "Why an adapter") |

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
- Offline tested only for its failure paths (missing bootstrap, bad task id, bad input). Its success paths are still untested. `src/capme_verification/` now exists, but the adapter has not been run against it (`.kiro/workflow-output/` does not exist).

Enforcement label: the adapter's stop-on-failure is **enforced elsewhere** (workflow runtime plus the pipeline's exit codes).

## Mapping of hook criteria (Req 24.11 to 24.29, and 24.40) to workflow steps

"Bundled" means the check runs inside the pipeline's `hook pre` or `hook post` command, as in the hook design, and the workflow step only invokes it. Rows changed on 2026-11-09 are marked **(updated)**.

| Req 24 criterion | What it requires | Workflow step | Status |
|---|---|---|---|
| 11 | PreTaskExec hook file `verification-pretask.json` | no file; replaced by `checks-and-lock`, which runs `hook pre` | mapped (24.39) |
| 12 | Read task tier from the Tier_Registry | `tier-lookup`, and again inside `hook pre` | mapped. **(updated)** `tier-lookup` reads the wrong shape; see R9 |
| 13 | Absent task: treat as Tier 2, warn | `tier-lookup` payload `warning`, passed to the Verifier prompt | mapped. `hook pre` also warns (`hook.py`, `run_pre`) |
| 14 | Missing or unparsable registry or gate file: exit 2 | `tier-lookup` exits 2 for the registry. `hook pre` covers both files | mapped |
| 15 | Block when an earlier Tier 2 task is FAILED, ARBITRATING or RERUN | `checks-and-lock` (inside `hook pre`; exit 2 fails the node and stops the run) | mapped, bundled. **(updated)** `BLOCKING_STATES` is `{FAILED, ARBITRATING, RERUN}` (`gate_status.py` line 16). WAIVED does not block |
| 16 | Run `run_stage0_consistency` | `checks-and-lock` | **(updated)** not implemented. `hook pre` prints "NOT YET RUN: Stage 0 consistency and red-state stub check (task 33.1)". Task 33.1 is unchecked |
| 17 | Contradiction or tool error: exit 2 | `checks-and-lock` | mapped for pre-hook errors. Stage 0 contradictions: not implemented (see 16) |
| 18 | Red-state check on stubs | `checks-and-lock` | **(updated)** not implemented (see 16). `tasks.md` has no `_Stubs:_` lines |
| 19 | Run `lock_harness` after the Verifier step; fail closed | `verifier` runs first, then `checks-and-lock` | **(updated) NOT MAPPED AS WRITTEN.** `hook pre` does not call `lock_harness`. It exits 2 with "no locked harness is recorded for task N" when the harness is not in `verification/harness_hashes.json` (`hook.py`, `run_pre`). The lock happens in `hook post` of the (a) task (`_post_gate`, `locked` branch calls `pipeline.lock_harness(repo, harness_target(task_id))`). The recipe never runs `pre` or `post` for the (a) task. See R2 |
| 20 | Verifier reads only spec and stubs | `verifier` agent (`capme-verifier-compiler`) | mapped, **advisory** (see agents-notes.md) |
| 21 | PostTaskExec hook file; records status, does not block | no file; `gate` runs `hook post` and does not fail on FAILED | mapped (24.39). **(updated)** `hook post` is now detached; see R1 |
| 22 | Run locked harness, then mutation gate, log events, Langfuse traces | `gate` | **(updated) STALE.** The hook no longer runs the mutation gate (decision 0001). Langfuse traces are "NOT YET RUN" (`hook.py`). The hook runs the locked harness and logs `PBT_INVARIANT` events |
| 23 | PASSED only if harness passes, not tampered, kill rate 0.85 or higher | `gate` | **(updated) STALE** for the kill rate. The spec text still says 0.85 (decision 0001, "Consequences"); the implemented gate does not check it |
| 24 | Out-of-scope or `<HARNESS>` change makes the task FAILED | `gate` (diff check in `hook post`) | mapped, bundled. **(updated)** confirmed: `run_pre` takes a new base snapshot on every call, so each attempt is judged on its own diff. Caveat: a second `post` for the same attempt sees the pipeline's own outputs as out of scope (see R7) |
| 25 | Tier 0 checks | none | **NOT MAPPED.** The recipe is Tier 2 only. A Tier 0 task needs another recipe or the hook route |
| 26 | Tier 1 checks | none | **NOT MAPPED.** Same reason |
| 27 | Third consecutive FAILED sets ARBITRATING, then the Arbiter runs | `gate` (hook sets ARBITRATING), loop stops on it, then `arbiter` | mapped, with a weaker guard (see below). **(updated)** confirmed: `ARBITRATION_THRESHOLD = 3`, Tier 2, non-`locked-tests` tasks only (`hook.py`, `_post_finish`) |
| 28 | BOTH: discard Arbiter edits under `<HARNESS>`, regenerate harness with a new Verifier step, lock again | the discard is done by the pipeline. The regeneration needs the recipe to run again | **CANNOT BE MAPPED in one run.** There is no way to loop back to `verifier` after `arbiter`. Relaunch the recipe; status RERUN lets it run |
| 29 | `record_arbiter_resolution` sets RERUN or WAIVED | `arbiter` calls the tool | **(updated) NOT POSSIBLE TODAY.** `server.py` exposes four tools: `lock_harness`, `run_locked_harness`, `run_mutation_gate`, `log_oracle_event`. `record_arbiter_resolution` is task 33.3 (unchecked). Also a WAIVED task skips `vanilla`, which differs from Req 24.37 |
| 40 | Block Builder writes to `<HARNESS>` before they happen; always record FAILED | `capme-builder` has a native `fs_write` deny. FAILED is recorded by `gate` | mapped, **partly**. The deny does not cover shell commands. **(updated)** the PreToolUse guard also blocks the Verifier in a workflow unless `tasks.md` shows exactly one in-progress `locked-tests` task; see R3 |
| 24.37 | Run the whole sequence in order | the recipe order | mapped |
| 24.38 | Vanilla step, then `run_vanilla_baseline`, vanilla mutation gate, `log_oracle_event` | `vanilla`, then `vanilla-run` | **(updated) NOT POSSIBLE TODAY.** `hook backfill` prints "backfill arrives with task 32.2" and exits 2 (`hook.py`, `main`). `run_vanilla_baseline` is task 32.2 (unchecked). The vanilla mutation gate part is also stale (decision 0001) |

## Known gaps and deviations

1. **No conditional node.** The documented node types are `step`, `sequence`, `repeat`, `parallel` and `watch`. To skip the Arbiter or the Vanilla step, I put a "GUARD FIRST" instruction at the start of their prompts. An Opus step and a Sonnet step therefore start even when they are not needed, and the guard is **advisory** (prompt text). The credit cost of an unneeded start is NOT YET MEASURED.
2. **Vanilla runs only after PASSED.** Req 24.37 does not say this. After an Arbiter resolution the code is not final, so the recipe skips vanilla and the adapter skips `vanilla-run`. WAIVED tasks therefore get no vanilla comparison.
3. **Tier 0 and Tier 1** are not covered (criteria 25 and 26).
4. **Single-run limit.** There is no loop back after the Arbiter. A second launch is required for RERUN.
5. **Pipeline CLI.** `hook pre|post|backfill`, the payload fields `task_id` and `tasks_file`, and the layouts of the registry and gate files now exist and were read on 2026-11-09 (`hook.py`, `hook_payload.py`, `gate_status.json`, `tier_registry.json`). One layout assumption is wrong; see R9.
6. **`hook pre` runs once per attempt.** Stage 0 and the red-state check are not implemented, so re-running them is moot today. `run_pre` takes a new base snapshot on each call, which is what lets each attempt be judged on its own diff.
7. **Failure status after a failed node.** The docs do not say what the run-level status is after a `command` watch fails (exit 2). TODO(verify) on the first run.
8. **Workflow agents.** The docs require a workflow step agent to be a bundled `wf-*` agent or one in `.kiro/agents/`. Whether Markdown agents with `permissions` and `includeMcpJson` load inside a workflow is TODO(verify).
9. **Workspace trust.** Workspace recipes load only when the workspace is trusted.
10. **Not validated by Kiro.** I could not call `validate_workflow` from here. I checked unique IDs, step count, nesting depth, required fields, template references, `stopCondition` path rules, model IDs and agent names with a local script only.
11. **Mutation sequencing.** Superseded: mutation testing is not in the gate. The sequence within one task is still strictly linear (design V-2).

## Prerequisites, re-checked 2026-11-09

The original list had six items. Status of each, with evidence:

| # | Prerequisite | Status | Evidence |
|---|---|---|---|
| 1 | Bootstrap complete: `src/capme_verification/`, hooks, `mcp.json`, self-verification passed | **Satisfied**, with a caveat | The package, three hook files and `mcp.json` exist. Tasks 3.1 and 4.x are checked. Caveat: 4.1 and 4.2 are WAIVED by user override, not clean passes (`gate_status.json`) |
| 2 | Phase 3 Power not installed, so the server is registered once | **Still unverified** | `mcp.json` registers `capme-verification`. `powers/capme-verification/` is in the repo. Whether the Power is installed in Kiro is a per-user setting I cannot read |
| 3 | Environment variables set in the shell that starts Kiro, with three different model values | **Partly satisfied** | The hooks ran with settings loaded (post logs on 2026-11-09). In this session's environment 4 of the `VERIFICATION_*` names are set; `LANGFUSE_*` are not set (optional, unused by the hook). That the three model values differ was not checked (values not printed). The original text says "eight"; the count in this shell is 4 plus the optional Langfuse ones |
| 4 | Earlier waves done enough that 12.2 compiles; TODO whether `conflicts.py` needs CSP models from task 6.2 | **Satisfied**; TODO resolved | `src/capme/csp/models.py` defines `ProvenanceSpan` (line 142, with `valid_from` at line 151) and `has_unresolved_conflict` (line 128). L4 tables `provenance_spans` and `open_conflicts` are named in `src/capme/memory/tiers.py` lines 52 to 53. No task is FAILED, ARBITRATING or RERUN in `gate_status.json`, so `hook pre` will not block |
| 5 | A `_Stubs:_` line for 12.2 if the red-state check is wanted | **Not satisfied, and moot** | No `_Stubs:_` line exists in `tasks.md`. The red-state check is not implemented (task 33.1 unchecked). New related point: the Verifier needs zero-logic stubs for `allen.py` and `conflicts.py`; neither file exists in `src/capme/epistemic/` (it holds `belnap.py`, `derivation.py`, `propositions.py`). How stubs were supplied for tasks 6, 8, 10 and 11 is NOT YET VERIFIED from the repo |
| 6 | Workflows enabled and workspace trusted | **Still unverified** | The user confirmed it on 2026-11-08. I cannot read this setting from here |

## Required changes before a trial

These are **not applied**. The files are under `.kiro/workflows/`, which this documentation task may not edit. Each change needs your explicit go-ahead. Line numbers are for the files as read on 2026-11-09.

### R1 (critical): the post hook is detached, so the adapter reads a pessimistic FAILED

- **Problem.** `hook post` now calls `run_post_detached` (`hook.py`). It writes FAILED with reason "gate in progress (running in the background, log ...)", spawns a `post-worker`, and returns 0. The adapter's `post` mode (`capme_step.py` lines 129 to 139) calls `run_hook("post")` and then immediately reads `verification/gate_status.json`. It therefore records `status = "FAILED"`, `stop = false` in `gate.json`. The recipe's `repeat` then starts attempt 2 (and 3) while the worker is still running, or after it has already written PASSED. The loop would burn Builder attempts. A later attempt's `hook post` also finds the earlier worker still alive and leaves the status as is (`_post_begin`), and the worker's final write can race the adapter's reads.
- **Change.** In `run_hook` (lines 80 to 95), pass `env={**os.environ, "CAPME_POST_SYNC": "1"}` to `subprocess.run` when `mode == "post"`. `hook.py` `main` runs the gate in-process when `environment.get("CAPME_POST_SYNC") == "1"` (constant `SYNC_ENV`), so the gate has finished and the final status is on disk when the hook returns. Add a safety check after line 131: if the status reason starts with `gate in progress`, raise `Fail(...)` (exit 2) instead of writing `gate.json`. The alternative, waiting for the worker (poll until `verification/task_state/<id>.worker.json` is gone or its pid is dead, and the reason no longer starts with `gate in progress`), is more code and has more failure cases.
- **Why synchronous is acceptable.** The roughly 60 s limit was Kiro's limit on command hooks (`hook.py` docstring). A workflow `command` watch has its own limits: `TIMEOUTS["post"]` is 1800 s and the recipe's `commandTimeoutSec` is 1900 s. Gate durations from the worker logs after mutation testing was removed, measured from "gate worker start" to "gate worker end" in `verification/runs/<id>/post_<n>.log`: task 10.2 attempt 2 about 2 s; task 11.2 attempts 2, 4 (both workers) and 5 about 5 s each. Tier 1 gates run unit tests and took 30 to 85 s (7.1, 7.2, 9.1 to 9.3, 10.4, 10.5). A Tier 2 gate on another task may take longer; not measured.

### R2 (critical): `checks-and-lock` cannot succeed, because nothing locks the harness

- **Problem.** For a Tier 2 (b) task, `run_pre` requires the task id to be in `verification/harness_hashes.json` and otherwise exits 2 ("no locked harness is recorded for task N"). The hashes are written by `hook post` of the (a) task, which runs `pipeline.lock_harness(repo, harness_target(task_id))` after the scope check. `_post_gate` also returns FAILED "no pre-task snapshot (base)" if `hook pre` was not run for the (a) task first. The recipe runs `verifier` and then `hook pre` for the (b) task only. The first loop iteration would fail the node with exit 2.
- **Change.** Add adapter modes (for example `pre-a` and `post-a`) that run `hook pre` for the (a) task id before the `verifier` step and `hook post` (with `CAPME_POST_SYNC=1`) after it. The (a) id is the (b) id with its last component reduced by one (12.2 gives 12.1), the inverse of `harness_target`. Add two `watch` nodes in the recipe around `verifier`. A third option, calling the MCP `lock_harness` tool from the Verifier prompt, skips the scope check and the snapshot, so it is a weaker substitute.

### R3 (critical): the PreToolUse guard and the Verifier

- **Problem.** `verification/pretooluse_guard.py` (`_active_tags`, `main`) allows a write under `<HARNESS>` only if `tasks.md` shows exactly one in-progress line (`- [-]`) and that task has the `locked-tests` tag. Otherwise it denies with exit 2. A workflow run does not set a `tasks.md` task to in progress. If the PreToolUse hook also fires for workflow agent steps (unverified), the Verifier's writes would be denied. If it does not fire, requirement 24.40's pre-write block does not apply, and only the post-hook scope check detects a violation afterwards. Both outcomes need a decision.
- **Observed while writing this doc.** The guard denies any tool call whose input contains the protected path as text, including a read-only shell command (it contained `2>&1`, which matches the guard's write pattern) and a file write whose content only mentions the path. That is why this doc uses `<HARNESS>`. Adapter and agent commands in a workflow should avoid naming that path together with `>`, `|` or other characters in the guard's write pattern.
- **Change.** Either (a) you set `12.1` to in progress in `tasks.md` before launching (a spec-file edit, which the rules reserve to you or Kiro), or (b) accept that the Verifier step is blocked and abandon the trial at that point, or (c) change the guard in a `verification-layer` task. Which is acceptable is your call; option (c) changes the barrier.

### R4: `vanilla-run` will fail after PASSED

- `hook backfill` exits 2 with "backfill arrives with task 32.2" (`hook.py`, `main`). The adapter treats any non-zero exit as `Fail` (`capme_step.py` lines 93 to 94), so the `vanilla-run` node would fail the run after the task has PASSED. Remove the `vanilla-run` node (recipe lines 91 to 102) and the `vanilla` mode, or have the mode emit `skipped` without calling the hook. The vanilla suite then runs by hand, as it did for 4.2, 6.2, 8.2 and 11.2 (`verification/vanilla/<id>/tests`). Update the comment at `capme_step.py` lines 146 to 148, which still names "the vanilla run_mutation_gate" (wrong after decision 0001) and expects `backfill` to run `run_vanilla_baseline` (not implemented).

### R5: the Arbiter cannot finish its job

- The Arbiter prompt (recipe line 81) ends by calling `record_arbiter_resolution`. The server does not expose it (`server.py`; task 33.3 unchecked). For a one-off trial, treat reaching ARBITRATING as the end of the trial and do not rely on the Arbiter step.

### R6: mutation-testing and bootstrap statements that are out of date

- `capme_step.py` lines 146 to 148: "run_mutation_gate" in the TODO comment (see R4).
- `capme_step.py` lines 25 to 26: "src/capme_verification/ ... does not exist yet" is no longer true.
- This doc's mapping rows 22, 23 and 24.38 (fixed above) and the old candidate-component text (replaced below).
- The recipe JSON has no mutation statement. Its `description` (line 3) says "branch exp/workflow", which does not exist, and "Not yet run".
- `tasks.md` line 862 (Notes) still says a Tier 2 gate with no mutation tool records FAILED. That note is stale, but `tasks.md` is a spec file.

### R7: a second `post` for the same attempt turns PASSED into FAILED

- `verification/runs/11.2/post_4.log` shows two workers for attempt 4. The first ended `task 11.2: PASSED` at 10:36:30 UTC. The second started at 10:38:16 and ended `FAILED (out_of_scope: verification/gate_status.json, verification/log/verification_log.jsonl, ..., verification/runs/11.2/4/junit-python.xml, ..., post_4.log)`. This is consistent with the second run seeing the first run's own outputs inside `base..head`. If the workflow runtime re-runs the `gate` command (for example after a poll timeout), the same can happen. Confirm that the runtime runs the command once per attempt, and do not re-launch `post` for an attempt that already completed.

### R8: `hook pre` fails closed on missing variables

- `run_pre` calls `load_settings(env)` first and exits 2 on `SettingsError`. The adapter subprocess (`capme_step.py` line 86) inherits the environment of the Kiro process. Whether the workflow runtime passes the shell's variables to a `command` watch is NOT YET MEASURED. The `VERIFICATION_*` variables must be set in the shell that launched Kiro.

### R9: `describe` reads the registry in the wrong shape

- `lookup()` (`capme_step.py` lines 70 to 77) expects `doc[task_id]` or `doc["tasks"][task_id]`. `verification/tier_registry.json` has `"tasks"` as a **list** of entries with a `task_id` field, so `describe` always returns `in_registry: false` plus the "treated as Tier 2" warning. The result goes into the Verifier prompt as `{{tier-lookup.output}}`. For task 12 this is harmless (12.x are Tier 2), but it would be wrong for any other tier. The gate file is keyed by task id, so `post` reads it correctly.

### R10: items that can stay as they are

- Watch timeouts (`idleTimeoutSec` 1200 and 2000, `commandTimeoutSec` 1000 and 1900; recipe lines 46 to 50, 66 to 70, 95 to 99) and `TIMEOUTS` (line 44) are far above the observed gate times (seconds to 85 s). They are harmless. If they are lowered, keep margin for a slow machine.
- The "GUARD FIRST" prompts for the Arbiter and the Vanilla steps (recipe lines 81 and 89) still start an Opus step and a Sonnet step even when they are not needed. Cost: NOT YET MEASURED. With R4 and R5, both steps are moot for the trial and can be removed.

### Checklist (none applied)

- [ ] R1: run the post hook with `CAPME_POST_SYNC=1` and fail if the reason still starts with "gate in progress".
- [ ] R2: add `pre` and `post` runs for the (a) task around the `verifier` step.
- [ ] R3: decide how the Verifier gets write access to the locked-harness directory (set 12.1 in progress yourself, or accept a block).
- [ ] R4: drop `vanilla-run` and the `vanilla` mode (or make it a no-op); fix the comment at lines 146 to 148.
- [ ] R5: do not depend on the Arbiter; remove or ignore that node for the trial.
- [ ] R6: refresh the stale mutation and bootstrap wording in the adapter docstring and the recipe description.
- [ ] R7: confirm the runtime runs the `gate` command once per attempt.
- [ ] R8: confirm the variables reach the adapter (`hook pre` exits 2 otherwise).
- [ ] R9: fix `lookup()` for the list layout of the registry.

## The most important design risk: a defective locked harness

In this project the locked harness has been wrong more often than the implementation, on the user's count. What the repo shows and what it does not:

**Verifiable from the repo.** Each `hook pre` run records an attempt and a base snapshot. Each completed `hook post` records a head snapshot (`refs/capme/snap/<id>/<n>/base|head`, `verification/task_state/<id>.json`). For the locked-tests (a) tasks:

| (a) task | `hook pre` runs (attempt counter) | Completed `hook post` runs (head snapshots) |
|---|---|---|
| 4.1 | 1 | 1 |
| 6.1 | 3 | 3 |
| 8.1 | 1 | 1 |
| 10.1 | 2 | 2 |
| 11.1 | 3 | 3 |

**Reported by the user for this refresh, not verifiable from git.** Harness defects found: 4.1 one (a `tmp_path` health-check problem); 6.1 two; 8.1 none; 10.1 three; 11.1 five, plus one wrong reading of Req 11.2. Git cannot confirm these. Each harness has exactly one commit (`git log -- <HARNESS>/python/<id>` shows 1 commit for 4.2, 6.2, 8.2, 10.2 and 11.2), and the repo has one commit per wave. The round counts above are consistent with the reported defects for 6.1 (3 rounds, 2 defects) and 11.1 (3 rounds). A round is a `hook pre` and `hook post` pair, not necessarily one agent step. For 4.1, the single round does not show how its defect was fixed. On the user's count, four of the five (a) tasks (4, 6, 10, 11) had at least one harness defect; the one with none is 8.1. The "4 of 6 Verifier runs" in the brief does not match the five (a) tasks in the repo; I report the five.

**Why the workflow handles this badly.**
- The `repeat` loop (recipe lines 30 to 74) runs only Builder attempts, three at most. The Builder prompt (recipe line 60) lets it read and run the locked harness but not change it.
- A defective harness fails the same way on every attempt. The loop spends three Builder attempts (Sonnet), reaches ARBITRATING, and then starts the Arbiter (Opus), which per R5 cannot record its resolution. Criterion 28 (BOTH) also needs a new Verifier step, which a single run cannot do (mapping row 28).
- On the spec-task route, the same defect was fixed by running the Verifier (a) task again: one extra round, as in 6.1, 10.1 and 11.1, with no Builder involved.
- **Does the recipe handle it? No.** I checked the recipe. It has no step that returns to `verifier`, no exit condition for "the harness is suspected wrong", and no message path from the Builder to the Verifier. The Builder's only recourse is to say so in its final message (`.kiro/agents/capme-builder.md` line 59); the loop does not read that message.

Consequence: a single trial run is likely to end either in a clean PASS or in a wasted Builder-and-Arbiter sequence. The cost-control plan below abandons the run after attempt 1 if the failure looks like a harness defect.

## Choosing the earliest suitable task

### Selection criteria

1. **A Tier 2 locked-tests pair** ((a) and (b) tasks), because the recipe is Tier 2 only (mapping rows 25 and 26).
2. **Python only.** The harness runner has vitest and Kotest paths (`harness/runner.py`, around lines 145 to 152), and `src/desktop` has `node_modules`, but no real Tier 2 task has used them, and `tests/unit/desktop` and `tests/unit/android` are empty. Whether they work through the gate is NOT YET MEASURED. Mutation runners are no longer a prerequisite (decision 0001), so that reason for excluding TypeScript and Kotlin is gone. The missing exercise of their runners remains.
3. **Pure or near-pure logic**, so the harness has clear properties and few defects.
4. **No real Ollama dependency** (no `tev1` calls in the properties).
5. **Small enough** that a failed run is cheap.
6. **Next in dependency order**, so the trial creates no extra work. The wave list (`tasks.md`, "Task Dependency Graph") has 12.1 as wave 35 and 12.2 as wave 36.

### Remaining Tier 2 locked-tests tasks

Source: `verification/tier_registry.json` and `tasks.md`. All are unchecked.

| Task | Component and properties | Language and dependencies | Suitability for a first trial |
|---|---|---|---|
| **12.1** (12.2) | Allen_Verifier and bi-temporal conflicts; Properties 15, 16, 17 | Python. Interval logic plus conflict classification. No Jev call (checked below) | **Best.** Next in order |
| 13.1 (13.2) | Mutation_Risk_Gate; Properties 23, 24, 25, 27 | Python. `classify_risk` takes `JevAnswers or None`, so the harness must inject classifier results (Req 24.43). Design D-7: pure function | Second choice |
| 14.1 (14.2) | Continuity_Ledger; Properties 28, 29, 30 | Python plus desktop hydration on connect; built on L3 (SQLite) | Worse: SQLite state and a desktop part |
| 16.3 (16.4) | TypeScript Graph_Pruner, Viewport_Verifier, earcon dedupe; Properties 18 to 21, 50 | TypeScript; tags `locked-tests`, `ui-layout` | Worse: TypeScript runner not exercised; UI layout |
| 19.1 (19.2) | Voice_Intent_Resolver dispatch; Properties 31 (injected classifier), 32 (real `tev1`) | Python. Property 32 needs real `tev1` through Ollama | Worse: Ollama dependency |
| 20.1 (20.2) | Double_Confirmation_Dialogue; Property 26 | Python. State machine in `hitl/dialogue.py`; sits after task 13 | Plausible later; follows 13 |
| 24.3 (24.4) | Affect combination and privacy perimeter; Properties 33 (Kotlin), 34 (Python) | Python and Kotlin; `combine.py` makes a batched text-affect Jev call | Worse: Kotlin and a Jev call |
| 25.3 (25.4) | Kotlin compiler, Graph_Pruner, Viewport_Verifier, earcon dedupe; Properties 18 to 22 | Kotlin; `ui-layout`; Android build needs environment variables (Notes, line 862) | Worst: Android toolchain |
| 27.1 (27.2) | Epistemic firewall and L5 label filter; Properties 13, 35, 36, 38 | Python. Cross-cutting (feedback router, import scans, calibration) | Worse: wide surface |
| 28.1 (28.2) | Self-evolution bounds (bandit, forgetting curve, versions, questions); Properties 37, 39 to 41 | Python. Several modules, statistical behaviour | Worse: larger, stochastic |
| 32.1 (32.2) | Vanilla independence and shadow truth table; Properties 48, 49 | Python. The (b) task has tag `verification-layer`: it changes the pipeline itself | Not suitable: modifies the tool the trial depends on |
| 34.1 (34.2) | Showcase_Report generator; Property 47 | Python. The (b) task has tag `verification-layer` | Not suitable: same reason |

### Conclusion

**Task 12 (12.1, 12.2, 12.3) is the earliest suitable task.** It is the next unstarted Tier 2 task in order, Python only, and pure logic.

Checked for Jev use:
- Req 12 (`requirements.md`, "Requirement 12: Bi-Temporal Conflict Detection", criteria 12.1 to 12.10) contains no Jev or classifier reference. Criterion 12.8 is a timing budget (p99 under 1 ms per pair). Criteria 12.4 to 12.7 are deterministic classification.
- design.md "11. Allen_Verifier" describes `relation`, `COMP`, `compose` and `classify_pair` as arithmetic and string comparison. The Jev_Core step that uses Allen results belongs to claim derivation, task 11, which is done (design.md line 507: "Claim derivations through Jev_Core with Allen precedence").
- Conclusion: 12.x does not call the Jev classifier, so no Ollama is needed. I read this from requirements.md and design.md only; no implementation exists to read.

What makes 12.2 less trivial than interval arithmetic:
- Req 12.10 and design "Cross-CSP reclassification" use the L4 tables `provenance_spans` and `open_conflicts`, which exist in `src/capme/memory/` (task 7). That part of 12.2 involves async SQLite.
- Req 12.8 is a timing property (p99 under 1 ms). Such a test can be flaky on a loaded machine; not measured.
- Req 12.3 and 12.9 name the CSP_Pipeline (task 15, not done). What 12.2 must implement for them is NOT YET VERIFIED.
- The Verifier needs zero-logic stubs for `allen.py` and `conflicts.py`, which do not exist (prerequisite 5).

**Second choice: task 13 (Mutation_Risk_Gate).** The pure function is small, but `classify_risk` consumes `JevAnswers or None` from the `mutation_risk` call site. The harness must therefore generate classifier results through the `JevClient` interface (Req 24.43), which adds a place for harness defects. The closest comparable case, task 10 (also built on injected classifier results), needed 2 harness rounds, with three defects on the user's count.

## Cost control

The user is credit-sensitive. Plan:

1. **Run the workflow once, on task 12.** Do **not** re-run task 12 on the spec-task route as a control: that would double the credits for one component.
2. **Compare against the recorded manual-route history** of tasks 6, 8, 10 and 11 instead. Verifiable from the repo, per pair: `hook pre` runs and completed `hook post` runs (comparison table below). Credits stay NOT YET MEASURED either way.
3. **Limits of this comparison.** Different components, a single run, no control. The manual-route components differ in size and difficulty (8.x took one round; 11.x took eight `hook pre` runs across the pair). No claim about which route is cheaper or better can be drawn from one run. Credits, wall-clock time and number of agent steps for the workflow run are NOT YET MEASURED until the run happens, and for the manual route credits are NOT YET MEASURED too.
4. **Abandon after attempt 1 if the harness looks defective.** If attempt 1 fails with a test that contradicts the requirement text, stop the run and record "harness defect" instead of letting attempts 2 and 3 and the Arbiter run. Count that as a finding about the recipe (see the harness-defect section), not as a failure of task 12.
5. **Skip the Arbiter and vanilla guard steps** per R4 and R5, if those changes are approved, to avoid starting an Opus step and a Sonnet step needlessly.

## Comparison table

For the manual route, the numbers are from the repo (`task_state`, snapshot refs, `gate_status.json`, post logs). A "round" is one `hook pre` run; completed posts are head snapshots. Credits are NOT YET MEASURED for both routes. The workflow column is NOT YET MEASURED wherever it says so, because the workflow has not run.

| Row | Spec tasks plus hooks | Workflow (task 12, one run) |
|---|---|---|
| Setup effort | NOT YET MEASURED | NOT YET MEASURED. Nine changes (R1 to R9) are listed above before any run |
| How the model role is chosen | manual model picker per task (design.md, Design Amendment A) | agent `model` field plus `modelId` on each step. NOT YET MEASURED whether the agent model is honoured |
| Blocking behaviour | `hook pre` exits 2 on a blocking earlier task or missing settings. The PreToolUse guard denies writes to the locked-harness directory outside a `locked-tests` task (seen in this session). Post never blocks | Adapter exits 2 and fails the node. PreToolUse behaviour inside a workflow: NOT YET MEASURED |
| Parity with the hook criteria | the reference | paper analysis only; rows 19, 22, 23, 29 and 24.38 do not map today (table above). NOT YET MEASURED in a run |
| Handling of a defective locked harness | Verifier (a) task is run again. Rounds: 4.1 = 1, 6.1 = 3, 8.1 = 1, 10.1 = 2, 11.1 = 3 (defects per the user's count: 1, 2, 0, 3, 5 plus one wrong reading) | No path back to the Verifier. Up to 3 Builder attempts, then the Arbiter, which cannot record its result today. Not handled |
| Rounds for the implementation (b) tasks | `hook pre` runs: 4.2 = 1, 6.2 = 3, 8.2 = 1, 10.2 = 2, 11.2 = 5. Completed posts: 4.2 = 1, 6.2 = 1, 8.2 = 1, 10.2 = 1, 11.2 = 3 (attempt 4 has two worker runs in its log) | up to 3 attempts by design; NOT YET MEASURED |
| Final outcome of the (b) tasks | 4.2 WAIVED, 6.2 WAIVED (0.763), 8.2 PASSED, 10.2 PASSED, 11.2 PASSED (`gate_status.json`) | NOT YET MEASURED |
| Wall-clock for the gate (post hook now detached) | The hook returns before the gate runs. Worker durations after mutation was removed: 10.2 about 2 s, 11.2 about 5 s per run; Tier 1 gates 30 to 85 s. Before the change, the 8.2 worker ran 1814 s (06:02:06 to 06:32:20 UTC) and ended in a mutation timeout | With R1, the adapter waits for the gate: NOT YET MEASURED. Without R1, the adapter reads FAILED at once |
| Orphaned processes and cleanup | A cancelled mutation run left orphaned mutmut processes and two stray worktrees (`docs/mutation-testing.md`, section 3); the report command now kills process groups. A killed detached `post-worker` leaves the pessimistic FAILED; `run_pre` then says "no gate worker is running" (`_blocker_message`) | With R1 there is no detached worker, so none from the gate. A cancelled workflow run could still leave a `post` subprocess: NOT YET MEASURED |
| Credits used | NOT YET MEASURED | NOT YET MEASURED |
| Wall-clock time (whole task) | NOT YET MEASURED | NOT YET MEASURED |
| Failures and surprises | Listed in `docs/kiro-usage-log.md` (2026-11-09 entries) and `docs/mutation-testing.md` | NOT YET MEASURED |

The "how the model role is chosen" row states the designed mechanism only. Which model each step actually used is NOT YET MEASURED.

## Recommended sequence

1. **Approve the adapter and recipe changes** R1 to R9 (checklist above). They live under `.kiro/workflows/` and need your explicit go-ahead. Nothing was changed in this task.
2. **Create a branch** from the current commit (for example `exp/workflow`; it does not exist yet), from a clean working tree, so a failed trial is discardable.
3. **Ask `validate_workflow`** to check the changed recipe and report every error and warning, without launching.
4. **Dry-run the adapter by hand** against the real pipeline: `echo '{"cursor":null,"config":{"task_id":"12.2"}}' | python3 .kiro/workflows/scripts/capme_step.py describe` (it will show the R9 problem until fixed). Do not run `pre` or `post` by hand for task 12 until the stubs exist and you intend to start, because each `pre` run increments the attempt counter.
5. **Provide the stubs** for `allen.py` and `conflicts.py` and decide R3. Then **run once on task 12** (`task_id=12.2`, `component=Allen_Verifier`, `language=python`). Abandon after attempt 1 if the harness looks defective.
6. **Record the comparison table** above. Mark every unmeasured row NOT YET MEASURED.

## Not verified in this refresh

- That the workflow runtime passes the shell's environment variables to the `command` watch (R8).
- Whether PreToolUse hooks fire inside workflow agent steps (R3).
- Whether Markdown agents load in a workflow (known gap 8), and whether `validate_workflow` accepts the recipe.
- The per-defect harness history for tasks 4.1, 6.1, 10.1 and 11.1 (counts come from the user's brief; git has one commit per harness).
- How zero-logic stubs were supplied for earlier tasks.
- Any credit figure or wall-clock figure for either route.
