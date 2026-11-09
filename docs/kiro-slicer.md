# The spec slicer: what it is, why it exists, and how to document it

Date written: 2026-11-08. Status: built and tested by running it. **Credit savings are NOT YET MEASURED.**

Files: `scripts/spec_slice.py` (new), `.kiro/steering/context-budget.md` (new), `AGENTS.md` (one section added), and the four agent files in `.kiro/agents/` (a `resources` line and a short instruction each).

This file is written so that a later write-up can state what was done, why, and what is and is not proven, without re-deriving it.

---

## 1. One-paragraph summary

`scripts/spec_slice.py <task id>` prints, in one shell call, only the spec text one task needs: the task block, the requirement criteria it cites, the design component it names, and the correctness properties it names. It copies the text verbatim from `tasks.md`, `requirements.md` and `design.md`. The three files total about 413 KB. A slice is 5 to 25 KB (median 8.5 KB). It was built because an analysis of Kiro's local session logs showed that credits were concentrated in a few expensive turns and that a large share of the text sent to the model was the spec being read, repeatedly, by fresh sub-agents.

## 2. The problem it addresses (the findings)

### 2.1 How the findings were obtained
Kiro writes session logs under `~/.kiro/sessions/<workspace hash>/sess_*/` (`messages.jsonl` and `sub-executions/*.jsonl`). I analysed them with a script that read **only metadata**: tool names, the file paths in tool arguments, the size of each tool result, sub-agent names, the model id on each assistant message, and the `usage_summary` events. It did not read or print message text. The unit in `usage_summary` is `credit`.

Sizes below are **characters**, not tokens. I did not convert characters to tokens or to credits.

### 2.2 What the logs showed

| Finding | Number | Source |
|---|---|---|
| Credits in the two large task sessions | 1,336 over 98 turns (815.0 and 520.6) | `usage_summary` |
| Share of credits in the 10 most expensive turns | 51% (top 5: 33%) | same |
| Turns under 5 credits | 56 of 98, totalling 91 credits (7%) | same |
| Most expensive single turn | 127.8 credits, 43 tool calls, about 88 minutes | same, with tool-call counts |
| Distinct reads of the three spec files | 231 | `tool_call` args and `tool_result` sizes |
| Spec text returned by those reads | about 2.7 million characters (requirements.md about 1.31 M, design.md about 1.30 M, tasks.md about 75 K) | same |
| Share of spec reads made inside sub-agents | about 80% (2.13 M of 2.70 M) | `sub-executions/` |
| Reads of requirements.md over 30 KB | 17 | result sizes |
| Identical repeated spec reads (same file and arguments) | 15 beyond the first | same |
| Spec text read per Verifier launch | about 87 KB on average (11 launches, 73 reads, 962 K chars) | same |
| Spec text read by the Builder | 30 launches, 51 reads, 321 K chars | same |
| One locked test file re-read | the task 6.2 harness file `test_task_6_2.py` (Python harness folder), 43 reads, 254 K chars | same |
| Shell output returned | 2.1 M chars over 962 `execute_bash` calls | same |
| Always-on steering injected per turn | about 9.5 KB (5 files) | `steering_inclusion` and file sizes |

### 2.3 What these numbers do and do not show
- **Credits are concentrated.** A few long turns dominate. In the large session, credits per turn correlated with the number of tool calls in the turn (r = 0.81). In the second large session the correlation was 0.38, and in the analysis session 0.85. The pattern is mixed, so treat it as a pointer, not a law.
- **The spec is a large share of what the agents read.** I did not measure what fraction of the tokens sent to the model it represents, and I did not measure how many credits it cost.
- **Session length is not proven to raise cost.** Mean credits per turn rose from 6.2 to 17.5 and from 3.0 to 27.2 between the first and last quarter of the two large sessions. In the session I analysed it fell (4.9 to 2.1). Later tasks were also heavier, so the cause is confounded.
- **Steering is not the main cost.** Its per-turn size is small next to one spec read.
- **Model choice matters but was not isolated.** `claude-opus-5.5` (2.0x credits) produced 55 and 14 assistant messages in the two large sessions, and `auto` produced others. I did not separate the cost effect.

### 2.4 A side finding that closes earlier open items
The logs show the project's custom agents were launched as sub-agents and used their configured models:

| Sub-agent | Launches | Model seen on its assistant messages |
|---|---|---|
| `capme-verifier-compiler` | 11 | `gpt-5.6-luna` (216 messages) |
| `capme-builder` | 30 | `claude-sonnet-5.5` (543 messages) |
| `capme-vanilla-baseline` | 4 | `claude-sonnet-5.5` (69 messages) |

So the agents load, and the `model` field is applied when they run as sub-agents. This was an observation from logs, not a designed test. `agents-notes.md` and `kiro-usage-log.md` still say "NOT YET MEASURED" for this and should be updated.

## 3. What the slicer does

### 3.1 Command
```
python3 scripts/spec_slice.py <task id>              # prints to stdout, e.g. 12.2
python3 scripts/spec_slice.py 12.1 --out .kiro/spec-slices/12.1.md
python3 scripts/spec_slice.py --req 24.37 --req 26.2 # ad hoc, no task
python3 scripts/spec_slice.py 12.2 --amendment       # also print Design Amendment A
```
Options: `--req N[.C]`, `--design N`, `--property N`, `--full-req`, `--no-design`, `--amendment`, `--spec-dir PATH`, `--out PATH`, `--warn-chars N`. Run from any directory; it finds the spec relative to its own location.

### 3.2 What a slice contains
For `12.2` (9,428 characters):
1. the parent task's header (task 12, "Allen_Verifier and bi-temporal conflicts (component 11)", its tier and requirement list),
2. the task block for 12.2,
3. Requirement 12 with the criteria the task cites,
4. design component 11 (Allen_Verifier, about 7 KB),
5. Properties 15, 16 and 17.

Where a task cites only some criteria of a requirement, the others are left out and a line says how many and where to find them. For `12.1`, Requirement 7 appears with criterion 8 only and a note that 11 others were omitted.

### 3.3 How it decides what to print
- **Requirements:** the `_Requirements:_` line of the task (or of its parent if the task has none). `12.4` means Requirement 12, criterion 4. A bare number means the whole requirement.
- **Design component:** the `(component N)` or `(components N, M)` marker in the task or its parent header. The component is the `### N. Name` section under "Components and Interfaces".
- **Properties:** `Property N` or `Properties N, M, ...` anywhere in the task or its parent block, taken from the "Correctness Properties" section.
- **Nothing is summarised or rewritten.** It slices by line range.

### 3.4 Properties of the script
- Python 3 standard library only. It reads the three spec files and writes nothing unless `--out` is given.
- No network access and no LLM calls.
- It writes a one-line size report to stderr, and warns above 40,000 characters.
- Exit code 0 on success. Exit code 2 for an unknown task, a missing requirement or design section, or no arguments.
- It works the same in the IDE terminal, in kiro-cli and in a plain shell.

## 4. Why a script, and why not the alternatives

| Option | Verdict | Reason |
|---|---|---|
| Ask agents to "read only what you need" | Used as a fallback, advisory | Nothing blocks a full read. The logs showed near-whole reads and repeats anyway |
| `/knowledge` (CLI) | Not used for the spec | CLI-only and experimental per its docs page. Search returns ranked chunks, so a requirement can arrive incomplete, and semantic search can miss exact ids like "Req 24.37". The index goes stale when `design.md` changes, for example after an Arbiter edit. A verification pipeline needs exact, complete text |
| fileMatch steering for the context rule | Not used for this rule | A fileMatch rule loads when the file is touched, which may be after the first full read. The rule file is `always` and small |
| Editing or splitting the spec files | Rejected | The spec files are the source of truth and are locked for this work |
| A script that copies exact line ranges | Chosen | Exact text, no index to go stale, works in the IDE and the CLI, and costs no credits because it is a shell command and not an agent turn |

## 5. How it is wired in

| File | Change | Why |
|---|---|---|
| `scripts/spec_slice.py` | new | the tool. Placed at the repository root, outside `src/` and `tests/unit/`. By Req 24.24 a Builder change there fails the gate, so the Builder cannot change the tool that feeds it (enforced elsewhere, by the hook) |
| `.kiro/steering/context-budget.md` | new, `inclusion: always` | tells every agent to run the slicer first, then fall back to ranged reads. About 3 KB |
| `AGENTS.md` | "Save context" section added (19 lines in total) | read on every surface, including kiro-cli, so the CLI is told too |
| `capme-builder.md`, `capme-vanilla-baseline.md` | `resources` line plus a "Reading the spec" instruction | both have `shell`, so they run the script once. The Builder is also told not to re-read the locked harness and to run `pytest -x -q --tb=short` |
| `capme-verifier-compiler.md`, `capme-arbiter.md` | `resources` line plus an instruction | neither has `shell`, and I kept their tool sets narrow. They read a pre-made slice at `.kiro/spec-slices/<task id>.md`, or fall back to targeted reads |

Custom agents do not load steering automatically (steering page). That is why `context-budget.md` had to be added to each agent's `resources`.

## 6. How to use it in practice

**Main chat or CLI session:** run `python3 scripts/spec_slice.py <task id>` once at the start of the task.

**Verifier or Arbiter step:** create the slice first, then start the step.
```
python3 scripts/spec_slice.py 12.1 --out .kiro/spec-slices/12.1.md
```
Make the file before the task starts and commit the script. A file written during a Builder step appears in that step's diff as an out-of-scope `.kiro/` change, which would make the gate record FAILED. I did not edit `.gitignore`; you may want to ignore `.kiro/spec-slices/` because the files are generated.

**After a SPEC_UPDATED or BOTH resolution:** regenerate the slice, because `design.md` changed.

## 7. Tests that were run
- Compiles; bad input returns exit code 2 (unknown task, unknown requirement, no arguments).
- Ran on every task id in `tasks.md`: 108 tasks, 0 failures. Largest slice 24,768 characters (task 6.2), median 8,548.
- Compared the slices for 12.1 and 12.2 with the spec files: every line of spec text appears verbatim in the source. **This was checked for those two slices only, not all 108.**
- Ran from another working directory with `--out`.
- Confirmed the agent files still parse as YAML and list `context-budget.md` in `resources`.

## 8. Limits and open items

- **Savings are not measured.** The only measured fact is the size of the text the script prints. Whether credits fall depends on whether agents actually run it and stop reading the full files. Compare the credits for comparable tasks before and after (section 9).
- **Instruction compliance is untested.** I have not seen the Builder or Vanilla agent run the script, in either the IDE or kiro-cli.
- **kiro-cli loading is unconfirmed.** `AGENTS.md` is documented as read on all surfaces. Whether the CLI loads `context-budget.md` in every session is a `TODO(verify)` in that file.
- **Not tested under an active task.** The PreToolUse hook matches `execute_bash`. I ran the script from a normal session, not while a task was in progress.
- **Parser assumptions.** It depends on the current formats: task lines `- [ ] N.M ...`, `_Requirements:_`, `(component N)`, `Property N`, `### Requirement N:` and `### N. Name`. If the spec format changes, a slice can be incomplete or the script can exit with code 2. A task with no `(component N)` marker gets no design section; pass `--design N`.
- **Vanilla barrier caveat (Req 26.2).** The Vanilla agent's view of `design.md` must have Arbiter edits reverted. The slicer reads the working tree, so a slice made after an Arbiter edit could contain it. In that case use `--spec-dir` with a copy that has the edit reverted, or do not use the slicer for that step. It never reads `DISPUTE_RESOLUTION.md`, the harness, or the log.
- **Verifier barrier.** A slice contains only spec text, no implementation, so it fits Req 24.20.
- **Fallback remains advisory.** Nothing blocks a full read of a spec file.
- **PreToolUse guard false positive found while writing this file.** `verification/pretooluse_guard.py` blocks any non-shell tool call whose arguments contain the harness folder path anywhere, including inside the text of a document. Writing this very file was blocked until I removed one quoted harness path. It means no agent can write documentation that quotes that path. The guard errs toward blocking, so it is safe but over-broad: it stops harmless writes as well as real ones. The guard is under `verification/`, which was off limits for this work, so I did not change it. Consider fixing it (for example, check only path-like arguments) in a `verification-layer` task.

## 9. How to measure the effect (for the write-up)

Use the local logs, which need no extra tooling. This script sums credits per session and reads usage numbers only:

```python
#!/usr/bin/env python3
import glob, json, os, sys
root = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser("~/.kiro/sessions")
for path in sorted(glob.glob(os.path.join(root, "*", "sess_*", "messages.jsonl"))):
    turns = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            try:
                p = json.loads(line)["payload"]
            except (ValueError, KeyError):
                continue
            if p.get("type") == "usage_summary":
                turns.append(sum(x.get("usage", 0) for x in p.get("promptTurnSummaries", [])))
    if turns:
        print(f"{os.path.basename(os.path.dirname(path))[:13]}  turns={len(turns):3}  credits={sum(turns):8.1f}  max_turn={max(turns):6.1f}")
```

Suggested protocol:
1. Pick two tasks of the same kind (for example two Tier 2 (b) tasks of similar size) and run one without and one with the slicer, each in a fresh session.
2. Record credits per session and per turn, the number of spec reads, and total spec characters read. The spec-read analysis in section 2 can be repeated on the new logs.
3. Report both numbers with the caveat that two tasks are not a controlled experiment.

Do not commit session logs or message text to the repository.

## 10. What can and cannot be claimed

| Claim | Allowed now? |
|---|---|
| A slice is 5 to 25 KB, against about 413 KB for the spec files | Yes (measured on all 108 tasks) |
| The slicer copies spec text verbatim | Yes for the two slices checked; say so |
| Credits were concentrated in a few turns and the spec was read heavily | Yes, with the sources and caveats in section 2 |
| The slicer reduced credit use | **No.** NOT YET MEASURED |
| Agents use the slicer | **No.** Untested |
| The custom agents ran with their configured models | Yes, observed in the logs (section 2.4) |

## 11. Suggested places in the write-up
- **Custom agents:** the narrow tool sets forced the "pre-made slice" design for the Verifier and Arbiter, and the logs confirmed the models applied.
- **Steering docs:** `always` was chosen for the context rule on purpose, and the limitation of fileMatch is noted.
- **Spec-driven development vs vibe coding:** a large spec makes the cost of reading it visible. The slicer is a way to keep a detailed spec without paying for all of it on every task.
- **IDE, CLI, Web and Crew differences:** the same script and `AGENTS.md` serve the IDE and the CLI. The `/knowledge` option exists only in the CLI.
