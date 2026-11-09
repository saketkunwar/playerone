# Kiro usage log

One dated entry per Kiro feature used. "What Kiro generated" lists files written in the session by the agent (Claude Sonnet 5.5). "Human edits:" is left blank for you to fill in. No results or metrics are claimed.

Entry format:
- **Feature**
- **Repo files that prove it**
- **What Kiro generated**
- **Human edits:**
- **What I learned**

---

## 2026-11-08: Steering

- **Feature:** Steering, all four inclusion modes, plus a root `AGENTS.md`.
- **Repo files:** `.kiro/steering/product.md`, `tech.md`, `structure.md`, `info-barrier.md`, `testing-conventions.md`, `python-conventions.md`, `desktop-conventions.md`, `android-conventions.md`, `dispute-playbook.md`, `showcase-report-rules.md`, `AGENTS.md`, `docs/kiro-experiments/steering-notes.md`.
- **What Kiro generated:** all of the above, taking content from requirements.md and design.md. The foundation files were written by hand, because the Generate Steering Docs button cannot be clicked from the agent.
- **Human edits:**
- **What I learned:** The `always` files and `AGENTS.md` were injected into the same session as soon as they were created (observed in the session). CLI V3 supports all four modes; V1/V2 only `always` (steering page). Custom agents do not load steering unless `resources` lists it.

## 2026-11-08: Custom agents

- **Feature:** Custom agents in Markdown format with `permissions.rules`.
- **Repo files:** `.kiro/agents/capme-verifier-compiler.md`, `capme-builder.md`, `capme-vanilla-baseline.md`, `capme-arbiter.md`, `docs/kiro-experiments/agents-notes.md`.
- **What Kiro generated:** all four agents and the enforcement table.
- **Human edits:**
- **What I learned:** In kiro-cli 3.1.0, `agent validate` parses JSON only and `agent list` shows only JSON agents under the default `v2` engine. Markdown agents need the V3 engine. Whether they load is NOT YET MEASURED. Effort ("medium") is a CLI flag or workflow field, not an agent field. Path rules do not cover shell commands.

## 2026-11-08: Powers

- **Feature:** A Power packaged from the verification server.
- **Repo files:** `powers/capme-verification/plugin.json`, `mcp.json`, `skills/*/SKILL.md` (five skills).
- **What Kiro generated:** all of the above.
- **Human edits:**
- **What I learned:** The current format is `plugin.json` plus `skills/`; `POWER.md` is legacy. The public JSON schemas at agent-plugins.org were downloaded and both JSON files passed. Powers install per user, not per workspace, so a scratch workspace does not isolate one. The import itself is NOT YET MEASURED.

## 2026-11-08: Workflows

- **Feature:** A declarative workflow recipe.
- **Repo files:** `.kiro/workflows/capme-tier2-feature.workflow.json`, `.kiro/workflows/scripts/capme_step.py`, `docs/kiro-experiments/workflow-vs-spec-tasks.md`.
- **What Kiro generated:** the recipe, the adapter and the mapping and comparison doc.
- **Human edits:**
- **What I learned:** There is no plain command step; a `watch` node with a `command` handler is the documented way to run a program. There is no conditional node, so two steps use prompt guards. The recipe appeared in the workflow catalogue (inputs `task_id`, `component`, `language`). It has not been validated with `validate_workflow` and has not been run.

## 2026-11-08: Kiro CLI

- **Feature:** Kiro CLI, installed and used to read the model list and test agent commands.
- **Repo files:** none. The install is at `~/.local/bin/kiro-cli` (outside the repo). Model IDs are recorded in `docs/kiro-experiments/agents-notes.md`.
- **What Kiro generated:** nothing in the repo. I read the install script before running it.
- **Human edits:**
- **What I learned:** `kiro-cli chat --list-models` gave the exact IDs (`claude-sonnet-5.5`, `gpt-5.6-luna`, `claude-opus-5.5`). `--effort` and `--agent-engine` flags exist.

## 2026-11-08: Sub-agents (introspect)

- **Feature:** The introspect sub-agent, used to confirm Kiro file formats from the docs.
- **Repo files:** none directly. Its findings are cited in `steering-notes.md`, `agents-notes.md` and `workflow-vs-spec-tasks.md`.
- **What Kiro generated:** research answers, no files.
- **Human edits:**
- **What I learned:** Direct fetches of kiro.dev HTML pages returned empty pages; the `.md` versions of the pages worked. Some Phase 0 to 2 statements are second-hand from introspect and are labelled as such in the notes.

## 2026-11-08: Specs (read-only use)

- **Feature:** Spec-driven development. The spec was only read in this session, not created.
- **Repo files:** `.kiro/specs/capme-engine/requirements.md`, `design.md`, `tasks.md`, `.config.kiro`.
- **What Kiro generated:** nothing new. Spec edits were off limits.
- **Human edits:**
- **What I learned:** The spec's `tasks.md` shows 0 of 143 tasks done, so the pipeline the Power and workflow depend on does not exist yet.

## 2026-11-08: Hooks and MCP (not used)

- **Feature:** Agent hooks and MCP registration were intentionally **not** used or created in this session (ground rule: no new hooks).
- **Repo files:** none. `.kiro/hooks/` and `.kiro/settings/mcp.json` do not exist (spec task 3 is not done).
- **What Kiro generated:** nothing.
- **Human edits:**
- **What I learned:** The brief assumed these files already exist. They do not, so nothing in this log demonstrates hooks or a running MCP server.

## 2026-11-09: Task hooks and mutation testing (decision and workflow problems)

- **Feature:** PostTaskExec hook with a detached background worker, and mutation testing as a gate, then as an on-demand report.
- **Repo files:** `docs/mutation-testing.md`, `docs/mutation-experiment/` (README, scripts, `A.out`, `B.out`), `docs/decisions/0001-mutation-testing-not-a-gate.md`, `docs/spec-change-proposals/mutation-gate.md`. The code they describe was already in the repo: `src/capme_verification/hook.py`, `src/capme_verification/mutation/`, `src/capme_verification/mutation_report.py`, `verification/pipeline.toml`, `verification/gate_status.json`, `verification/log/verification_log.jsonl`.
- **What Kiro generated:** the four documentation files above (Claude Sonnet 5.5 sub-agent), plus small edits to `kiro-writeup-draft.md` and `kiro-specific-usage-summary.md`. Who wrote the code listed above is not recorded here (git history not checked).
- **Human edits:**
- **What I learned:**
  - Kiro kills a command hook after about 60 s (`hook.py` docstring; the 6.2 waiver text says "the Kiro post hook was killed at ~60s"). The post gate was moved to a detached background worker; the hook returns in seconds and writes a pessimistic FAILED first.
  - A cancelled agent call left orphaned mutmut processes and two stray git worktrees (found during the task 8.2 experiment). They were killed and removed by hand. The report command now runs each child in its own process group and kills the groups on budget expiry, Ctrl-C and SIGTERM. A `kill -9` of the command itself is not covered.
  - Results: task 4.2 killed 3 of 3 mutants (rate 1.0). Task 6.2 went from 0.462 (first estimate) to 0.636 (after fixing mutmut 2.5.1's exit-code handling) to 0.763 on a real gate run (105 survivors of about 443 mutants, about 33 minutes). Task 8.2's serial run timed out at 1800 s and logged no kill rate. A sharded experiment on 8.2 gave 0.40 (full Hypothesis profile) and 0.33 (light profile), both partial. Details and caveats: `docs/mutation-testing.md`.
  - Waivers by user override in `gate_status.json`: 4.1 and 4.2 (out-of-scope false positives from bookkeeping and log files) and 6.2 (credit cost, kill rate 0.763 against 0.85). Task 8.2 passed because mutation was non-blocking.
  - Mutation testing found no production bug in tasks 1 to 8. It found a defect in our own tooling and weaknesses in the harness.
  - Decision (2026-11-09): mutation testing is not a gate. The spec text still describes a gate; the proposed new wording is in `docs/spec-change-proposals/mutation-gate.md`. Credit cost and agent-round counts are NOT YET MEASURED.
  - The 2026-11-08 entry "Hooks and MCP (not used)" predates the hook and MCP work and is left as written.

## 2026-11-09: Workflow experiment doc refreshed (documentation only)

- **Feature:** Workflows. The comparison doc was brought up to the state of the repo after bootstrap and tasks 5 to 11. No recipe, adapter, hook, spec or source file was changed.
- **Repo files:** `docs/kiro-experiments/workflow-vs-spec-tasks.md` (rewritten in place; the previous version is not kept in the repo), this log.
- **What Kiro generated:** the refreshed doc (Claude Sonnet 5.5 sub-agent): re-checked prerequisites, a list of nine required changes (R1 to R9) with file and line references, a section on the defective-locked-harness risk, a table of the remaining Tier 2 locked-tests tasks, a cost-control plan and an extended comparison table.
- **Human edits:**
- **What I learned:**
  - Recommendation: trial the workflow on task 12 (Allen_Verifier and bi-temporal conflicts). It is the next unstarted Tier 2 task, Python only, and requirements.md (Req 12) and design.md (component 11) show no Jev classifier call. Second choice is task 13, which consumes classifier results and needs injected ones. Run once, no control run on the spec-task route; compare with the recorded history of tasks 6, 8, 10 and 11. Credits are NOT YET MEASURED either way.
  - Critical adapter issue: `hook post` now hands the gate to a detached background worker and returns first with a pessimistic FAILED ("gate in progress"). The adapter's `post` mode copies that status into `gate.json`, so the loop would see FAILED and start another Builder attempt. Proposed fix, not applied: run the hook with `CAPME_POST_SYNC=1` and fail if the reason still says "gate in progress".
  - Other blockers found by reading `hook.py`: `hook pre` for the (b) task exits 2 unless the (a) task's `hook post` has locked the harness, and the recipe never runs it. `hook backfill` exits 2 ("arrives with task 32.2"). `record_arbiter_resolution` is not exposed by the server. The PreToolUse guard allows writes to the locked-harness directory only while exactly one `locked-tests` task is in progress in `tasks.md`, which a workflow does not set. `describe` reads the registry as a dict but it is a list.
  - The recipe has no path back to the Verifier, so a defective locked harness would use all three Builder attempts and the Arbiter. By the user's count, 4 of the 5 (a) tasks had harness defects; git cannot confirm the counts (one commit per harness).
  - The PreToolUse guard matches the protected path as plain text, so it also denied read-only commands and file writes that only mention the path. The doc writes it as `<HARNESS>`. `fs_write` was also denied by a blanket profile rule, so the files were written through `execute_bash` as the brief allowed.
