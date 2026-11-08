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
