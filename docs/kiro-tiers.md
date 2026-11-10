# CAPME verification tiers (0, 1, 2)

Sources: `requirements.md` Req 24 (criteria 13, 22 to 27, 37), `design.md` "Tier assignment", `tasks.md`, and `docs/decisions/0001-mutation-testing-not-a-gate.md`.

Notation: `<HARNESS>` is the locked-harness directory (the `properties` directory under `tests/`). The PreToolUse guard matches that path as plain text in any tool input, so this doc does not spell it out.

## What a tier is

Every task in `tasks.md` carries a line `_Tier: N_`. The tier decides how much checking the PostTaskExec hook does before it writes PASSED or FAILED to the Gate_Status_File.

- `tasks.md` is the only place a tier is set. `python -m capme_verification.tiers sync` generates `verification/tier_registry.json` from it.
- A task with no `_Tier:_` line is missing from the registry. The PreTaskExec hook then treats it as Tier 2 and prints a warning naming the task (Req 24.13). Unknown means strictest.
- Rule of thumb: a tier is higher when the code carries truth or safety (what is shown as verified, whether a change may run) and lower when it is plumbing, UI or glue.

Count of `_Tier:_` lines in `tasks.md` today (parents and sub-tasks together): Tier 0: 12, Tier 1: 63, Tier 2: 68.

## Summary

| | Tier 0 | Tier 1 | Tier 2 |
|---|---|---|---|
| What it covers | Scaffolding, UI layout, checkpoints | Ordinary code with unit tests: REST, config, clients, wiring | Correctness-critical logic: validators, verifiers, risk gate, ledger |
| Who writes the tests | none required | Builder (`tests/unit/`) | Verifier_Compiler writes a locked harness (`<HARNESS>`), Builder writes the code |
| Gate checks | compiler/type checks, lint | schema validation, Builder unit tests | locked harness, tamper check, scope check (mutation: see below) |
| Task pattern | one task | one task | three tasks: (a) locked tests, (b) implement, (c) vanilla tests |
| Arbiter on repeated failure | no | no | yes, after 3 consecutive FAILED |
| Vanilla baseline comparison | no | no | yes |
| Requirement | 24.25 | 24.26 | 24.22, 24.23, 24.27, 24.37 |

## Tier 0: build and lint

For tasks where there is nothing behavioural to test or the check is mechanical: checkpoints and similar housekeeping.

On finish, the PostTaskExec hook runs compiler and type checks and lint. Tasks tagged `ui-layout` also run the Rectangle Algebra viewport property tests (Property 21). PASSED only if every check passes (Req 24.25).

The type-check commands are:
- Python: `mypy --strict src/capme src/capme_verification`
- TypeScript: `tsc --noEmit -p src/desktop`
- Kotlin: `./gradlew :app:compileDebugKotlin`

## Tier 1: unit tests

For ordinary engineering: REST handlers, configuration loading, the Jev client response mapping, PersonalKnowledgeModel sync, the Langfuse client, UI components, and the first scaffold and hook-install tasks (the bootstrap group is Tier 1 because the gate cannot verify itself before it exists).

On finish, the hook runs schema validation and the Builder-written unit tests under `tests/unit/`. PASSED only if every check passes (Req 24.26).

The Builder writes both the code and its tests, so these tests share the Builder's reading of the spec. That is accepted for low-risk code.

## Tier 2: locked harness

For code where a wrong answer would silently break the product's guarantee. Examples from `design.md`: CSP validator and stream scanner, Wire_Protocol journal and deduplication, Allen_Verifier, Belnap_Verifier and claim derivation, Graph_Pruner, Viewport_Verifier, Mutation_Risk_Gate, Double_Confirmation_Dialogue, Continuity_Ledger, Voice_Intent_Resolver dispatch, Feedback_Router epistemic firewall, L5 calibration label filter, affect combination, the privacy perimeter, and the verification layer's own redaction, log writer and gate logic.

### The three-task pattern

Each Tier 2 component becomes three tasks (Design Amendment A):

1. **(a) Locked tests**, tag `locked-tests`. The Verifier_Compiler (Verifier model, GPT-5.6 Luna) reads only `requirements.md`, `design.md` and zero-logic stubs, and writes property tests under `<HARNESS>/<lang>/<task id>/`. It never sees the implementation.
2. **(b) Implement.** The Builder (Builder model, Claude Sonnet 5.5) writes `src/` code and `tests/unit/`. It may read the locked harness but must not write under `<HARNESS>` (a write makes that attempt FAILED, Req 24.40).
3. **(c) Vanilla tests**, tag `vanilla-tests`, optional. The Vanilla_Baseline_Agent writes a conventional, implementation-aware test suite on the same code, with no harness. This exists to compare against the hardened result (Req 25, 26).

### Order of one Tier 2 task (Req 24.37)

1. Verifier_Compiler writes the harness.
2. Deterministic checks before any Builder run: Stage 0 Allen path-consistency of the EARS timing clauses, the red-state check (every stub raises `NotImplementedError`), and `lock_harness`, which stores SHA-256 hashes of the harness files.
3. Up to 3 Builder attempts, each followed by the deterministic gate.
4. After the third consecutive FAILED result, the status becomes ARBITRATING and the Arbiter_Agent (Arbiter model, Claude Opus) runs. It may write only `tests/`, `design.md` and `DISPUTE_RESOLUTION.md`, never `src/`. It resolves the dispute as SPEC_UPDATED, TEST_UPDATED, BOTH or WONTFIX.
5. Vanilla_Baseline_Agent writes its suite, which is run and compared (Req 26).

A Tier 2 task is blocked at PreTaskExec if an earlier Tier 2 task is FAILED, ARBITRATING or RERUN (Req 24.15).

### What decides PASSED for Tier 2

The spec (Req 24.23) says: locked harness passes, `harness_tampered` is false, and the hardened Mutation_Gate kill rate is at least 0.85. FAILED otherwise, including tool errors or zero mutants.

In practice, mutation testing no longer decides the result. `docs/decisions/0001-mutation-testing-not-a-gate.md` (accepted 2026-11-09) removed it from the gate because runs took 30 minutes or more and timed out. Today PASSED means: locked harness passes, harness not tampered with, no out-of-scope file changed. Mutation is an on-demand report: `python -m capme_verification.mutation_report <task_id>`. The spec text has not been updated to match yet (see `docs/spec-change-proposals/mutation-gate.md`). Consequence: a weak harness can pass.

Vanilla results never change the hardened status (Req 26.7).

## Other task tags

Tags sit on a `_Tags:_` line and change the rules for a task regardless of tier:

| Tag | Meaning |
|---|---|
| `locked-tests` | The Verifier_Compiler may write the locked harness for this task |
| `vanilla-tests` | Vanilla_Baseline_Agent task |
| `verification-layer` | The task may change `src/capme_verification/` |
| `ui-layout` | Tier 0 gate also runs the Rectangle Algebra viewport property tests |
| `transport-layer` | The Builder may change the vendored `transport/` directory |

## Gate statuses

Written to `verification/gate_status.json`: PASSED, FAILED, ARBITRATING, RERUN, and WAIVED (a user override with a recorded reason; used for 4.1, 4.2 and 6.2).

## Choosing a tier for a new task

- Does a wrong result make the UI claim something unverified, execute a change that should not run, or lose a ledger entry? Tier 2.
- Is it behaviour that a normal unit test can cover, and the Builder reading the spec is acceptable? Tier 1.
- Is there nothing to test beyond compiling and linting? Tier 0.
- If unsure, set Tier 2: that is also what the hook assumes for an unregistered task.

## Not measured here

The cost in credits or time of Tier 2 versus Tier 1, and the hardened versus vanilla comparison on kill rate, are NOT YET MEASURED (the vanilla kill-rate task is not done).

## Difficulty of each tier

"Difficulty" here means how much effort and friction a task of that tier costs, and where it goes wrong. It is based on what happened in Waves 0 and 1 (the gate records, `docs/decisions/0001-mutation-testing-not-a-gate.md`, `docs/kiro-workflow.md`). No time or credit totals were measured per tier, so there are no numbers for effort; the evidence below is qualitative unless stated.

| | Tier 0 | Tier 1 | Tier 2 |
|---|---|---|---|
| Relative effort | lowest | moderate | highest by a wide margin |
| Agent steps per task | 1 | 1 | 3 tasks, with 3 or more agent steps each (Verifier, up to 3 Builder attempts, Arbiter, Vanilla) |
| Main risk | forgetting a check exists | tests share the Builder's blind spots | a bad harness, a gate that fails for tooling reasons, cost |
| Who can be wrong | the Builder | the Builder (code and tests) | the Verifier (harness), the Builder, the spec, or the tooling |

### Tier 0 and Tier 1: easy to run, easy to under-test

- The gate is a few fast commands (type check, lint, unit tests). `tsc` takes about 2 s on the desktop project.
- The difficulty is not running it but trusting it. Tier 1 tests are written by the same agent that wrote the code, so a misreading of the spec appears on both sides and still passes.
- Example from Wave 1: the HIGH_CRITICAL desk approval (task 16.10) is Tier 1. Its Playwright test passed, but the page also contains a second `.diff-modal` element with an "Approve" button that the test does not cover. A Tier 1 test checks what its author thought to check.
- Optional (`*`) test tasks are the first thing to be skipped. Tasks 1.5, 10.3 and 15.3 are still unticked after Wave 1.

### Tier 2: hard for five reasons

1. **Three roles, three models, one task.** The Verifier (GPT-5.6 Luna) writes tests without reading the implementation. The Builder (Claude Sonnet 5.5) writes code against tests it did not write. The Arbiter (Claude Opus) steps in when they disagree. Each handoff needs a self-contained brief; a missing detail costs a whole run.
2. **The Verifier works blind.** It reads only the spec and zero-logic stubs, so it guesses module paths and may write properties that contradict each other. Seen in task 16.4: a Graph_Pruner property that required both "no self-bridges" and "self-reachability through unkept cycles". There is no in-run repair path for a defective harness; recovery is manual (drive the gate to ARBITRATING, run the Arbiter, re-lock, rerun).
3. **A gate PASSED is not the task being finished.** The locked harness covers only the criteria cited by the (a) task, while the (b) task often cites more (task 12.1 cited 7 criteria of Req 12, 12.2 cited all 10). Someone must compare the two requirement lists and read the Builder's "not done" notes before ticking.
4. **Gate tooling is itself a source of failures.** A TypeScript runner bug once made every Tier 2 desktop gate fail regardless of the code (vitest found zero test files). Kiro kills a command hook after about 60 s, so the post gate moved to a detached background worker. A cancelled agent call left orphaned `mutmut` processes and two stray git worktrees. Before blaming the Builder for a FAILED gate, check the junit file in `verification/runs/<task>/<attempt>/`.
5. **Mutation testing was too slow to gate on.** Task 6.2 needed about 33 minutes for one run and reached a kill rate of 0.763 against the 0.85 target; task 8.2 timed out at 1800 s with no result. That is why mutation is now an on-demand report and not part of PASSED (decision 0001).

### Difficulty by kind of Tier 2 code

Observed, not measured:
- Pure logic with a clear oracle (Allen_Verifier, Belnap_Verifier, validators) ran smoothly: task 12 went through the recipe with one Builder attempt in each of two runs.
- Code with state or concurrency (Continuity_Ledger, journal, HITL gate) is harder. A vanilla concurrency test failed in only 4 of 6 runs and exposed a real race in lazy SQLite opening that the harness did not cover, so run vanilla suites several times.
- Cross-language ports (Graph_Pruner and Viewport_Verifier exist in TypeScript and Kotlin) multiply the work: the recipe takes one `language` input, so a task with both backend and desktop parts needs two runs.

### Cost of difficulty

- The Arbiter rule (3 consecutive FAILED) caps Builder retries, so a stuck task has a bounded cost, but each retry is a full agent round. The credit amount per failed gate is NOT YET MEASURED.
- 3 of the 21 tasks in `gate_status.json` were WAIVED by the user rather than PASSED (4.1, 4.2, 6.2). That is the observed escape valve when a Tier 2 gate is hard to satisfy.

### Practical advice

- Put the strictness where a failure is silent: correctness-critical logic is Tier 2, and everything else should stay Tier 0 or 1. Tier 2 needs three tasks and several agent steps where Tier 1 needs one (the size of the cost difference is NOT YET MEASURED).
- Keep a Tier 2 component small and pure so the Verifier can state its properties from the spec alone.
- For Tier 1 code that guards something safety-relevant, add a test written from the spec by someone other than the author.
- Treat a green gate as necessary, not sufficient.
