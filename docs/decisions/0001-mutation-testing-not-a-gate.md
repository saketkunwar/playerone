# 0001: Mutation testing is an on-demand report, not part of the gate

Status: accepted by the user, 2026-11-09 (date as in the repo's gate records). The spec text has not been updated yet; see `docs/spec-change-proposals/mutation-gate.md`.
Details and numbers: `docs/mutation-testing.md`.

## Context

The spec made the hardened Mutation_Gate a Tier 2 pass condition: kill rate 0.85 or higher, FAILED on a tool error or zero mutants (Req 24.22, 24.23; Mutation_Gate glossary entry). The same tool is the planned yardstick for comparing the hardened harness with the vanilla suite on one diff (Req 26.9).

What we measured with the Python runner (mutmut 2.5.1):

- Task 4.2: 3 mutants, 3 killed (rate 1.0). Too small to mean anything.
- Task 6.2: first estimate 0.462 (189 of 409 mutants, 1234 s of the 1800 s limit). After a runner fix (pytest exit codes) 0.636. After the harness grew from 35 to 139 tests, a real gate run gave 0.763 with 105 survivors of about 443 mutants and took about 33 minutes. The task was WAIVED by the user for credit cost.
- Task 8.2: mutation was already report-only. The serial run timed out at 1800 s (mutmut exit 124) and produced no result. A sharded experiment (7 shards, about 510 s each) gave partial results: 0.40 of all mutants (full profile) and 0.33 (light profile).

Workflow problems around it: Kiro kills a command hook after about 60 s, so the post gate moved to a detached background worker. A cancelled agent call left orphaned mutmut processes and two stray git worktrees that had to be removed by hand. Each failed gate led to another agent round, which cost credits (amount NOT YET MEASURED).

Mutation testing found no production bug in tasks 1 to 8. It found a defect in our own runner and weaknesses in the harness.

## Options considered

1. **Keep it blocking at 0.85.** Cost: about 30 minutes or more per large module, plus repeated agent rounds to chase survivors that are mostly implementation detail (error wording, defaults, model declarations; the Builder's reading of the 6.2 survivors, not a measured share). Real tasks reached 0.763 at best. Rejected.
2. **Report-only per task, still run inside the gate for big modules.** This was the state for 8.2. It still ran for 30 minutes, timed out at 1800 s, and gave no number. Rejected.
3. **Remove it from the gate and keep an on-demand sharded report.** The gate decides on the locked harness, the tamper check and the scope check. Mutation is run when someone asks, in parallel shards, each under a wall budget, with process-group cleanup. **Chosen.**
4. **Drop mutation testing entirely.** Rejected: the hardened-versus-vanilla kill-rate comparison is a stated deliverable (Req 26.9, Req 26), and the one real use so far did expose harness weaknesses (6.2: 0.636 to 0.763 after strengthening).

## Decision

Mutation testing no longer decides PASSED or FAILED for any task, and the post gate no longer runs it. PASSED means: the locked harness passes, the harness was not tampered with, and no out-of-scope file changed. The report is produced by `python -m capme_verification.mutation_report <task_id>`.

## Consequences

- The gate is fast enough to finish in a background worker. Task 8.2 passed without a mutation number.
- No task is protected by a minimum kill rate. A weak harness can pass the gate. Harness strength is now a thing someone must choose to measure.
- The spec contradicts the implementation in Req 24.22, Req 24.23, the Mutation_Gate glossary entry, design V-3/V-4 wording, and the tasks for the TypeScript and Kotlin runners, until the proposals are applied.
- The TypeScript (StrykerJS) and Kotlin (PIT) runners, tasks 16.1 and 25.1, become optional report tools. No Tier 2 gate waits for them.
- Hardened kill rates exist for 4.2 (3 mutants), 6.2 (one run) and the 8.2 experiment (partial). Vanilla kill rates are NOT YET MEASURED (task 32.2 not done). Nothing can yet be said about hardened versus vanilla on this measure.
- The report command has not been run at full scale on a real task (NOT YET MEASURED).
- Report-only events are written with `outcome` `CAUGHT_BUG` when the rate is below 0.85, and a consumer must not read those as caught bugs.

## What would make us revisit

- A report on a small pure-logic module (for example Belnap_Verifier or Allen_Verifier) completes in a few minutes and gives a stable, interpretable rate. That would support a blocking check for such modules only.
- mutmut 3 or another tool offers per-test selection and parallelism with changed-line scoping, and a measured run time that fits a gate.
- Vanilla and hardened kill rates on the same diff (task 32.2) are available, and the Showcase_Report needs a gate-level number to be credible.
- A production bug is found by a surviving mutant, which would change the cost-benefit argument.
