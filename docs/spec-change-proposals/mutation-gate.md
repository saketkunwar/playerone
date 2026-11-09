# Proposed spec changes: mutation testing is an on-demand report, not a gate

Status: PROPOSAL ONLY. Nothing in this file has been applied. `requirements.md`, `design.md`, `tasks.md`, the steering files and the Power files are unchanged. Written 2026-11-09.

Why: on 2026-11-09 the user decided that mutation testing no longer decides PASSED or FAILED and that the post gate does not run it. The code and `verification/pipeline.toml` already behave that way, so the spec text now disagrees with the implementation. Background and numbers: `docs/mutation-testing.md`. Decision record: `docs/decisions/0001-mutation-testing-not-a-gate.md`.

How to read this file: each item gives the file and line number, the old text copied from that line by script, and the proposed new text. Line numbers are as of 2026-11-09 and shift once any item is applied. Old text was extracted from the files, not retyped.

What stays the same in the proposals: the `run_mutation_gate` MCP tool (it still exists in `src/capme_verification/server.py`), the 0.85 threshold as a reference value for reports, the normaliser (V-4), the temporary worktree (V-3), and the vanilla-versus-hardened kill-rate comparison as a deliverable, now produced by on-demand runs.

---

## A. requirements.md

### A1. Glossary: Mutation_Gate

File: `.kiro/specs/capme-engine/requirements.md`, line 108.

Old:

````text
- **Mutation_Gate**: Diff-scoped AST mutation testing. Tier 2 requires the locked harness to kill at least 85% of the mutants of changed lines.
````

New:

````text
- **Mutation_Gate**: Diff-scoped AST mutation testing, run on demand to report how many of the mutants of changed lines a test suite kills. It does not decide a task's Gate_Status_File status. The kill rate is (killed mutants + timed-out mutants) / all mutants of changed lines. Mutants not tested before a time budget ends count against the rate, and the result is marked partial.
````

Optional: rename the term to Mutation_Report. The tool name `run_mutation_gate` and the event type `MUTATION_GATE` would stay as they are, because the log schema and the MCP tool already use them.

### A2. Req 24.5: keep the tool, say it is on demand

File: `.kiro/specs/capme-engine/requirements.md`, line 596.

Old:

````text
5. THE Verification_MCP SHALL expose the MCP_Tool `run_mutation_gate` taking `task_id`, the diff base and head commits, and the test suite to use (hardened or vanilla), and returning `mutation_kill_rate`, `surviving_mutants`, and `passed` (boolean).
````

New:

````text
5. THE Verification_MCP SHALL expose the MCP_Tool `run_mutation_gate` taking `task_id`, the diff base and head commits, and the test suite to use (hardened or vanilla), and returning `mutation_kill_rate`, `surviving_mutants`, and `passed` (boolean). THE Verification_MCP SHALL run it only on request and the PostTaskExec_Hook SHALL NOT call it. The command `python -m capme_verification.mutation_report <task_id>` SHALL produce the same measurement in parallel shards under a wall-clock budget per shard, and SHALL mark a result partial when some mutants were not tested.
````

### A3. Req 24.22: remove run_mutation_gate from the mandatory sequence

File: `.kiro/specs/capme-engine/requirements.md`, line 613.

Old:

````text
22. WHEN a Tier 2 Builder Agent_Step finishes, THE PostTaskExec_Hook SHALL run `run_locked_harness` and `run_mutation_gate` with the hardened suite in that order, running each call regardless of the result of the earlier call, call `log_oracle_event` once per oracle result, and call `submit_langfuse_trace` once per Agent_Step and once per deterministic stage, with token and cost fields null when Kiro does not expose them.
````

New:

````text
22. WHEN a Tier 2 Builder Agent_Step finishes, THE PostTaskExec_Hook SHALL run `run_locked_harness`, call `log_oracle_event` once per oracle result, and call `submit_langfuse_trace` once per Agent_Step and once per deterministic stage, with token and cost fields null when Kiro does not expose them. THE PostTaskExec_Hook SHALL NOT run `run_mutation_gate`.
````

### A4. Req 24.23: remove the kill-rate and zero-mutant conditions from PASSED

File: `.kiro/specs/capme-engine/requirements.md`, line 614.

Old:

````text
23. WHEN a Tier 2 task finishes, THE PostTaskExec_Hook SHALL write PASSED to the Gate_Status_File only if the locked harness passes, `harness_tampered` is false, and the hardened Mutation_Gate kill rate is 0.85 or higher, and write FAILED otherwise, including when `run_locked_harness` or `run_mutation_gate` returns an error or when `run_mutation_gate` generates zero mutants.
````

New:

````text
23. WHEN a Tier 2 task finishes, THE PostTaskExec_Hook SHALL write PASSED to the Gate_Status_File only if the locked harness passes, `harness_tampered` is false, and no changed file is out of scope under criterion 24, and write FAILED otherwise, including when `run_locked_harness` returns an error. THE Gate_Status_File status SHALL NOT depend on any Mutation_Gate result.
````

This matches the module docstring of `src/capme_verification/hook.py`. Criterion 24 is the out-of-scope rule (it makes a task FAILED when the Builder changes a file outside `src/` and `tests/unit/`, or any file under the locked harness directory).

### A5. Req 24.38: vanilla step no longer runs the mutation gate

File: `.kiro/specs/capme-engine/requirements.md`, line 629.

Old:

````text
38. WHEN the Vanilla_Baseline_Agent Agent_Step for a Tier 2 task finishes, THE CAPME SHALL run `run_vanilla_baseline`, then `run_mutation_gate` with the vanilla suite on the same diff, and call `log_oracle_event` for the VANILLA_BASELINE summary event.
````

New:

````text
38. WHEN the Vanilla_Baseline_Agent Agent_Step for a Tier 2 task finishes, THE CAPME SHALL run `run_vanilla_baseline`, and call `log_oracle_event` for the VANILLA_BASELINE summary event. The vanilla mutation kill rate is produced on demand under Requirement 26 criterion 9.
````

Not on the user's list, but it repeats the vanilla `run_mutation_gate` step and would otherwise contradict A6.

### A6. Req 26.9: the vanilla/hardened comparison comes from the on-demand report

File: `.kiro/specs/capme-engine/requirements.md`, line 669.

Old:

````text
9. THE Verification_MCP SHALL run the Mutation_Gate with the vanilla test suite on the same diff as the hardened Mutation_Gate run and record `vanilla_mutation_kill_rate` alongside the hardened kill rate.
````

New:

````text
9. THE Verification_MCP SHALL make the Mutation_Gate available on demand for the vanilla test suite on the same diff as a hardened Mutation_Gate run. WHEN both runs exist, THE Verification_MCP SHALL record `vanilla_mutation_kill_rate` alongside the hardened kill rate in the Verification_Log. WHERE either run does not exist, the Showcase_Report SHALL show `n/a` for that cell.
````

Requirement 26 criterion 10 lists `vanilla_mutation_kill_rate` and `hardened_mutation_kill_rate` as comparison fields. They are nullable in the design (`float | None`), so no schema change is needed.

### A7. Req 26.16: Showcase_Report Limitations text

File: `.kiro/specs/capme-engine/requirements.md`, line 676.

Old:

````text
16. THE Showcase_Report SHALL contain a Limitations section stating the number of tasks compared, the declared model of each Model_Role, that the hardened arm combines a separate Verifier model with the Builder model while the vanilla arm uses the Builder model only, so that the measured difference reflects both the method and model diversity, that token budgets were not enforced to be equal, and that the results come from one project.
````

New:

````text
16. THE Showcase_Report SHALL contain a Limitations section stating the number of tasks compared, the declared model of each Model_Role, that the hardened arm combines a separate Verifier model with the Builder model while the vanilla arm uses the Builder model only, so that the measured difference reflects both the method and model diversity, that token budgets were not enforced to be equal, that the results come from one project, and that mutation kill rates come from on-demand runs and not from the gate, naming the tasks that have a hardened run, the tasks that have a vanilla run, the shard count and time budget used, and whether each result is partial.
````


---

## B. design.md

### B1. V-3

File: `.kiro/specs/capme-engine/design.md`, lines 1933-1934.

Old:

````text
| V-3 | Mutation runs always happen in a temporary git worktree of `head`, never in the user's working tree | mutmut, Stryker, and PIT modify or rebuild sources; a crash must not leave a mutant in `src/`. | Req 24.5, 26.9 |
| V-4 | Tool-reported mutants are post-filtered to changed lines of `base..head` in one normaliser, whatever range filter the tool itself supports | Gives the same diff scope in all three languages and both arms. | Req 24.5, 24.23, 26.9 |
````

New:

````text
| V-3 | Mutation runs always happen in a temporary git worktree of `head`, never in the user's working tree. The on-demand report copies that worktree once per shard, because mutmut edits files in place | mutmut, Stryker, and PIT modify or rebuild sources; a crash must not leave a mutant in `src/`. | Req 24.5, 26.9 |
| V-4 | Tool-reported mutants are post-filtered to changed lines of `base..head` in one normaliser, whatever range filter the tool itself supports. The on-demand report assigns whole lines to shards, so a line is never split | Gives the same diff scope in all three languages and both arms. | Req 24.5, 26.9 |
````

V-3 and V-4 are lines 1933 and 1934. The Req 24.23 reference is dropped from V-4 because 24.23 no longer mentions the kill rate (A4).

### B2. Stage table row

File: `.kiro/specs/capme-engine/design.md`, line 2208.

Old:

````text
| 4 | Mutation_Gate (hardened) | PostTaskExec |
````

New:

````text
| 4 | Mutation_Gate (hardened), on demand | `mutation_report` command, not a hook |
````

### B3. PostTaskExec flow pseudocode

File: `.kiro/specs/capme-engine/design.md`, lines 2310-2317.

Old:

````text
      h = safe(run_locked_harness, task_id, head)                           # each call runs regardless of earlier results
      m = safe(run_mutation_gate, task_id, st.base, head, "hardened")
      v = safe(run_vanilla_baseline, task_id, prefix_or_none(task_id))
      for o in oracles_of(h): log_oracle_event(event_from(o, stage=3))
      log_oracle_event(event_from(m, stage=4)); log_oracle_event(summary_event(v, h, m, stage=5))   # 25.10
      for call in llm_calls_of(task_id, attempt): submit_langfuse_trace(task_id, call)
      ok = (h is not ToolError and h.passed and not h.harness_tampered
            and m is not ToolError and m.mutants_total > 0 and m.mutation_kill_rate >= threshold)
````

New:

````text
      h = safe(run_locked_harness, task_id, head)                           # each call runs regardless of earlier results
      v = safe(run_vanilla_baseline, task_id, prefix_or_none(task_id))
      for o in oracles_of(h): log_oracle_event(event_from(o, stage=3))
      log_oracle_event(summary_event(v, h, None, stage=5))                   # 25.10; hardened_mutation_kill_rate stays null
      for call in llm_calls_of(task_id, attempt): submit_langfuse_trace(task_id, call)
      ok = (h is not ToolError and h.passed and not h.harness_tampered)
````

The old text is the whole block from `h = safe(...)` to the end of the `ok = (...)` expression.

### B4. Mutation_Gate section heading and lead-in

File: `.kiro/specs/capme-engine/design.md`, line 2377.

Old:

````text
### Mutation_Gate (Req 24.5, 24.23, 26.9)
````

New:

````text
### Mutation_Gate (Req 24.5, 26.9)

`run_mutation_gate` is an on-demand tool. The PostTaskExec flow does not call it and no Gate_Status_File status depends on it. `python -m capme_verification.mutation_report <task_id>` runs the same measurement in parallel shards, each under a wall-clock budget, and reports a partial result when the budget ends first. Killed = KILLED or TIMEOUT. A mutmut `ok_suspicious` result is reported separately and is not counted as killed. Mutants not tested count against the rate.
````

### B5. Mutation_Gate section: remove the FAILED consequences

File: `.kiro/specs/capme-engine/design.md`, line 2402.

Old:

````text
Status mapping: mutmut `killed` → KILLED, `timeout` → TIMEOUT, `survived` and `suspicious` → SURVIVED, `skipped` excluded; Stryker `Killed`/`Timeout`/`Survived`/`NoCoverage` map directly, `CompileError` and `RuntimeError` are excluded (invalid mutants); PIT `KILLED`, `TIMED_OUT` → TIMEOUT, `SURVIVED`, `NO_COVERAGE`, `MEMORY_ERROR` → KILLED, `RUN_ERROR` excluded. Zero counted mutants gives `passed = false`, and the hook writes FAILED (Req 24.23). If a tool crashes, `run_mutation_gate` returns `ToolError` and the gate is FAILED.
````

New:

````text
Status mapping: mutmut `killed` → KILLED, `timeout` → TIMEOUT, `survived` and `suspicious` → SURVIVED, `skipped` excluded; Stryker `Killed`/`Timeout`/`Survived`/`NoCoverage` map directly, `CompileError` and `RuntimeError` are excluded (invalid mutants); PIT `KILLED`, `TIMED_OUT` → TIMEOUT, `SURVIVED`, `NO_COVERAGE`, `MEMORY_ERROR` → KILLED, `RUN_ERROR` excluded. Zero counted mutants gives `passed = false`. This does not change the Gate_Status_File. If a tool crashes, `run_mutation_gate` returns `ToolError`, and the gate status is not affected.
````

Only the last two sentences change. The status mapping before them is unchanged.

### B6. Error-handling table row

File: `.kiro/specs/capme-engine/design.md`, line 3122.

Old:

````text
| Mutation tool crash or zero mutants | Runner returns `ToolError`; `mutants_total == 0` | Gate FAILED; the temporary worktree is discarded, so no mutant reaches `src/` (V-3) | 24.23 |
````

New:

````text
| Mutation tool crash or zero mutants | Runner returns `ToolError`; `mutants_total == 0` | No effect on the Gate_Status_File; the temporary worktree is discarded, so no mutant reaches `src/` (V-3) | 24.5 |
````

### B7. "Mutation testing" summary bullets

File: `.kiro/specs/capme-engine/design.md`, lines 3178-3181.

Old:

````text
- Scope: changed lines of `base..head` under `src/`, applied by one normaliser for all three tools (V-4). Runs happen in a temporary worktree (V-3).
- Tier 2 threshold: hardened kill rate ≥ 0.85 (Req 24.23).
- Zero counted mutants, or a tool crash, gives FAILED (Req 24.23).
- The vanilla arm runs the same tools on the same diff and records `vanilla_mutation_kill_rate` for comparison only (Req 26.9).
````

New:

````text
- Scope: changed lines of `base..head` under `src/`, applied by one normaliser for all three tools (V-4). Runs happen in a temporary worktree (V-3).
- Reference value: 0.85. A report states whether it meets it. Nothing blocks on it.
- Zero counted mutants, or a tool crash, is reported and does not change a gate status.
- The vanilla arm runs the same tools on the same diff on demand and records `vanilla_mutation_kill_rate` for comparison only (Req 26.9).
````

### B8. Showcase_Report Limitations (design wording of Req 26.16)

File: `.kiro/specs/capme-engine/design.md`, line 2655.

Old:

````text
7. Limitations: the number of compared tasks; the model and token budget of each arm, read from `notes` (stating whether they were identical for every task); that all results come from the single project `project_id`; that hardened false negatives and hardened coverage are not measured; that Builder LLM cost is excluded from both arms; that the test-type breakdown is heuristic; and that Stage 0 path consistency can miss contradictions outside the pointisable subclass (Req 26.16).
````

New:

````text
7. Limitations: the number of compared tasks; the model and token budget of each arm, read from `notes` (stating whether they were identical for every task); that all results come from the single project `project_id`; that mutation kill rates come from on-demand runs, naming the tasks that have a hardened run and the tasks that have a vanilla run, with the shard count, the time budget and whether each result is partial; that hardened false negatives and hardened coverage are not measured; that Builder LLM cost is excluded from both arms; that the test-type breakdown is heuristic; and that Stage 0 path consistency can miss contradictions outside the pointisable subclass (Req 26.16).
````


---

## C. tasks.md

### C1. Task 16.1

File: `.kiro/specs/capme-engine/tasks.md`, lines 373-374.

Old:

````text
  - [ ] 16.1 Implement the TypeScript Mutation_Gate runner
    - `capme_verification/mutation/ts_stryker.py` using the shared normaliser; needed before the first TypeScript Tier 2 gate
````

New:

````text
  - [ ] 16.1 Implement the TypeScript mutation report runner (optional)
    - `capme_verification/mutation/ts_stryker.py` using the shared normaliser; optional report tool, not needed for any Tier 2 gate
````

### C2. Task 25.1

File: `.kiro/specs/capme-engine/tasks.md`, lines 605-606.

Old:

````text
  - [ ] 25.1 Implement the Kotlin Mutation_Gate runner
    - `capme_verification/mutation/kotlin_pit.py` using the shared normaliser; needed before the first Kotlin Tier 2 gate
````

New:

````text
  - [ ] 25.1 Implement the Kotlin mutation report runner (optional)
    - `capme_verification/mutation/kotlin_pit.py` using the shared normaliser; optional report tool, not needed for any Tier 2 gate
````

### C3. Ordering note

File: `.kiro/specs/capme-engine/tasks.md`, line 862.

Old:

````text
- The TypeScript and Kotlin mutation runners (tasks 16.1 and 25.1) come before the first Tier 2 task in their language, because a Tier 2 gate with no mutation tool records FAILED (Req 24.23).
````

New:

````text
- The TypeScript and Kotlin mutation runners (tasks 16.1 and 25.1) are optional report tools. No Tier 2 gate depends on them.
````

### C4. Task 32.2 title (not on the user list, same dependency)

File: `.kiro/specs/capme-engine/tasks.md`, line 780.

Old:

````text
  - [ ] 32.2 (b) Implement `run_vanilla_baseline` and the vanilla Mutation_Gate run
````

New:

````text
  - [ ] 32.2 (b) Implement `run_vanilla_baseline`; the vanilla mutation report is produced on demand
````

Decide first whether task 32.2 should still wire the vanilla run to `mutation_report --suite vanilla`. If it should, keep the title and change only the description.


---

## D. Power files (`powers/capme-verification/`)

### D1. capme-verification skill: tool table

File: `powers/capme-verification/skills/capme-verification/SKILL.md`, line 22.

Old:

````text
| `run_mutation_gate` | After each Builder attempt, and again for the vanilla suite | `task_id`, diff base and head commits, suite (`hardened` or `vanilla`) | `mutation_kill_rate`, `surviving_mutants`, `passed` |
````

New:

````text
| `run_mutation_gate` | On demand only, never as part of the gate. For a sharded run with a time budget, use `python -m capme_verification.mutation_report <task_id>` | `task_id`, diff base and head commits, suite (`hardened` or `vanilla`) | `mutation_kill_rate`, `surviving_mutants`, `passed` |
````

### D2. capme-verification skill: gate rule

File: `powers/capme-verification/skills/capme-verification/SKILL.md`, line 30.

Old:

````text
- A Tier 2 task is PASSED only if the locked harness passes, `harness_tampered` is false, and the hardened kill rate is 0.85 or higher. Anything else is FAILED, including tool errors and zero mutants (Req 24.23).
````

New:

````text
- A Tier 2 task is PASSED only if the locked harness passes, `harness_tampered` is false, and no changed file is out of scope. Anything else is FAILED, including a tool error in the locked harness. Mutation kill rates are reported on demand and never change a status.
````

### D3. run-the-gate skill: step list

File: `powers/capme-verification/skills/run-the-gate/SKILL.md`, lines 17-21.

Old:

````text
   1. `run_locked_harness(task_id)`.
   2. `run_mutation_gate(task_id, base, head, "hardened")`. Run it even if step 1 failed.
   3. `log_oracle_event` once per oracle result.
   4. `submit_langfuse_trace` once per Agent_Step and once per deterministic stage.
   5. Record PASSED or FAILED (rule below).
````

New:

````text
   1. `run_locked_harness(task_id)`.
   2. `log_oracle_event` once per oracle result.
   3. `submit_langfuse_trace` once per Agent_Step and once per deterministic stage.
   4. Record PASSED or FAILED (rule below).
````

The change deletes the `run_mutation_gate` step and renumbers the rest.

### D4. run-the-gate skill: vanilla step

File: `powers/capme-verification/skills/run-the-gate/SKILL.md`, line 23.

Old:

````text
5. **Vanilla_Baseline_Agent Agent_Step** (Builder model), then `run_vanilla_baseline`, then `run_mutation_gate(..., "vanilla")` on the same diff, then `log_oracle_event` for the VANILLA_BASELINE summary.
````

New:

````text
5. **Vanilla_Baseline_Agent Agent_Step** (Builder model), then `run_vanilla_baseline`, then `log_oracle_event` for the VANILLA_BASELINE summary. A vanilla mutation kill rate, if wanted, comes from `python -m capme_verification.mutation_report <task_id> --suite vanilla`.
````

### D5. run-the-gate skill: PASSED rule

File: `powers/capme-verification/skills/run-the-gate/SKILL.md`, line 26.

Old:

````text
PASSED only if the locked harness passes, `harness_tampered` is false, and the hardened kill rate is 0.85 or higher. Otherwise FAILED. A tool error and zero generated mutants both count as FAILED.
````

New:

````text
PASSED only if the locked harness passes, `harness_tampered` is false, and no changed file is out of scope. Otherwise FAILED. A tool error in the locked harness counts as FAILED. Mutation results never change the status.
````

### D6. read-the-showcase-report skill: Limitations bullet

File: `powers/capme-verification/skills/read-the-showcase-report/SKILL.md`, line 24.

Old:

````text
- Read the Limitations section first. It states the number of tasks compared, the model for each role, that the hardened arm combines a separate Verifier model with the Builder model while the vanilla arm uses the Builder model only, that token budgets were not enforced to be equal, and that results come from one project. Any quote of a result must keep these caveats.
````

New:

````text
- Read the Limitations section first. It states the number of tasks compared, the model for each role, that the hardened arm combines a separate Verifier model with the Builder model while the vanilla arm uses the Builder model only, that token budgets were not enforced to be equal, that results come from one project, and that mutation kill rates come from on-demand runs (which tasks have one, shard count, time budget, whether partial). Any quote of a result must keep these caveats.
````

The new text differs from the old only in the added mutation clause.

### D7. plugin.json description

File: `powers/capme-verification/plugin.json`, line 5.

Old:

````text
  "description": "Hardened verification pipeline for spec tasks: locked property-test harness, mutation gate, vanilla baseline comparison, arbiter resolution and a showcase report, served by the capme-verification MCP server. Hooks and the server make no LLM calls.",
````

New:

````text
  "description": "Hardened verification pipeline for spec tasks: locked property-test harness, on-demand mutation report, vanilla baseline comparison, arbiter resolution and a showcase report, served by the capme-verification MCP server. Hooks and the server make no LLM calls.",
````


---

## E. Other places that describe the gate (found by search; not on the requested list)

### E1. Steering `showcase-report-rules.md`: Limitations list

File: `.kiro/steering/showcase-report-rules.md`, line 30.

Old:

````text
- That the results come from one project.
````

New:

````text
- That the results come from one project.
- That mutation kill rates come from on-demand runs and not from the gate, naming the tasks that have a hardened run, the tasks that have a vanilla run, the shard count and time budget, and whether each result is partial.
````

### E2. Steering `product.md`: Tiers paragraph

File: `.kiro/steering/product.md`, line 31.

Old:

````text
Each task has a tier (0, 1 or 2) set by the `_Tier: N_` line in `tasks.md`. Tier 2 tasks go through the locked harness and the Mutation_Gate (kill rate 0.85 or higher).
````

New:

````text
Each task has a tier (0, 1 or 2) set by the `_Tier: N_` line in `tasks.md`. Tier 2 tasks go through the locked harness. Mutation kill rate (reference value 0.85) is reported on demand and does not decide a task's status.
````


Also affected, not quoted here:

- `.kiro/workflows/scripts/capme_step.py` line 148 (comment that lists `run_mutation_gate` among the steps) and the workflow recipe's gate step.
- `docs/kiro-experiments/workflow-vs-spec-tasks.md` rows for criteria 22, 23 and 24.38 (they map the mutation gate and the 0.85 rule into the `gate` step).
- `verification/README.md` lines 18 and 30 (describe `diff_mutate.py` and "Tier 2 must reach >= 85%"). This README looks like background text for an earlier design; check before changing it.
- `.kiro/specs/capme-engine/tasks.meta.json` may carry copies of task titles for 16.1, 25.1 and 32.2. Not checked.

Nothing above was changed by this documentation task.
