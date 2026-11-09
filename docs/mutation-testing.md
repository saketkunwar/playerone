# Mutation testing in CAPME: purpose, history, results, decision

Date written: 2026-11-09 (the repo's gate records for tasks 6.2 and 8.2 carry this date). Status: documentation only. No spec file was edited. Anything not measured is written as NOT YET MEASURED.

This file is meant to be enough for someone to write a report without asking us anything. Section 8 lists which claims the evidence supports and which it does not. Spec changes that follow from the decision are proposed, not applied, in `docs/spec-change-proposals/mutation-gate.md`. The decision record is `docs/decisions/0001-mutation-testing-not-a-gate.md`. The experiment scripts and outputs are in `docs/mutation-experiment/`.

Sources used: `requirements.md` (Req 24.5, 24.22, 24.23, 26.9, Mutation_Gate glossary entry), `design.md` (V-3, V-4, "Mutation_Gate"), `verification/gate_status.json`, `verification/log/verification_log.jsonl`, `verification/pipeline.toml`, `src/capme_verification/mutation/`, `src/capme_verification/mutation_report.py`, `src/capme_verification/hook.py`, and session notes from the user for the numbers marked "session notes" below.

---

## 1. Why mutation testing is in the project

### 1.1 What it measures

Mutation testing measures how strong a test suite is. It does not measure whether the code is correct.

A tool makes one small deliberate change to the source (for example `==` to `!=`, `True` to `False`, a string replaced by another string). That changed copy is a *mutant*. The tool runs the test suite against the mutant.

- If a test fails, the mutant is **killed**. The suite noticed the change.
- If every test passes, the mutant **survives**. The suite did not notice a change in behaviour, or the change did not alter behaviour that the suite checks.

The **kill rate** is killed mutants divided by mutants counted. A low rate says the suite is weak at the places where mutants survive. It does not say the code is wrong there. Some surviving mutants are equivalent to the original code (no observable difference), so a rate of 1.0 is not always reachable.

### 1.2 Why this project cares

- Hardened verification, compared against a vanilla baseline, is a first-class deliverable (Requirements 24 to 26). A separate Verifier model writes a property-based harness from the spec and stubs only, the harness is hash-locked, and a Builder model writes the implementation. A Vanilla_Baseline_Agent writes a conventional suite for the same code.
- The kill rate was chosen as the yardstick for comparing the two suites on the same diff. Req 26.9: "THE Verification_MCP SHALL run the Mutation_Gate with the vanilla test suite on the same diff as the hardened Mutation_Gate run and record `vanilla_mutation_kill_rate` alongside the hardened kill rate."
- The spec made it a pass condition for Tier 2 tasks:
  - Req 24.22: the PostTaskExec_Hook runs `run_locked_harness` and `run_mutation_gate` (hardened suite) in that order, each regardless of the other's result.
  - Req 24.23: PASSED only if the locked harness passes, `harness_tampered` is false, and the hardened kill rate is 0.85 or higher. FAILED otherwise, including a tool error and a run that generates zero mutants.
  - Glossary: "**Mutation_Gate**: Diff-scoped AST mutation testing. Tier 2 requires the locked harness to kill at least 85% of the mutants of changed lines."
  - Req 24.5: the `run_mutation_gate` MCP tool takes `task_id`, base and head commits and the suite (hardened or vanilla), and returns `mutation_kill_rate`, `surviving_mutants` and `passed`.

### 1.3 Design decisions that shape the implementation

| ID | Decision (design.md) | Effect |
|---|---|---|
| V-3 | Mutation runs always happen in a temporary git worktree of `head`, never in the user's working tree. | mutmut, Stryker and PIT modify sources. A crash must not leave a mutant in `src/`. |
| V-4 | Tool-reported mutants are post-filtered to changed lines of `base..head` in one normaliser. | Same diff scope in all three languages and both arms (hardened, vanilla). |
| "Mutation_Gate" section | `killed = KILLED or TIMEOUT`; total counts `KILLED, TIMEOUT, SURVIVED, NO_COVERAGE`; `passed = total > 0 and rate >= threshold`. mutmut `survived` and `suspicious` map to SURVIVED. | Defines the kill rate as implemented in `mutation/normalize.py`. |

---

## 2. How it was built

### 2.1 Python runner (built, task 2.5)

Tool: mutmut **2.5.1** (pinned as `mutmut==2.5.1` in `src/pyproject.toml`). design.md pins 2.5.x "because 3.x removed patch-file scoping".

Parts, all under `src/capme_verification/mutation/` unless noted:

| File | Role |
|---|---|
| `python_mutmut.py` | Builds the mutmut commands, creates the temporary worktree of `head` (V-3), reads `mutmut junitxml`. `run_python_mutation` is the single-process runner the old gate used (default timeout `DEFAULT_TIMEOUT_S = 1800`). |
| patch-file scoping | `mutmut run --use-patch-file <patch> --paths-to-mutate <changed files>`. mutmut mutates only lines the patch adds. |
| `normalize.py` | The shared normaliser (V-4). Maps tool statuses to shared statuses, drops skipped and invalid mutants, filters to changed lines, computes the rate. |
| `pytest_exit1.py` | Wrapper around `python -m pytest` that maps every failure exit code to 1 (see section 3, task 6.2). |
| `sharding.py`, `group_runner.py`, `plugins/capme_mut_profile.py` | Added later for the on-demand report: line-balanced shards, process-group kill, optional light Hypothesis profile. |
| `src/capme_verification/mutation_report.py` | The on-demand report command (section 6). |

mutmut status mapping used by the normaliser (`STATUS_MAP`): `ok_killed` to KILLED, `bad_timeout` to TIMEOUT, `bad_survived` and `ok_suspicious` to SURVIVED, `untested` to NO_COVERAGE, `skipped` excluded. KILLED and TIMEOUT count as killed.

### 2.2 TypeScript and Kotlin runners (specified, never built)

design.md specifies StrykerJS (vitest runner) for TypeScript and PIT (`pl.droidsonroids.pitest`) for Kotlin. Tasks 16.1 (`ts_stryker.py`) and 25.1 (`kotlin_pit.py`) are unchecked in `tasks.md`. No code exists for either. No TypeScript or Kotlin mutation result exists.

### 2.3 No model calls

The Verification_MCP and the hooks make no LLM calls (`AGENTS.md`, Req 24.34). The mutation run therefore costs wall-clock time and CPU, not model credits. The credit cost in this history came from the agent sessions around it (Builder and Verifier steps rerun while chasing the kill rate), not from the mutation tool.

---

## 3. What happened, in order

All numbers below come from the sources named next to them. "Session notes" means figures given by the user for this documentation task that are not stored in a repo file.

### Task 4.2, bootstrap pipeline

- The gate generated 3 mutants and killed 3. Kill rate 1.0.
- Sources: session notes; `verification/log/verification_log.jsonl` (MUTATION_GATE event, 2026-11-08T09:59:28Z, `mutation_kill_rate` 1.0); `gate_status.json` (task 4.2 WAIVED).
- Three mutants is too small to say anything about harness strength.
- Task 4.2 was WAIVED by the user. The recorded reasons are out-of-scope files written by unit tests, not mutation (gate record text in `gate_status.json`).

### Task 6.2, CSP models, validator, stream scanner

First estimate, by the Builder (session notes):

| Measure | Value |
|---|---|
| Mutants | 409 |
| Killed | 189 |
| Kill rate | 0.462 (189 / 409) |
| Time | 1234 s of the 1800 s limit |

**Runner defect found.** mutmut 2.5.1 treats any pytest exit code other than 1 as "tests passed" (installed source, `mutmut/__main__.py` line 866: `return returncode != 1`). A mutant that breaks an import makes pytest stop at collection with exit code 2. mutmut recorded such mutants as survivors although the harness had failed on them. Of 209 survivors, 71 were of that kind (session notes). Counting them as kills gives 0.636 ((189 + 71) / 409 = 0.6357).

**Fix.** `src/capme_verification/mutation/pytest_exit1.py` maps pytest failure exit codes to 1. Exit code 5 ("no tests collected") passes through unchanged and is not a kill. The wrapper also sets `PR_SET_PDEATHSIG` on the pytest child on Linux so it dies if mutmut kills the wrapper on a timeout.

**Harness strengthened.** Using a gap list written at the level of spec behaviour (no implementation detail), the harness grew from 35 to 139 tests and from 815 to about 1528 lines (session notes).

**Real gate run, by hand, afterwards** (`gate_status.json`, `verification_log.jsonl`, session notes):

| Measure | Value | Source |
|---|---|---|
| Kill rate | 0.763 (0.76297968397) | log event 2026-11-09T04:35:00Z; gate record |
| Mutants | about 443 | session notes; 338 / 443 = 0.76298, which matches the logged rate |
| Survivors | 105 | gate record text |
| Wall time | about 33 minutes (09:52 to 10:25 local, 2026-11-09) | session notes |
| Locked harness | 139 / 139 passing | gate record text |
| `mypy --strict` | clean | gate record text |

Survivors by file (session notes): `stream_scanner` 44, `validator` 31, `models` 19, `headline` 5, `errors` 4, `earcon_rule` 1, `sources` 1. These sum to 105.

Task 6.2 was WAIVED by the user for credit cost, with the evidence in the gate record: "waived by user decision (credit cost): locked harness 139/139 PASSED, mypy --strict clean, mutation kill rate 0.763 (105 of ~443 mutants survived) vs 0.85 threshold. Manual gate run; the Kiro post hook was killed at ~60s."

The "killed at ~60 s" part is a second workflow problem: Kiro kills a command hook after about 60 s (`hook.py` docstring), so the post gate was moved into a detached background worker (`post` returns in seconds and starts `post-worker`). The 6.2 gate therefore had to be run by hand.

### Tasks 7.1 and 7.2

Tier 1. No mutation testing was run.

### Task 8.2, Wire_Protocol (mutation already set to report-only)

- The background gate's serial mutmut run hit its 1800 s limit (mutmut exit 124) and produced no result.
- The task was recorded PASSED because mutation was non-blocking. The gate record reads: "mutation REPORT_ONLY: run_mutation_gate error: mutmut run exited with code 124: timed out after 1800s (not blocking)" (`gate_status.json`, 2026-11-09T06:32:20Z).
- **No kill rate was logged for the real gate run of 8.2.**

### Experiment on task 8.2 (measurement only)

Scripts and outputs: `docs/mutation-experiment/` (see its README). Base `34df59f2…`, head `cec34879…` (refs `refs/capme/snap/8.2/1/base` and `/head`). Machine: 8 cores (`nproc` = 8 when checked on 2026-11-09). 245 mutants, 7 parallel shards, about 510 s budget per shard. Single seed (`seed_for("8.2", 1)`). One run per profile.

| | Run A (`A.out`) | Run B (`B.out`) |
|---|---|---|
| Hypothesis profile | `capme-gate` (full, 200 examples) | `capme-mut` (light, 20 examples) |
| Mutants total | 245 | 245 |
| Tested | 195 | 242 |
| Killed (`ok_killed`) | 78 | 81 |
| Timeouts (`bad_timeout`, counted as killed) | 21 | 0 |
| Survived (`bad_survived`) | 96 | 105 |
| `ok_suspicious` | 0 | 56 |
| Untested (shard hit budget) | 50 | 3 |
| Kill rate, all mutants | 0.40 (99 / 245 = 0.4041) | 0.33 (81 / 245 = 0.3306) |
| Kill rate, tested only | 0.51 (99 / 195 = 0.5077) | 0.33 (81 / 242 = 0.3347) |
| Wall time | 511 s | 511 s (510.6 s in `B.out`) |

Reading the table:

- Run A counts 78 `ok_killed` plus 21 `bad_timeout` as 99 killed, as the project's normaliser does.
- In run B the 56 `ok_suspicious` mutants are not counted as killed (same effect as the design's mapping, which maps them to SURVIVED). mutmut's legend describes the status as "Tests took a long time, but not long enough to be fatal."
- The light profile did not kill more than the full profile. It tested more mutants (242 against 195) in the same wall time, but its rate is lower.
- Shard detail is in `A.out` and `B.out`. In run A, five of seven shards hit the budget (one ended with exit code 0 after the stop, four with -9). In run B, two shards hit the budget (one with exit code 0, one with -9).

A third stage, an incremental rerun that keeps the mutmut cache, did not finish and was killed. **Incremental reuse is NOT YET MEASURED.**

**Orphaned processes.** The cancelled experiment left orphaned mutmut processes and two stray git worktrees. They were killed and removed by hand. This led to the process-group cleanup in the new report command (`group_runner.py`).

**Survivor classification for 8.2** (model declarations vs message text vs other) is **NOT YET MEASURED**. `classify.py` was written for it, but its output was not kept, and no count is claimed here.

### Vanilla suites

Vanilla-suite mutation kill rates (Req 26) are **NOT YET MEASURED**. Task 32.2 (`run_vanilla_baseline` and the vanilla Mutation_Gate run) is not done. Hardened kill rates exist only for 4.2 (3 mutants), 6.2 (one run, 0.763) and the 8.2 experiment (partial, two runs, above).

---

## 4. Findings and interpretation

Findings 1 to 4 below are interpretation, except where a number is quoted from section 3.

1. **Cost.** Serial mutmut runs are too slow for a blocking gate. 6.2 took about 33 minutes for about 443 mutants. 8.2 did not finish 245 mutants in 1800 s. Session notes put one harness run at 5 to 8 s per surviving mutant (the output of `time_harness.py` was not kept, so treat this as approximate). Splitting 8.2 into 7 parallel shards brought one pass to about 8.5 minutes, and that pass still did not finish in run A (50 untested). Interpretation: for a harness with 200-example Hypothesis tests, the tool is practical as an occasional report, not as a step in every attempt.

2. **What survives.** Interpretation, from the Builder's reading of the 6.2 survivors, not a measured percentage: many survivors are implementation detail that a harness written only from the spec cannot kill without asserting behaviour the spec does not state. Examples seen: exact error wording, default values, internal state, and pydantic model declarations (`ConfigDict(...)` replaced by `None`, `None` replaced by `""`, `False` replaced by `True` on defaults). Forcing those to die would mean writing tests for unspecified behaviour. The share of such survivors is NOT YET MEASURED for 6.2 and 8.2.

3. **Some of the gap was real.** The 6.2 rate went 0.462, then 0.636 (tool defect fixed), then 0.763 (stronger harness). The step from 0.636 to 0.763 happened after the harness grew from 35 to 139 tests. Interpretation: part of the gap was real harness weakness that the survivors made visible. That is a genuine benefit of the tool. The two changes were made one after the other, and nothing was run to separate the effect of any single added test.

4. **No production bug found.** Mutation testing did not find any bug in production code during tasks 1 to 8. It found a defect in our own tooling (the exit-code handling) and weaknesses in the harness. This should be stated as it is.

5. **Credit cost.** The user reports the credit cost of chasing the kill rate was high. The number of agent rounds and the credits spent are **NOT YET MEASURED**.

---

## 5. The decision

On 2026-11-09 the user decided that mutation testing no longer decides PASSED or FAILED for any task, and that the post gate no longer runs it. It stays as an on-demand report: `python -m capme_verification.mutation_report <task_id>`.

The date is the one in the repo's gate records (the 6.2 waiver and the 8.2 record are both dated 2026-11-09). The decision itself has no timestamp in the repo files I read.

What the gate now requires (`hook.py` module docstring): PASSED means the locked harness passed, the harness was not tampered with, and no out-of-scope file was touched. `verification/pipeline.toml` says: "Mutation testing is NOT part of the PASSED/FAILED gate (user decision, after measuring 6.2 and 8.2)."

**This deviates from the spec.** Req 24.22 still says the hook runs `run_mutation_gate`. Req 24.23 still requires a kill rate of 0.85 or higher, and FAILED on zero mutants. The Mutation_Gate glossary entry still says Tier 2 requires 85%. design.md (hook flow, "Mutation_Gate", error table, "Mutation testing" summary) and tasks.md (the note at line 862 about tasks 16.1 and 25.1) still describe a blocking gate. **The spec text has not been updated.** Proposed wording is in `docs/spec-change-proposals/mutation-gate.md`. The `mutation_threshold = 0.85` key in `pipeline.toml` remains and is now used only to label a report as meeting or missing 0.85.

---

## 6. How to run the report

### 6.1 Command

From the repo root:

```
python -m capme_verification.mutation_report <task_id>
```

Use the project's virtual environment (`.venv/bin/python`) so mutmut 2.5.1 and the project packages are found.

### 6.2 Options

| Option | Meaning | Default |
|---|---|---|
| `--suite hardened\|vanilla` | Which suite runs against the mutants. `vanilla` uses `verification/vanilla/<task_id>/tests`. | `hardened` |
| `--base`, `--head` | Commits of the diff to mutate. | newest `refs/capme/snap/<task>/<n>/base` and `/head` pair |
| `--shards N` | Parallel shards. | `mutation_shards` in `pipeline.toml`, else `min(7, cpus - 1)` |
| `--budget-s S` | Wall-clock budget per shard, in seconds. | `mutation_shard_budget_s` in `pipeline.toml`, else 480 |
| `--profile capme-gate\|capme-mut` | Hypothesis profile of the hardened suite. `capme-mut` caps every test at a small example count. | `capme-gate` |
| `--examples N` | Example cap for `capme-mut`. | 20 (plugin default) |
| `--no-log` | Do not append a Verification_Log event. Also skips the need for the `VERIFICATION_*` variables. | log is written |

### 6.3 What it does

1. Checks `head` out in a temporary worktree (V-3) and finds the changed Python lines under `src/` (V-4).
2. Counts mutants per changed line with a `true` runner.
3. Splits the lines over the shards, balanced by mutant count. A line is never split.
4. Copies the worktree once per shard (mutmut edits files in place) and runs mutmut in each, in its own process group, under the budget.
5. Merges what finished. Mutants a shard did not reach count as untested.

### 6.4 Output

- `verification/mutation_reports/<task>/<UTC timestamp>.json`, with totals, per-shard data, survivors by file and the list of survivors. A line `report: <path>` is printed.
- A text summary on stdout.
- Unless `--no-log` is given or nothing was tested, one Verification_Log event with `oracle_type` `MUTATION_GATE`. Its `notes` start with `mutation=REPORT_ONLY` and carry `partial`, `tested`, `shards`, `budget_s`, `suite`, `profile`, `timeouts`, `suspicious`, `untested`, `kill_rate_tested`, and the short base and head.
- The event's `outcome` is `PASSED` if the rate is at least the threshold, otherwise `CAUGHT_BUG`. A report below 0.85 therefore writes a `CAUGHT_BUG` event that is not a bug. See section 8.

### 6.5 Kill-rate convention

- killed = `ok_killed` + `bad_timeout` (a mutant that hangs the suite).
- `ok_suspicious` is reported separately and is **not** counted as killed.
- The primary rate is killed / all mutants. Untested mutants count against it.
- The rate over tested mutants is printed next to it, and the rates with timeouts not counted as killed are also printed.
- A result with untested mutants is marked PARTIAL.

### 6.6 Exit codes

| Code | Meaning |
|---|---|
| 0 | Report produced (a partial report also exits 0) |
| 1 | Nothing was tested; no log event written |
| 2 | Could not run: bad refs, no Python changes under `src/`, mutmut did not start, bad config or settings, git or OS error, or a command-line error |
| 130 | Cancelled by SIGINT, SIGTERM or SIGHUP; all mutation processes were stopped |

### 6.7 Process cleanup and its limit

Every child runs in its own process group. The group is killed when its budget ends, when the command ends, and on Ctrl-C or SIGTERM. A `kill -9` of the report process itself cannot be handled and may leave the children running (`group_runner.py` docstring). After a `kill -9`, look for leftover `mutmut` and `pytest` processes and for stray worktrees (`git worktree list`).

### 6.8 Configuration

- `verification/pipeline.toml`: `mutation_shards` (optional, at least 1) and `mutation_shard_budget_s` (default 480). The file's comment shows `mutation_shards = 7` and `mutation_shard_budget_s = 480` as optional values.
- Environment variables (names only) for logging: `VERIFICATION_PROJECT_ID`, `VERIFICATION_BUILDER_MODEL`, `VERIFICATION_VERIFIER_MODEL`, `VERIFICATION_ARBITER_MODEL`. The three model values must differ. `VERIFICATION_LOG_PATH` is optional and defaults to `verification/log/verification_log.jsonl`. The Langfuse variables are optional and unused here.

### 6.9 Status of the report command

**The report command has not yet been run at full scale on a real task. NOT YET MEASURED.** The experiment in section 3 used experiment scripts that call the same gate code, not this command.

On 2026-11-09 (`git status`), `mutation_report.py`, `pytest_exit1.py`, `sharding.py`, `group_runner.py`, `mutation/plugins/` and their unit tests (`test_mutation_report.py`, `test_mutation_not_in_gate.py`) were untracked in git, and the related edits to `hook.py`, `pipeline.py`, `server.py` and `verification/pipeline.toml` were uncommitted. Nothing was committed by this documentation task.

---

## 7. Recommended use going forward

Interpretation. Use mutation on small, pure-logic modules where a strong harness derived from the spec is realistic and the mutant count is low:

- Belnap_Verifier
- Allen_Verifier
- Mutation_Risk_Gate
- Voice_Intent_Resolver dispatch logic

Run it on demand, after the task is done, never as part of the gate. Do not use it on modules dominated by model declarations, message text and defaults without first deciding how to read the survivors.

---

## 8. Notes for report writers

### 8.1 Claims the evidence supports

- mutmut 2.5.1 runs on this repo and produced kill rates for 4.2, 6.2 and the 8.2 experiment, as in section 3.
- The exit-code defect in mutmut 2.5.1 existed and was fixed in `pytest_exit1.py`. The effect on 6.2: 0.462 before, 0.636 after counting import-breaking mutants as kills.
- The 6.2 harness grew from 35 to 139 tests and the rate reached 0.763 on a real gate run.
- A serial mutmut run on 8.2 hit 1800 s and gave no result. A 7-shard run of about 510 s per shard gave a partial result.
- Mutation testing found no production bug in tasks 1 to 8.
- The decision of 2026-11-09 exists and is recorded in `pipeline.toml`, `hook.py` and the 6.2 and 8.2 gate records.
- The spec text still describes a blocking gate.

### 8.2 Claims the evidence does not support

- Do **not** claim that hardened verification beat the vanilla baseline on mutation kill rate. No vanilla kill rate exists.
- Do **not** claim that the 0.85 threshold was met by any real task. Task 4.2 reached 1.0 on 3 mutants only. Task 6.2 reached 0.763. The 8.2 experiment reached 0.40 and 0.33, both partial.
- Do **not** claim that the light Hypothesis profile is cheaper or better. It tested more mutants in the same time and killed fewer in rate.
- Do **not** quote the survivor-type split (spec-unreachable detail) as a percentage. It is the Builder's classification of 6.2 survivors.
- Do **not** claim the report command works at scale. It has not been run on a real task.
- Do **not** count `MUTATION_GATE` events with `CAUGHT_BUG` and `mutation=REPORT_ONLY` in `notes` as bugs caught. Whether the future Showcase_Report generator filters them has not been checked (NOT YET MEASURED).

### 8.3 Every NOT YET MEASURED item

- Vanilla-suite mutation kill rates (task 32.2 not done).
- A kill rate for the real gate run of task 8.2.
- Incremental (cache-keeping) rerun speed-up.
- Classification of 8.2 survivors into model declarations, message text and other; the equivalent percentage for 6.2.
- Number of agent rounds and the credit cost of the mutation work.
- A full-scale run of `mutation_report` on a real task.
- Any TypeScript or Kotlin mutation result (runners not built).
- mutmut 3 behaviour.
- Per-mutant harness time (5 to 8 s is from session notes; output not kept).
- Whether the Showcase_Report generator treats report-only `MUTATION_GATE` events correctly.

### 8.4 Honesty caveats

- Every kill rate comes from one run with one seed. No run was repeated, so run-to-run spread is unknown.
- One machine, 8 cores. Wall times will differ elsewhere.
- Tasks 4.1, 4.2 and 6.2 are WAIVED by user override in `gate_status.json`. None of them is a clean pass. The reasons for 4.1 and 4.2 were out-of-scope files, not mutation. The reason for 6.2 was credit cost with a kill rate below 0.85.
- Kill-rate numbers differ by convention (untested counted or not, timeouts counted as killed, suspicious not killed). Always quote the convention with the number.
- The 6.2 time window (09:52 to 10:25) is local time (the machine's file timestamps use +05:45). The gate's log timestamps are UTC. They were not reconciled to the minute.
- Mutants are generated by mutmut's operators only. A rate says nothing about faults outside those operators.

---

## 9. Open questions and future options

- **mutmut 3** has parallelism and per-test selection. It was not evaluated. design.md pins 2.5.x because 3.x removed patch-file scoping, so changed-line scoping would need another approach (a post-filter by changed line would still work under V-4).
- **Stryker and PIT runners** (tasks 16.1 and 25.1) are unbuilt and now optional (see the proposals file).
- **Incremental cache.** Keeping the mutmut cache between runs could cut repeat cost. NOT YET MEASURED.
- **Excluding model declarations** from the mutant set. It would remove survivors such as `ConfigDict(...)` replaced by `None`, and it would raise the rate. It would also hide real weaknesses if a model declaration carries a rule the spec states (for example `extra="forbid"` or a frozen model). Any exclusion list needs the spec behind each entry.
- **Fewer examples for mutation runs only** did not help in the one experiment (run B).
