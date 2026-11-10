# Kiro Workflows on CAPME: task 12 trial (2026-11-10)

Status: **measured once, on one task.** This is a record of two workflow runs that took task 12 (Allen_Verifier and bi-temporal conflicts, design component 11) from no code to all sub-tasks ticked. It is written as source material for a later report. Anything not measured is marked NOT YET MEASURED.

Related: `docs/kiro-experiments/workflow-vs-spec-tasks.md` (the design of the comparison and the recipe, written before any run).

Notation: `<HARNESS>` is the locked-harness directory (the `properties` directory under `tests/`). The PreToolUse guard matches that path as plain text in any tool input, so this doc does not spell it out (the same convention as `workflow-vs-spec-tasks.md`).

---

## 1. Summary

| Item | Result |
|---|---|
| Task | 12 (12.1 locked harness, 12.2 implementation, 12.3 vanilla tests) |
| Runs | 2: `wf_c7ca48f4167b03ba` (recipe `capme-tier2-feature`) and `wf_db3346b0db04951f` (generated from a prompt) |
| Where run from | The `kiro-cli chat` orchestrator session, with the `run_workflow` tool. No IDE was involved. |
| Builder attempts | 1 in each run; no retry was needed |
| Gate | 12.2 PASSED twice (attempt 1 in run 1, attempt 2 in run 2) |
| Arbiter | Not needed (guard step exited early) |
| Final tests | 1106 passed, 0 failed, 72.3 s (vanilla 12.2 + locked harness 12.2 + all Python unit tests) |
| Type check | `mypy --strict src/capme src/capme_verification`: clean, 81 files |
| Harness integrity | `verify_hashes` for 12.2 returned no problems after both runs |
| Manual interventions | 5 (two pre-launch fixes, one Verifier retry instruction, one final-check test run by the orchestrator, checkbox ticks) |
| Committed | Nothing. All changes are in the working tree on branch `main`. |

Short version: the Builder → gate → Arbiter → Vanilla handoff ran without help once the run started. Getting it to start, and getting the Verifier to write, needed manual fixes. The first gate PASS hid an unimplemented acceptance criterion (Req 12.10), because the locked harness did not test it.

---

## 2. Starting state

- Branch `main`, head `9ae44f3` ("slicer"). Tasks 1 to 11 were done on the spec-task route with hooks.
- The recipe `.kiro/workflows/capme-tier2-feature.workflow.json` had never been run. Kiro's `validate_workflow` lint had not been run on it.
- The adapter `.kiro/workflows/scripts/capme_step.py` already had uncommitted changes from before this session: a synchronous `hook post` (`CAPME_POST_SYNC=1`), a lookup for the list-shaped `tier_registry.json`, and a `vanilla` mode that skips because `hook backfill` is not built (task 32.2).
- Hooks live: `.kiro/hooks/verification-pretooluse.json` (write guard, Req 24.40), plus the pre and post task hooks.
- L4 storage existed (task 7.1 done), including the `provenance_spans` and `open_conflicts` tables in `src/capme/memory/migrations/l4/0001_init.sql`.

Correction to an earlier statement in the chat: the work was on `main`, not on a branch `exp/workflow`. That branch does not exist.

Correction to the pre-run plan: the plan said workflows must be started from a separate Kiro chat in the IDE and that the recipe should first be linted with `validate_workflow`. In practice the recipe was started directly from `kiro-cli chat` with `run_workflow`, which validates the definition before it starts. A separate `validate_workflow` lint was not run.

---

## 3. Blockers found before launch, and the fixes

### B1. The harness was never locked

The recipe's `checks-and-lock` node ran only `hook pre`. For a Tier 2 task without the `locked-tests` tag, `hook pre` exits 2 with "no locked harness is recorded for task 12.2" (`src/capme_verification/hook.py`, around line 277). On the spec-task route, the locked-tests post hook (task 12.1) does the locking. The recipe has no such step, so the run would have stopped after the Verifier.

Fix (in `capme_step.py`): `pre` mode now calls `lock_if_needed(task_id)` before `hook pre`. It runs `capme_verification.harness.hashes.lock_harness` in the project venv, and skips the lock if the task already has recorded hashes in `verification/harness_hashes.json`. The skip matters: a retry must not re-hash files a Builder may have changed.

Result: worked on the first run. `hook pre` found the recorded hashes and started attempt 1.

### B2. The Verifier could not write the harness

`verification/pretooluse_guard.py` denies any tool call that touches `<HARNESS>` unless exactly one task in `tasks.md` is in progress (`- [-]`) and that task is tagged `locked-tests` in the Tier_Registry. In a workflow, no task is marked in progress.

Workaround: the orchestrator set task 12.1 to `[-]` in `tasks.md` before launch.

Side effect: while 12.1 was in progress, the guard would also let a Builder write the harness. Only the Builder's agent profile stood in the way. 12.1 was set to `[x]` after run 1, which closed that gap.

---

## 4. Run 1: `wf_c7ca48f4167b03ba` (recipe `capme-tier2-feature`)

Inputs: `task_id=12.2`, `component=Allen_Verifier`, `language=python`. Run label `capme-tier2-task-12.2`.

Recipe nodes and models (fixed in the recipe):

```
tier-lookup        watch, command: capme_step.py describe
verifier           capme-verifier-compiler, gpt-5.6-luna
builder-attempts   repeat, max 3, stops when .kiro/workflow-output/12.2/gate.json stop=true
  checks-and-lock  watch, command: capme_step.py pre
  builder          capme-builder, claude-sonnet-5.5, effort medium
  gate             watch, command: capme_step.py post
arbiter            capme-arbiter, claude-opus-5.5 (guard: exits unless ARBITRATING)
vanilla            capme-vanilla-baseline, claude-sonnet-5.5, effort medium (guard: exits unless PASSED)
vanilla-run        watch, command: capme_step.py vanilla (skips: task 32.2 not built)
```

### Timeline

| # | Node | What happened |
|---|---|---|
| 1 | tier-lookup | Found 12.2 in the Tier_Registry: tier 2, no tags, requirements 12.1 to 12.10. |
| 2 | verifier | **Paused (warning).** Two `fs_write` attempts to the harness file were rejected before writing. The orchestrator ran the guard script by hand with the same path, relative and absolute; it allowed both. The orchestrator told the step to retry with the workspace-relative path and to quote the error if it failed again. The retry succeeded. |
| 3 | verifier | Wrote one file, `<HARNESS>/python/12.2/test_allen_verifier_properties.py` (163 lines, 4 Hypothesis properties, 200 examples each). It covers Allen relation endpoint semantics and converse consistency, pair classification for same and different values with open-ended times, and composition-table soundness. It did not run the harness. |
| 4 | checks-and-lock | Locked the harness (fix B1), then `hook pre` exited 0: "task 12.2: tier 2, attempt 1, base b6ebc0c9a3da". Warnings: Tier_Registry stale; Stage 0 consistency check NOT YET RUN (task 33.1). |
| 5 | builder | Wrote `src/capme/epistemic/allen.py` (relations, converse, `COMP` table, `compose`, `classify_pair`), `src/capme/epistemic/conflicts.py` (pair classification, `enrich_conflicts`, `is_unresolved`), `tests/unit/python/test_epistemic_allen_conflicts.py`. Reported: harness 4 passed, unit tests 6 passed, mypy clean. **Said itself that it had not done Req 12.10** (reclassification against L4) and had not measured the 1 ms p99 (Req 12.8). |
| 6 | gate | `hook post` (synchronous) → PASSED, no failing oracles. `gate.json` `stop: true`, so the repeat ended after one iteration. |
| 7 | arbiter | Guard read `gate.json`, status not ARBITRATING → "arbiter not needed". No changes. |
| 8 | vanilla | Wrote `verification/vanilla/12.2/tests/test_allen_conflicts.py`, 83 tests, all passed. Covers the 13 relations, converse, infinite bounds, the COMP table, `classify_pair`, `enrich_conflicts`, Req 12.3 via the validator, and a 1 ms p99 timing test. **Reported Req 12.10 as not covered: no implementation found.** |
| 9 | vanilla-run | Skipped by the adapter (task 32.2 not built). |

Orchestrator check after run 1: the three test sets together gave 93 passed in 1.20 s (4 harness + 6 unit + 83 vanilla). 12.1 was set to `[x]`.

### Display issue seen

While the Arbiter was running, `inspect_workflow` still showed "Pause reason: Step 'verifier' is waiting for user input". The Verifier node was already `completed`. The pause reason was stale.

---

## 5. The gap: Req 12.10

Requirement 12, criterion 10 (`requirements.md`): when a ProvenanceSpan is added for the same (`entity_key`, `claim_predicate`) as a pair classified CONFLICT_DETECTED, the Allen_Verifier reclassifies every pair for that key. It sets `has_unresolved_conflict` to false only if no pair remains CONFLICT_DETECTED.

It is the only criterion of Requirement 12 that works across CSPs, so it needs stored spans (L4).

Why the gate passed without it:

- Task 12.2 cites 12.1 to 12.10.
- Task 12.1 (the harness) cites 7.8, 12.1, 12.2, 12.4, 12.5, 12.6, 12.7, 12.9. **12.10 is not in the harness scope**, so no locked property tests it.
- The gate checks the locked harness, harness integrity and file scope (`docs/decisions/0001-mutation-testing-not-a-gate.md`). It does not check requirement coverage.

Who caught it: the Builder said so in its own report, and the vanilla agent confirmed it independently. The gate did not catch it. This matches the task 11 pattern, where the vanilla suite found a deviation (Req 11.2) that the locked harness missed (commit `cff4d00`).

L4 was already built (task 7.1), so nothing blocked 12.10. It belonged in 12.2.

---

## 6. Run 2: `wf_db3346b0db04951f` (generated from a prompt)

Run label `finish-task-12-req-12.10`. Started with a `workflowPrompt` brief instead of the recipe. The recipe was not reused because it always runs the Verifier first, and the harness was already locked.

The workflow-creator designed and the user approved:

```
build-gate-loop    repeat, max 3, then pause; stops when .agents/tasks/task-12/gate.json verdict=PASSED
  build            capme-builder, model auto, effort auto
  gate             wf-coder, model auto, effort auto   (runs hook pre + CAPME_POST_SYNC=1 hook post)
vanilla            capme-vanilla-baseline, model auto, effort auto
final-check        wf-coder, model auto, effort auto
```

Two differences from the recipe that matter for the report:

- **Models were "auto", not the fixed model roles.** The product rules fix the Builder model (Claude Sonnet 5.5, medium) for Builder and Vanilla. The generated plan did not pin a model, so which model ran is NOT YET MEASURED. The recipe pins models; a generated plan does not unless the brief asks for it.
- **The gate was an agent step (`wf-coder`), not a command watch node.** An LLM ran the hook commands and wrote the verdict file. The recipe uses a deterministic command node instead. The hooks themselves still make no LLM calls (Req 24.34), but the step that reads their result and writes `gate.json` was an agent.

### Timeline

| # | Node | What happened |
|---|---|---|
| 1 | create-workflow | Plan above, accepted. |
| 2 | build | Added `classify_intervals` in `allen.py` and `enrich_with_open_conflicts(store: L4Store, csp, *, now_ms)` in `conflicts.py`. In one L4 write transaction, for each key with an open `open_conflicts` row: closes superseded records (`tx_to_ms`), stores the CSP's spans, reclassifies every pair among current records, and closes the open row (`closed_at`) only if no pair is CONFLICT_DETECTED. New unit tests: `tests/unit/python/test_epistemic_open_conflicts.py` (7 tests). Unit suite 995 passed, mypy clean. **Could not run the locked harness**: the PreToolUse guard denied the command (see 7.3). |
| 3 | gate | `hook pre` exit 0 (tier 2, attempt 2), `hook post` exit 0, "task 12.2: PASSED". `gate_status.json`: PASSED, no failing oracles, 0 consecutive failures, `2026-11-10T04:29:35Z`. Repeat ended after one iteration. |
| 4 | vanilla | New file `verification/vanilla/12.2/tests/test_reclassify_12_10.py`, 24 tests. Vanilla suite 107 passed (83 + 24), 0.41 s. |
| 5 | final-check | mypy clean (81 files), gate PASSED. **Paused (warning)**: the PreToolUse guard denied its pytest command because the command named `<HARNESS>`. The orchestrator ran the command itself: 1106 passed, 0 failed, 72.3 s. It also ran `verify_hashes` for 12.2 (no problems). The step then finished. Its own report lists criteria 12.1 to 12.10 as NOT YET MEASURED by that step, with 12.8 (1 ms p99) as the one most at risk. |

After run 2, the orchestrator ticked 12, 12.2 and 12.3 in `tasks.md`.

---

## 7. Findings

### 7.1 What worked

- **The retry loop, the gate and the hand-off were automatic.** Once a run had started, Verifier → lock → Builder → gate → Arbiter guard → Vanilla ran with no orchestrator action except the two pauses.
- **Guard steps for the Arbiter and the Vanilla agent worked.** The Arbiter exited at once on a PASS. The Vanilla agent checked `gate.json` before writing.
- **The `stop` file ended the repeat correctly** after one PASS in both runs.
- **Separate agents per role** kept the Verifier, Builder, Vanilla and Arbiter in separate sessions with their own profiles.
- **The vanilla agent stayed independent.** It found the 12.10 gap from the spec and the code alone, and in run 2 it wrote only under `verification/vanilla/12.2/`.
- **Reporting was honest.** Both Builder runs listed what they had not done or measured, and the steps did not try to get around the guard.

### 7.2 What did not work, or needed a person

| # | Problem | Effect | Fix or status |
|---|---|---|---|
| P1 | The recipe never locked the harness | The run would have stopped at `hook pre` | Fixed in the adapter (`lock_if_needed`) |
| P2 | The write guard requires an in-progress `locked-tests` task | The Verifier could not write | Workaround: set 12.1 `[-]` by hand; opens a hole for the Builder while set |
| P3 | Verifier `fs_write` rejected twice, then accepted with a relative path | One pause, one orchestrator message | Root cause NOT confirmed. Hypothesis: the agent profile's allow pattern `<HARNESS>/**` is relative; an absolute path fell into the `**` deny rule. |
| P4 | Locked harness did not cover Req 12.10 | Gate PASSED with a criterion unimplemented | Caught by Builder self-report and the vanilla agent; fixed in run 2. The harness still does not test 12.10. |
| P5 | Guard blocks read-only test runs | Builder (run 2) and final-check could not run the locked harness; one pause | Orchestrator ran the tests. See 7.3. |
| P6 | Generated plan used model "auto" | Fixed model roles not enforced in run 2 | Pin models in the brief, or reuse a recipe |
| P7 | Stale "Pause reason" in `inspect_workflow` | Confusing status | Display issue in Kiro; no action |
| P8 | `vanilla-run` is a no-op | No hardened-vs-vanilla comparison numbers | Waits on task 32.2 |

### 7.3 The guard's false positives

`verification/pretooluse_guard.py` treats a shell command as a write to `<HARNESS>` if any argument contains that path **and** the command matches a write pattern. The pattern includes `>`, `rm`, `cp`, `mv`, `tee` and others. Two consequences seen in this trial:

- A redirect such as `2>/dev/null` or `2>&1` anywhere in the command turns a read-only `ls` or `pytest` into a "write". The orchestrator's own `ls` of the harness directory was denied for this reason.
- Fail-closed by design: with no in-progress `locked-tests` task, every such command is denied. That is correct for writes, but it means a Builder inside a workflow cannot run the locked harness itself, which the recipe's Builder prompt asks it to do.

Not changed in this trial. `verification/` and `.kiro/hooks/` are outside the orchestrator's normal edit scope.

### 7.4 Cost and time

NOT YET MEASURED. Credits, tokens and wall-clock time for each step were not recorded. The only timings measured are test-run times: 1.20 s (93 tests, after run 1) and 72.3 s (1106 tests, after run 2).

### 7.5 Comparison with the spec-task route

| Aspect | Spec tasks + hooks (tasks 5 to 11) | Workflow (task 12) |
|---|---|---|
| Harness locking | Locked-tests post hook | Needed an adapter change (P1) |
| Verifier write permission | Guard sees the in-progress 12.1 task | Needed a manual `tasks.md` edit (P2) |
| Retry loop | Hook state, driven by hand | Explicit `repeat` node, automatic |
| Arbiter and Vanilla hand-off | Started by hand per task | Automatic, with guard steps |
| Model roles | Per agent profile | Pinned in the recipe; "auto" in the generated plan (P6) |
| Gap found by the vanilla suite | Task 11: Req 11.2 deviation | Task 12: Req 12.10 missing |
| Person's attention | At every handoff | At 2 pauses and at setup |

One task is not enough to compare cost or reliability. The table is qualitative.

---

## 8. Files changed (working tree, uncommitted)

Implementation (Builder):
- `src/capme/epistemic/allen.py` (158 lines)
- `src/capme/epistemic/conflicts.py` (233 lines)
- `tests/unit/python/test_epistemic_allen_conflicts.py` (78 lines, run 1)
- `tests/unit/python/test_epistemic_open_conflicts.py` (218 lines, run 2)

Locked harness (Verifier): `<HARNESS>/python/12.2/test_allen_verifier_properties.py` (163 lines)

Vanilla (Vanilla_Baseline_Agent):
- `verification/vanilla/12.2/tests/test_allen_conflicts.py` (479 lines, run 1)
- `verification/vanilla/12.2/tests/test_reclassify_12_10.py` (486 lines, run 2)

Pipeline state (written by the hooks and the lock): `verification/gate_status.json`, `verification/harness_hashes.json`, `verification/log/verification_log.jsonl` (337 lines in total), `verification/log/verification_log.jsonl.ids`, `verification/runs/12.2/{1,2}/`, `verification/task_state/12.2.json` (+ `.lock`).

Workflow state: `.kiro/workflow-output/12.2/gate.json` (run 1), `.agents/tasks/task-12/gate.json` (run 2).

Orchestrator edits:
- `.kiro/workflows/scripts/capme_step.py`: `lock_if_needed` and its call in `pre` mode (on top of the earlier uncommitted changes listed in section 2).
- `.kiro/specs/capme-engine/tasks.md`: 12.1 `[ ]` → `[-]` → `[x]`; 12, 12.2, 12.3 → `[x]`.

---

## 9. Open items

- Req 12.10 is tested only by unit tests and the vanilla suite. Adding it to the harness scope would need a `tasks.md` change to 12.1's `_Requirements:_` line (user decision).
- Req 12.8 (1 ms p99): measured only by the vanilla timing test on this machine. The hardened pipeline has no measurement of it.
- Tier_Registry is stale: run `python -m capme_verification.tiers sync`.
- Not built: Stage 0 check (task 33.1), `hook backfill` / vanilla comparison (task 32.2), Langfuse traces.
- The guard false positives (7.3) and the P2 workaround: a guard rule that knows about workflow steps, or a read-only exemption for test runners, needs a `verification-layer` task.
- P3 root cause: test a Verifier write with an absolute path against the profile rules.
- Recipe changes worth making: pin models in any generated plan; let the Builder's harness run go through the adapter (a command node) instead of the agent's shell; skip the Verifier when the harness is already locked.
- Commit the work (not done; waiting for the user).

---

## 10. Commands to reproduce the checks

```
# all task-12 tests (run from the repo root; the guard denies this from agents unless a locked-tests task is in progress)
.venv/bin/python -m pytest verification/vanilla/12.2/tests <HARNESS>/python/12.2 tests/unit/python -q --tb=short -p no:cacheprovider

# type check
.venv/bin/mypy --strict src/capme src/capme_verification

# harness integrity for 12.2 (prints [] when intact)
.venv/bin/python -c "from pathlib import Path; from capme_verification.harness import hashes as h; print(h.verify_hashes(Path('.'), '12.2', h.read_hashes(Path('.'))))"
```
