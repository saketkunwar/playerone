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

---

# Task 13 trial: Mutation_Risk_Gate (2026-11-10)

Status: **measured once.** One run of the recipe, `wf_98562461dadc9b6c` (run label `capme-tier2-task-13.2`). Inputs: `task_id=13.2`, `component=Mutation_Risk_Gate`, `language=python`.

Naming note for the report: the "Mutation_Risk_Gate" (Requirement 13, design component 12) is a product feature. It is the deterministic risk gate that holds high-risk changes for the desk, so that "a misheard 'yes' can never execute a dangerous change". It has nothing to do with mutation testing (`docs/decisions/0001-mutation-testing-not-a-gate.md`).

## T13.1 Summary

| Item | Result |
|---|---|
| Builder attempts | 1 (no retry) |
| Gate | 13.2 PASSED, `2026-11-10T04:51:19Z`, no failing oracles, 0 consecutive failures |
| Arbiter | Not needed (guard step exited) |
| Locked harness | 1 file, 398 lines, 7 tests (6 Hypothesis `@given` properties + 1 other) |
| Vanilla suite | `verification/vanilla/13.2/tests/test_mutation_risk_gate.py`, 466 lines, 77 tests |
| Orchestrator re-check | harness + vanilla: 84 passed, 1.51 s. All of `tests/`: 1258 passed, 88.0 s. `mypy --strict`: clean, 85 files. `verify_hashes` 13.2: no problems. |
| Pauses during the run | **0** (task 12 run 1 had 1) |
| Manual interventions | 3, all outside the run: slices made, recipe prompts edited and 13.1 set `[-]` before launch; 13.1 set `[x]` and 13, 13.2, 13.3 ticked after |
| Committed | Not at the time of writing |

## T13.2 Changes made before launch (from the task 12 lessons)

1. **Pre-made spec slices.** `python3 scripts/spec_slice.py <id> --out .kiro/spec-slices/<id>.md` for 13.1 (16,459 bytes), 13.2 (15,197) and 13.3 (12,169). The three spec files total 413,603 characters. The directory `.kiro/spec-slices/` did not exist during task 12, so the shell-less Verifier had no slice then.
2. **Recipe prompts.** A `CONTEXT:` paragraph was appended to the `verifier`, `builder` and `vanilla` prompts in `.kiro/workflows/capme-tier2-feature.workflow.json`. Each says to work from the slice or the slicer, not to read the spec files whole, and to list in the final message what spec text was read. That last part makes slicer use observable.
3. **Write-guard workaround** as in task 12 (B2): 13.1 set to `[-]` before launch.
4. **The lock fix (B1)** from task 12 was already in the adapter. It worked again: `hook pre` started attempt 1 with base `5be986e098a7`.

## T13.3 Timeline

| # | Node | What happened |
|---|---|---|
| 1 | tier-lookup | 13.2 found: tier 2, no tags, 16 requirement ids (13.1 to 13.7, 13.9, 13.10, 13.14 to 13.19, 16.15). |
| 2 | verifier | Wrote `<HARNESS>/python/13.2/test_mutation_risk_gate_properties.py`. Covers risk floors and classifier-unavailable defaults, Critical_Scope segment-prefix intersection, affect-invariant routing, HIGH_CRITICAL routed only to DESKTOP_DIFF, rejection of unsafe approvals, at-most-once execution and late answers. **No pause this time:** the first write was accepted. |
| 3 | checks-and-lock | Locked, then `hook pre` exit 0 (tier 2, attempt 1). Same warnings as task 12: Tier_Registry stale; Stage 0 NOT YET RUN (task 33.1). |
| 4 | builder | Created `src/capme/hitl/scopes.py` (50 lines), `risk.py` (64), `executor.py` (57), `gate.py` (224). Changed `src/capme/csp/models.py`, `src/capme/bridge/events.py`, `src/capme/bridge/mode_detector.py` (+24/−17 lines in total). Reported: harness 7 passed, full suite 1258 passed, mypy clean. |
| 5 | gate | `hook post` → PASSED. Repeat ended after one iteration. |
| 6 | arbiter | Guard → "arbiter not needed". No changes. |
| 7 | vanilla | 77 tests, all passed on one run. |
| 8 | vanilla-run | Skipped by the adapter (task 32.2 not built). |

## T13.4 Slicer use (what each agent reported)

| Agent | Reported reading |
|---|---|
| Verifier | `.kiro/spec-slices/13.2.md` and `13.1.md`, plus two ranged reads of `design.md`: lines 540–584 (`ClientConnection`) and 1430–1619 (enums and models). Read no `src/` implementation. |
| Builder | Ran `python3 scripts/spec_slice.py 13.2` once. Read no other spec sections. |
| Vanilla | Its final message did not state which slice it used, despite the prompt. NOT YET MEASURED. |

These are the agents' own reports. Kiro did not provide a log of file reads, so they are not independently checked. Token counts per step: NOT YET MEASURED.

## T13.5 Findings

### What worked

- **No pauses.** The Verifier wrote on the first attempt. In task 12 it was rejected twice before writing (P3). What changed is unknown: the prompt gave a relative path both times, so the root cause of P3 is still unconfirmed.
- **The slice was used by the Verifier and the Builder** (as reported), with only two small extra ranged reads by the Verifier.
- **Lock fix and guard steps** behaved as in task 12.

### What needs attention

| # | Finding | Effect | Status |
|---|---|---|---|
| F1 | **The harness drove a refactor.** The harness imports `Surface` and `RenderCell` from `capme.csp.models`, but they lived elsewhere (the bridge events module). The Builder moved them into `csp/models.py` and updated two bridge files to import from there. | The Verifier's guess at a module path, made without reading `src/` (as the barrier requires), changed the code layout. It is a reasonable move, but no person decided it. | Accepted; full suite and mypy pass. Worth a review. |
| F2 | **No Builder unit tests.** No new file under `tests/unit/` for 13.2. The Builder relied on the locked harness and the existing suite. | Coverage of 13.2 comes only from the 7 harness tests and the 77 vanilla tests. | Open. The recipe's Builder prompt does not require unit tests. |
| F3 | **Double_Confirmation_Dialogue not built.** A MEDIUM approval by VOICE is rejected until it exists (`gate.py`, Req 13.11 comment). | Correct deferral: the dialogue is task 20 (`capme/hitl/dialogue.py`), not part of 13.2. | No action; task 20. |
| F4 | **Builder assumption:** `renders_visual` treats only KINETIC render cells as non-visual. | Affects Req 13.14 (execute LOW/MEDIUM on TAP or DESKTOP_DIFF from a cell that renders visual components). | Unverified against design.md. Review. |
| F5 | **Req 13.19 has no code reference in `src/capme/hitl/`.** 13.19 is the CAPME_Bridge's job (defer with GATE_UNAVAILABLE when the gate is down). | Task 15.2 also cites 13.19, so it is probably meant to land in the pipeline wiring. | Not checked further; confirm during task 15. |
| F6 | **Harness scope vs implementation scope.** 13.1 (harness) cites 13.2 to 13.7, 13.9, 13.10, 13.17, 13.18 plus 16.15, 21.13, 21.17, 24.43. 13.2 also cites 13.1, 13.14, 13.15, 13.16, 13.19, which the harness does not target. | Same pattern as Req 12.10: the gate's PASS does not cover those criteria. `gate.py` has code for 13.14, 13.15 and 13.16; the vanilla suite tests some of it, but no test is mapped per criterion. | Open. |
| F7 | **The orchestrator's own command was denied by the guard.** A setup command with a guard self-test string (the harness path), redirects and `sed -i` was blocked. It was split and rerun. | Another case of the false positives in 7.3. | No change. |
| F8 | **Vanilla agent ignored the "state which slice" instruction.** | Slicer use for the vanilla step cannot be reported. | Make it a required line in the final message, or check with a hook. |

## T13.6 Task 12 vs task 13

| | Task 12, run 1 | Task 13 |
|---|---|---|
| Route | Recipe | Recipe |
| Pre-made slices | No | Yes |
| Pauses | 1 (Verifier write) | 0 |
| Builder attempts | 1 | 1 |
| Gate | PASSED | PASSED |
| Second run needed | Yes (Req 12.10 missing) | No (no missing criterion was reported) |
| Builder unit tests | 6 | 0 |
| Harness tests / vanilla tests | 4 / 83 | 7 / 77 |
| Code layout changed to fit the harness | No | Yes (F1) |

## T13.7 Files changed (task 13)

- New: `src/capme/hitl/{scopes,risk,executor,gate}.py`, `<HARNESS>/python/13.2/test_mutation_risk_gate_properties.py`, `verification/vanilla/13.2/tests/test_mutation_risk_gate.py`, `.kiro/spec-slices/13.{1,2,3}.md`, `.kiro/workflow-output/13.2/gate.json`, `verification/runs/13.2/`, `verification/task_state/13.2.json` (+ `.lock`).
- Changed: `src/capme/csp/models.py`, `src/capme/bridge/events.py`, `src/capme/bridge/mode_detector.py`, `.kiro/workflows/capme-tier2-feature.workflow.json` (CONTEXT paragraphs), `.kiro/specs/capme-engine/tasks.md` (13.1 `[ ]` → `[-]` → `[x]`; 13, 13.2, 13.3 → `[x]`), `verification/gate_status.json`, `verification/harness_hashes.json`, `verification/log/verification_log.jsonl` and `.ids`.

## T13.8 Open items added by task 13

- Review F1 (types moved into `csp/models.py`) and F4 (`renders_visual` assumption).
- Decide whether the recipe's Builder prompt should require unit tests (F2).
- Confirm Req 13.19 lands in task 15.2 (F5).
- Cost and time per step: still NOT YET MEASURED.

---

# Task 14 trial: Continuity_Ledger (2026-11-10)

Status: **measured once.** The recipe run failed partway, and the rest of the designed path was finished by hand and with two single-agent launches. This is the first trial where **the locked harness was defective**, the case the earlier caution named ("if the locked harness has a defect, the 3-attempt Builder loop can't repair it").

Runs:

| Run id | Label | Shape | Outcome |
|---|---|---|---|
| `wf_77f0e0104ab44edc` | `capme-tier2-task-14.2` | Recipe `capme-tier2-feature` (`task_id=14.2`, `component=Continuity_Ledger`, `language=python`) | **failed** in Builder attempt 2 |
| `wf_0178f32b8169abec` | `arbiter-task-14.2-harness-defect` | `agent://capme-arbiter`, one step | completed: TEST_UPDATED |
| `wf_4ee1fe5fb5ca4fad` | `vanilla-task-14.2` | `agent://capme-vanilla-baseline`, one step | completed: 82 tests |

## T14.1 Summary

| Item | Result |
|---|---|
| Final gate | 14.2 PASSED, `2026-11-10T05:24:07Z`, attempt 5, no failing oracles |
| Gate history | attempt 1 FAILED (workflow) → attempt 2 pre only, Builder errored (workflow) → attempts 3, 4 FAILED (orchestrator, adapter commands) → ARBITRATING → Arbiter TEST_UPDATED → re-lock → attempt 5 PASSED |
| Locked harness | 1 file, 412 lines, 3 property tests (P28, P29, P30); 3 passed in 1.03 s after the fix |
| Builder output | `src/capme/ledger/ledger.py` (327 lines), `src/capme/ledger/wiring.py` (117), `src/capme/bridge/server.py` (+4, `connect_hooks`), 2 unit test files (155 + 125 lines) |
| Vanilla suite | `verification/vanilla/14.2/tests/` (`conftest.py`, `test_ledger.py` 812 lines, `test_wiring.py` 508 lines): 82 passed, 0.97 s |
| Orchestrator re-check | `pytest tests`: 1277 passed, 88.9 s (after a rename, see F7). Vanilla 14.2 alone: 82 passed. `mypy --strict`: clean, 87 files. `verify_hashes` 14.2: no problems. |
| Pauses | 1 (Builder attempt 1 asked what to do about the harness) |
| Spec gaps reported | 14.5, 14.8, 14.9, 14.10 second half (see T14.6) |
| `tasks.md` | 14.1 `[x]`, 14.3 `[x]`. **14.2 and 14 left `[ ]`** pending a decision on the gaps. |
| Committed | Not at the time of writing |

## T14.2 Before launch

Same as task 13: slices made for 14.1 (7,572 bytes), 14.2 (9,461) and 14.3 (5,921); 14.1 set `[-]`. The recipe was **not** changed after task 13, so the runs compare cleanly.

## T14.3 Timeline

| # | Where | What happened |
|---|---|---|
| 1 | tier-lookup | 14.2: tier 2, 17 requirement ids (14.1 to 14.17). |
| 2 | verifier | Wrote the harness `test_continuity_ledger.py` (P28 terminal transitions, P29 per-message idempotency plus restart persistence, P30 hydration filtering and order). Read only `.kiro/spec-slices/14.1.md` and `14.2.md`. No pause. Did not run it. |
| 3 | checks-and-lock | Locked, `hook pre` attempt 1. |
| 4 | builder #1 | Built the ledger, then **paused (warning)**: "the locked harness cannot pass as written". Defect 1: all three tests take pytest's function-scoped `tmp_path` inside `@given`, so Hypothesis raises `FailedHealthCheck` before any ledger code runs. Defect 2: with that check suppressed (a throwaway plugin in `/tmp`), P28 and P29 pass but P30 fails, because every example reuses one database. It also listed parts of 14.2 not yet done (bridge wiring, HitlGate adapters). |
| 5 | orchestrator → builder #1 | Told it: do not touch the harness, delete the `/tmp` plugin, finish the in-scope wiring with unit tests, then end with success and a `HARNESS DEFECT:` summary. It did: ledger, `wiring.py`, `connect_hooks` in the bridge, `defer` / `decline_or_create` / `resolve` adapters. Unit suite 1011 passed, mypy clean. |
| 6 | gate | FAILED, "locked harness failed", 3 failing oracles. `consecutive_failures` 1. |
| 7 | user decision | Option A: keep the designed path to the Arbiter, but tell Builders 2 and 3 to make no changes. |
| 8 | builder #2 | Started before the orchestrator could message it. It found the same defect and **ended with `send_message` severity error**. A step error fails the run, so **the whole workflow failed**: no gate for attempt 2, Arbiter and Vanilla never ran. |
| 9 | orchestrator | Ran `capme_step.py pre` then `post` twice by hand (deterministic, no LLM). Attempts 3 and 4 FAILED; the hook printed "third consecutive FAILED: status ARBITRATING". |
| 10 | arbiter (single step) | TEST_UPDATED. Confirmed both claims; added that the shared database also made **P29 pass vacuously**. Implementation matches Req 14 and component 13; no spec change. Changes: a per-example `TemporaryDirectory` (`_fresh_db_path()`), `tmp_path` parameters removed, connections closed in `finally`, assertions moved unchanged into `_check_property_28/29/30`. By its report: no assertion, strategy or setting changed, no health check suppressed. Created `.kiro/specs/capme-engine/DISPUTE_RESOLUTION.md` (49 lines). No shell, so did not run the tests. |
| 11 | orchestrator | `verify_hashes` showed `modified` (expected). Re-locked with `hashes.lock_harness` (stand-in for `record_arbiter_resolution`, see F2). Harness: 3 passed. Set 14.1 `[x]`. Adapter `pre` + `post`: attempt 5 **PASSED**. |
| 12 | vanilla (single step) | 82 tests, all passed. Reported slice use (required line in the brief) and four spec gaps (T14.6). |
| 13 | orchestrator | Full `pytest tests` failed collection (F7). Renamed one unit test file; 1277 passed. Ticked 14.3. |

## T14.4 Slicer use

| Agent | Reported reading |
|---|---|
| Verifier | `.kiro/spec-slices/14.1.md`, `14.2.md` only |
| Builder | `scripts/spec_slice.py 14.2` once; no other spec sections. Code read: `bridge/journal.py`, `memory/sqlite.py`, the L3 migration, `hitl/gate.py`, `jev/callsites.py` |
| Arbiter | Given `.kiro/spec-slices/14.1.md` and `14.2.md` in the brief; its report did not list reads |
| Vanilla | `.kiro/spec-slices/14.3.md`, plus one ranged read of `requirements.md` Requirement 14 acceptance criteria (lines 379–397) |

Making the slice line a required part of the final message worked: the task 13 Vanilla agent skipped it, the task 14 one did not. All are self-reports.

## T14.5 Findings

| # | Finding | Effect | Status |
|---|---|---|---|
| F1 | **Harness defect, caught by the Builder.** `tmp_path` under `@given` and a database shared across examples. | The harness could not pass for any implementation, and P29 would have passed vacuously had the health check been suppressed. | Fixed by the Arbiter (TEST_UPDATED). The Verifier never runs its own harness, so this class of defect is only seen at the first Builder attempt. |
| F2 | **`record_arbiter_resolution` is not implemented.** The Arbiter profile allows only that one MCP tool, but the server provides `lock_harness`, `run_locked_harness`, `run_mutation_gate` and `log_oracle_event`. | The Arbiter cannot record its decision or re-lock. The orchestrator re-locked by calling `hashes.lock_harness` directly. | Open; needs a `verification-layer` task. |
| F3 | **A Builder that reports "impossible" fails the whole run.** Builder #2 signalled `error`. In a workflow, a step error ends the run. The recipe's path to the Arbiter needs three gate FAILED results, so a Builder must end with success even when it cannot pass. | The designed Builder → gate → Arbiter path broke at attempt 2. | Open. Options: tell the Builder prompt to always end with success and put the failure in the text; or add a harness-defect path that routes straight to the Arbiter. |
| F4 | **The orchestrator could not intercept Builder #2.** Watch nodes send no notifications, and the next Builder started right after the gate. | The "tell Builders 2 and 3 to make no changes" plan could not be carried out inside the run. | The two remaining failures were produced with the adapter commands instead (same effect, no LLM). |
| F5 | **Failures are not logged.** `hook post` hit a schema error writing each oracle event: `CAUGHT_BUG requires counterexample, hypothesis_examples_tried and hypothesis_shrink_steps to be non-null`. A health-check failure has no counterexample. | `verification_log.jsonl` has no event for any of the four 14.2 FAILED attempts; `gate_status.json` does have them. | Open; pipeline bug (`hook.py`, the `CAUGHT_BUG` mapping near line 419). |
| F6 | **Attempt counter skew.** The workflow's attempt 2 ran `hook pre` but no `hook post`, so attempts went 1, 2 (no result), 3, 4, 5. `consecutive_failures` stayed correct. | Cosmetic, but the attempt numbers in `verification/runs/14.2/` do not map one-to-one to gate results. | Noted. |
| F7 | **Test-file basename collision broke `pytest tests`.** The Builder named its unit test `test_continuity_ledger.py`, the same basename as the harness file. pytest's default import mode refused to collect both ("import file mismatch"). The gate only runs the harness, so it passed regardless. | The full suite errored at collection. | Orchestrator renamed `tests/unit/python/test_continuity_ledger.py` → `test_ledger_core.py`; 1277 passed. Builder prompts should say unit test basenames must not match harness basenames. |
| F8 | **Vanilla `conftest` collides with the unit `conftest` when run together.** `from conftest import new_ledger` resolves to `tests/unit/python/conftest.py` if both trees are in one pytest run. | Only affects a combined run; the vanilla suite passes alone. | Noted; run vanilla suites on their own. |
| F9 | **Single-agent launches showed "model auto".** The Arbiter and Vanilla profiles pin models, but the `agent://` launch line did not show the model used. | Which model ran is NOT YET MEASURED. | Noted. |

## T14.6 Spec gaps reported by the Vanilla agent

| Criterion | What is missing | Also cited by |
|---|---|---|
| 14.5 | Nothing creates a USER_PIN entry from PIN_FOR_DESK or a "Pin for Desk" control, or finds the latest released CSP and its awaiting proposal. A caller must pass `message_id` and `proposal_id`. | 14.1 (harness), 21.1 (KineticRenderer, voice turns) |
| 14.8 | Only the `memo_transcript()` helper. Nothing reads the `contains_pin_memo` score from a voice turn. | **only 14.2** |
| 14.9 | `supersede_by_turn()` exists, but no per-turn trigger and no Jev scorer for `pin_superseded_by_turn` (the scorer is injected). | **only 14.2** |
| 14.10, second half | No handler for the user marking an entry resolved in the Desktop_Client. | 16.8 (HITL diff modal, ledger panel) |

Reading: 14.5 and the second half of 14.10 have later tasks that cite them, so their callers can land there. 14.8 and 14.9 are cited only by 14.2. That is the same pattern as Req 12.10: the gate passed, the harness does not target those criteria, and the vanilla agent found the gap.

## T14.7 Comparison across the three trials

| | Task 12 (run 1) | Task 13 | Task 14 |
|---|---|---|---|
| Recipe run outcome | completed | completed | **failed** (F3) |
| Pauses | 1 | 0 | 1 |
| Harness defect | no | no | **yes** (F1) |
| Arbiter | not needed | not needed | **TEST_UPDATED** (single-agent launch) |
| Gate results to PASS | 1 | 1 | 5 attempts (4 FAILED or no result) |
| Builder unit tests | 6 | 0 | 2 files |
| Spec gaps after PASS | 12.10 | none reported (see T13 F6) | 14.8, 14.9 (+ two deferred to later tasks) |
| Manual orchestrator work | setup + 1 retry message | setup only | setup, 1 answer, 2 gate cycles, re-lock, 2 single-agent launches, 1 rename |

## T14.8 Open items added by task 14

- Decide on 14.8 and 14.9: a follow-up Builder run (as for 12.10), or accept and record them as deferred. Until then 14.2 and 14 stay `[ ]`.
- F2: implement `record_arbiter_resolution` (and have it re-lock), or allow the Arbiter `lock_harness`.
- F3: change the recipe so a Builder that cannot pass ends with success, or add a direct harness-defect path to the Arbiter.
- F5: fix the `CAUGHT_BUG` event mapping for failures with no counterexample.
- F7: add "unit test basenames must not match harness basenames" to the Builder prompt.
- Have the Verifier run its own harness against the zero-logic stubs, expecting failures from assertions only, not collection or health-check errors. That would have caught F1 before any Builder ran. (The Stage 0 red-state stub check, task 33.1, is meant to do this and is NOT YET RUN.)
- Cost and time per step: still NOT YET MEASURED.

## T14.9 Follow-up: Req 14.8, 14.9 and a ledger race (2026-11-10)

The user chose a follow-up run, as for 12.10, over recording the gaps as deferred.

| Run id | Label | Shape | Outcome |
|---|---|---|---|
| `wf_9a86375ed8ae95e6` | `finish-task-14-req-14.8-14.9` | Generated from a `workflowPrompt` | completed |
| `wf_4539376ffe3f739a` | `fix-task-14.2-ledger-open-race` | `agent://capme-builder`, one step | completed |

### Lessons from earlier trials written into the brief

- Models pinned in the brief (Sonnet 5.5, medium, for Builder and Vanilla). The creator kept them pinned: the plan shows `model claude-sonnet-5.5, effort medium` for both. Only the final-check step was `auto`, effort low. Fixes P6.
- "Always finish with severity success; put problems in the text." Fixes F3.
- Gate as deterministic command nodes (`capme_step.py pre` / `post`), not an agent. Fixes the run-2 shape from task 12.
- Unit test basenames must not match harness basenames. Fixes F7.
- Required "Slice used:" lines for Vanilla. Fixes F8.

Generated plan:

```
build-gate-loop   repeat, max 3, then pause; stops when .kiro/workflow-output/14.2/gate.json status=PASSED
  build           capme-builder, claude-sonnet-5.5, medium
  pre-loop        repeat max 1 → watch pre  (command)
  post-loop       repeat max 1 → watch post (command)
vanilla           capme-vanilla-baseline, claude-sonnet-5.5, medium
final-check       wf-coder, auto, low
```

### What happened

| # | Where | What happened |
|---|---|---|
| 1 | build | New `src/capme/ledger/jev.py` (91 lines): `score_pin_memo` (call site `pin_memo`, question `contains_pin_memo`) and `score_supersession` (call site `pin_superseded_by_turn`, one question per entry). Safe defaults and missing answers count as 0.0. In `ledger.py`: `create_from_voice(...)` keeps the transcript only at a memo score of 0.70 or more (14.8). `on_user_turn(turn_text, scorer=None)` is the per-turn trigger: it supersedes at 0.90 or more, 16 entries per call (14.9). New unit file `test_ledger_voice_turn.py` (106 lines). mypy clean (88 files), unit suite 1019 passed. It did not run the harness (guard denied the command, not retried). |
| 2 | pre / post | Attempt 6. Gate **PASSED** (`2026-11-10T05:44:13Z`). This is a new result, not the earlier PASSED left in `gate.json`. |
| 3 | vanilla | New `verification/vanilla/14.2/tests/test_voice_and_supersession.py` (364 lines). Suite 114 passed. Required lines present: slice `.kiro/spec-slices/14.3.md`; other reads `requirements.md` lines 376–399; also read `ledger.py`, `ledger/jev.py`, part of `jev/callsites.py` and `jev/ollama.py`. Reported no 14.8 or 14.9 gap left. |
| 4 | final-check | All 4 checks passed: `pytest tests` 1285, vanilla 114, mypy clean, gate PASSED. |
| 5 | orchestrator re-check | `pytest tests` 1285 passed and mypy clean, but **the vanilla suite failed in 4 of 6 runs**: `test_concurrent_pins_for_one_message_make_one_entry`, `sqlite3.OperationalError: database is locked`, raised from `ledger.py` `_db()` → `L3Store.open()` (migrations). |
| 6 | fix (single step) | Builder confirmed the cause. `ContinuityLedger._db()` checked `_store is None`, then awaited `L3Store.open()` with no lock, so concurrent first callers each opened their own store and ran migrations on the same file. Its new test showed all 8 concurrent first calls opening a store and failed 6 of 6 runs before the fix. Fix: `asyncio.Lock` with a re-check (`_open_lock`); public API unchanged. New `tests/unit/python/test_ledger_lazy_open_race.py` (3 tests, 10 of 10 runs passed). Unit suite 1022 passed. |
| 7 | orchestrator | Vanilla 14.2 suite run 8 times: **114 passed every time**. Adapter `pre` + `post`: attempt 7 **PASSED**. `pytest tests`: 1288 passed, 94.1 s. mypy clean (88 files). Ticked 14.2 and 14. |

### Who calls the new entry points (Builder's reading of the spec)

- 14.8: task 19.2 (`capme/voice/intent.py`, the Voice_Intent_Resolver dispatch). The design dispatch table runs `ledger.create(... USER_PIN ...)` with the memo rule for PIN_FOR_DESK, and `contains_pin_memo` arrives in the same `voice_intent` Jev batch, so 19.2 should pass the score to `create_from_voice`. Task 21.1 wires the voice pin through.
- 14.9: the design says "after each user turn". **The spec names no single owner.** The Builder assumes 19.2 for voice turns and 15.2 for typed turns call `await ledger.on_user_turn(text)`. A person must confirm before those tasks start.

### Findings

| # | Finding | Effect | Status |
|---|---|---|---|
| F10 | **A real concurrency bug passed the gate, the run's final check and the Vanilla agent's own run.** The race was timing-dependent and showed only in some runs. The locked harness has no concurrency property. | Without the orchestrator's repeated re-run, 14.2 would have been ticked with a bug against Req 14.6/14.7 (one entry per message under concurrent pins). | Fixed. Lesson: run vanilla suites several times. A single green run is weak evidence for async or SQLite code. |
| F11 | **The Vanilla suite caught a bug the hardened harness could not.** Third trial in a row where the vanilla side found something the locked harness missed (task 11: Req 11.2 deviation; task 12: Req 12.10; task 14: 14.8, 14.9 and this race). | Supports keeping the vanilla baseline as a first-class check. Not yet a measured kill-rate comparison (task 32.2). | Recorded for the report. |
| F12 | **A pre-satisfied stop condition.** The loop's stop file `.kiro/workflow-output/14.2/gate.json` already said PASSED from the earlier gate before the Builder ran. It worked here because the stop condition is checked after the iteration and `post` rewrote the file. A run whose `post` failed to write would have stopped on the stale PASSED. | Latent risk in recipe design. | Clear or rename the stop file at the start of a follow-up run. |
| F13 | "Event loop is closed" thread warnings in the unit suite (10 to 13 warnings). | Not checked whether they predate this work. | NOT YET MEASURED. |

### Task 14, final numbers

| Item | Value |
|---|---|
| Gate | PASSED, attempt 7 |
| Locked harness | 3 properties, passing |
| Unit tests for the ledger | `test_ledger_core.py`, `test_ledger_wiring.py`, `test_ledger_voice_turn.py`, `test_ledger_lazy_open_race.py` |
| Vanilla 14.2 | 114 tests, 8 of 8 runs green after the fix |
| `pytest tests` | 1288 passed |
| mypy --strict | clean, 88 files |
| Workflow runs used for task 14 | 5 (recipe, Arbiter, Vanilla, follow-up, race fix) plus 3 orchestrator gate cycles |
| Still open | 14.5 → 21.1; 14.10 desktop half → 16.8; owner of `on_user_turn` (19.2 / 15.2) to confirm; F2, F3 (recipe), F5, F12, F13 |
