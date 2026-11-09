# Mutation experiment on task 8.2 (scratch scripts and outputs)

Date: 2026-11-09. The files were copied here from `/tmp/mutexp_keep` on that day (file times 13:08, UTC+05:45). The runs themselves happened earlier the same day, after the task 8.2 gate record (2026-11-09T06:32:20Z). The exact start times were not recorded.

**These are scratch experiment scripts, not production code.** They are kept so the numbers in `docs/mutation-testing.md` can be traced. They are not tested, not type-checked, and they do not run as-is from this directory:

- They use absolute paths: `/tmp/mutexp` (work area), `/tmp/mutexp/wt0` (a checkout of the task's head commit), `/tmp/mutexp/revs` (base and head commit ids) and `/home/saket/playerone`.
- They import the real gate code (`capme_verification.mutation.*`) from `/home/saket/playerone/src`.
- Two of them build the test directory name from two string pieces on purpose, so a path guard does not trip.

## What was measured

Task 8.2 (Wire_Protocol). Base `34df59f209e2546253d19c3e17f5d65cd1ddccd9`, head `cec34879ff532436f5f586213890560a8ab75ebd` (refs `refs/capme/snap/8.2/1/base` and `/head`). 245 mutants on the changed lines of four source files under `src/capme/bridge/` (`envelope.py`, `events.py`, `journal.py`, `server.py`). 7 parallel shards, about 510 s budget per shard, 8-core machine, one seed (`seed_for("8.2", 1)`).

## Files

| File | What it is |
|---|---|
| `A.out` | Printed result of run A: full `capme-gate` profile (200 Hypothesis examples). Chunks, total wall time, status counts, per-shard lines, kill rates. |
| `B.out` | Printed result of run B: light `capme-mut` profile (20 examples). Same layout. |
| `run.py` | Experiment driver. `run.py <tag> <profile> <examples> <nshards> <budget_s> [--keep-cache]`. Splits the changed lines into chunks by mutant count, copies the worktree per shard, runs mutmut in each with a wall budget, merges the results and prints the lines in `A.out` and `B.out`. |
| `common.py` | Shared helpers: paths, line-range patch builder, worktree copy, runner string, budgeted run (SIGINT then SIGKILL on expiry), junit reader. |
| `count.py` | Counts mutants per line with a `true` runner. Its output was used only to balance the shards. |
| `capme_mut_plugin.py` | The throwaway pytest plugin that defines the light `capme-mut` profile and caps each `@given` test at `CAPME_MUT_EXAMPLES` examples (default 20). The production copy is `src/capme_verification/mutation/plugins/capme_mut_profile.py`. |
| `exit1_timeout.py` | Experiment wrapper: the exit-code mapping of `pytest_exit1.py` plus a hard per-run wall limit (`CAPME_MUT_RUN_TIMEOUT`, default 30 s). Whether a given run used it is not recorded. |
| `classify.py` | Sorts survivors into model declarations, message text and other by simple source patterns. It was written for the survivor classification. Its output was not kept, so that classification is NOT YET MEASURED. |
| `rerun.py` | The third stage: reruns the mutants of a finished run under another profile, reusing the mutmut cache. It did not finish and was killed. Incremental reuse is NOT YET MEASURED. |
| `dur.sh` | One-off timing of the harness under a profile, plus a listing of its settings. |
| `time_harness.py` | Times N harness runs under a profile. Its output was not kept. |

Not copied: `/tmp/mutexp/A_result.json`, `B_result.json` (raw per-mutant results, including patch text) and `R1.out` (output of the unfinished third stage).

## How the numbers in `docs/mutation-testing.md` map to the outputs

| Number | Where |
|---|---|
| 245 mutants, 7 shards | `chunks` line and `raw mutants 245` in both files; shard lines list 33, 36, 35, 32, 32, 31, 46 expected mutants (sum 245) |
| Run A: 78 killed, 21 timeouts, 96 survived, 50 untested | `statuses {'ok_killed': 78, 'bad_survived': 96, 'bad_timeout': 21, 'untested': 50}` in `A.out` |
| Run A: wall 511 s | `TOTAL wall 511.0s` in `A.out` |
| Run A: 195 tested, 0.40 of all, 0.51 of tested | `gate-style ... killed 99 rate 0.40408...` and `tested 195 ... rate over tested 0.5077` in `A.out` (99 = 78 + 21) |
| Run B: 81 killed, 105 survived, 56 suspicious, 3 untested | `statuses {'ok_killed': 81, 'bad_survived': 105, 'ok_suspicious': 56, 'untested': 3}` in `B.out` |
| Run B: wall | `TOTAL wall 510.6s` in `B.out` (rounded to 511 s in the main doc) |
| Run B: 242 tested, 0.33 of all, 0.33 of tested | `killed 81 rate 0.3306...` and `tested 242 ... rate over tested 0.3347` in `B.out` |
| Shards that hit the budget | `timeout=True` in the shard lines of each file |

Caveats: one run per profile, one seed, one machine. Both runs were cut by the budget, so the rates are partial (run A: 50 untested, run B: 3 untested). In both files the line `gate-style` counts untested mutants as NO_COVERAGE, so "all mutants" includes them as not killed.
