# Kiroween write-up: DRAFT

Status: scaffolding. Every "Draft notes" bullet describes what was set up. **No result is claimed.** Anything not measured is NOT YET MEASURED.

---

## Kiro IDE, CLI, Web and Crew differences

**Evidence in repo**
- `docs/kiro-experiments/surfaces-checklist.md`
- `docs/kiro-experiments/workflow-vs-spec-tasks.md`
- `docs/kiro-usage-log.md`

**Draft notes (DRAFT)**
- The docs describe one agent harness behind the IDE, CLI, Web and Mobile, with Crew as a separate local agent. This project's configuration is written once under `.kiro/` so each surface can read it.
- The docs list differences that matter here: task hooks run in the IDE and CLI V3 but not on Web, headless mode needs an API key, and the CLI defaults to the V2 engine.
- A checklist was prepared per surface. Nothing was run on Web or Crew.

**Still to prove**
- Run the same agent and steering setup on CLI (V3), headless, and a Web cloud session. Record what loaded and what failed.
- Push the repo to a remote (none is configured) before any Web test.
- Try Crew only if time allows, and record how it differs.

---

## Custom agents

**Evidence in repo**
- `.kiro/agents/capme-verifier-compiler.md`
- `.kiro/agents/capme-builder.md`
- `.kiro/agents/capme-vanilla-baseline.md`
- `.kiro/agents/capme-arbiter.md`
- `docs/kiro-experiments/agents-notes.md`

**Draft notes (DRAFT)**
- Four agents map to the four Agent_Steps in the spec, each with a different declared model role (`gpt-5.6-luna`, `claude-sonnet-5.5`, `claude-opus-5.5`).
- Each restriction is labelled native permission rule, advisory, or enforced elsewhere. The notes say plainly that permissions are not an operating-system sandbox and that shell access bypasses path rules.
- A real finding so far: the CLI's `agent validate` and `agent list` handled only JSON agents in version 3.1.0.

**Still to prove**
- Confirm all four load in the V3 engine or the IDE picker.
- Test whether a denied write is blocked, and whether the glob base directory is the workspace root.
- Check that each agent's model is the one actually used.

---

## Agent hooks

**Evidence in repo**
- `.kiro/specs/capme-engine/requirements.md` (Requirement 24 defines the PreTaskExec, PostTaskExec and PreToolUse behaviour)
- `.kiro/specs/capme-engine/design.md` (hook files, CLI contract and flows)
- `.kiro/steering/info-barrier.md`
- `.kiro/workflows/scripts/capme_step.py`

**Draft notes (DRAFT)**
- The hooks are specified, not installed. `.kiro/hooks/` does not exist yet, because bootstrap task 3 is not done.
- The design uses a PreTaskExec hook that blocks with exit code 2 and a PostTaskExec hook that only records status. No new hooks were created in this effort, by design.
- The workflow experiment maps each hook criterion to a workflow step, and flags the ones that cannot be mapped.

**Still to prove**
- Build the hook CLI, install the hook files, and run a real task through them.
- Record whether exit code 2 blocks a task in the IDE and in CLI V3.
- Do not claim hook behaviour in this write-up until a hook has actually fired.

---

## Spec-driven development vs vibe coding

**Evidence in repo**
- `.kiro/specs/capme-engine/requirements.md`
- `.kiro/specs/capme-engine/design.md`
- `.kiro/specs/capme-engine/tasks.md`
- `.kiro/specs/capme-engine/.config.kiro`
- `docs/kiro-experiments/workflow-vs-spec-tasks.md`

**Draft notes (DRAFT)**
- The project has a full requirements, design and tasks spec. `.config.kiro` records the workflow type as requirements-first.
- This session's work (steering, agents, a Power, a recipe) was done as phased, scoped tasks against that spec. It did not implement the spec; 0 of 143 tasks are checked.
- The workflow doc sets up a comparison of the spec-task route and a workflow route for one component. It does not claim a winner.

**Still to prove**
- Implement at least one task through the spec route and one comparable component some other way, and record effort, defects and rework.
- Decide what counts as vibe coding for the comparison, and write it down first.

---

## Steering docs

**Evidence in repo**
- `.kiro/steering/product.md`
- `.kiro/steering/tech.md`
- `.kiro/steering/structure.md`
- `.kiro/steering/info-barrier.md`
- `.kiro/steering/testing-conventions.md`
- `.kiro/steering/python-conventions.md`
- `.kiro/steering/desktop-conventions.md`
- `.kiro/steering/android-conventions.md`
- `.kiro/steering/dispute-playbook.md`
- `.kiro/steering/showcase-report-rules.md`
- `AGENTS.md`
- `docs/kiro-experiments/steering-notes.md`

**Draft notes (DRAFT)**
- Ten steering files use the four inclusion modes: always, fileMatch, manual and auto. The language conventions contain only rules stated in design.md.
- The always-included files were visibly injected into the session once created. That is an observation, not a measured improvement.
- The rules the hooks will enforce were also written as guidance the agent reads first, and each is labelled as advisory or enforced elsewhere.

**Still to prove**
- Check that fileMatch and auto files load when expected, and that the manual file loads on request.
- Compare agent behaviour with and without the steering files on the same task. The "What changed in the agent's behaviour" section is NOT YET MEASURED.

---

## MCP

**Evidence in repo**
- `powers/capme-verification/mcp.json`
- `.kiro/specs/capme-engine/design.md` (MCP server registration and tool schemas)
- `.kiro/specs/capme-engine/requirements.md` (Requirement 24 criteria 1 to 10)
- `.kiro/agents/capme-arbiter.md`

**Draft notes (DRAFT)**
- The server `capme-verification` is specified with nine tools. It is not built, and `.kiro/settings/mcp.json` does not exist.
- The Power's `mcp.json` lists the eight environment variables by name only, and passes the published schema check.
- The Arbiter agent is limited to one MCP tool, `record_arbiter_resolution`, by a native permission rule.

**Still to prove**
- Build the server and register it. Start it and list its nine tools.
- Confirm the refusal-to-start rules for a missing `VERIFICATION_PROJECT_ID` and for equal model variables.
- Test whether the relative command path resolves in an IDE workspace and inside a Power.

---

## Property-based testing

**Evidence in repo**
- `.kiro/specs/capme-engine/requirements.md` (Requirement 24 criteria 30, 42 and 43)
- `.kiro/steering/testing-conventions.md`
- `.kiro/agents/capme-verifier-compiler.md`
- `powers/capme-verification/skills/run-the-gate/SKILL.md`
- `docs/mutation-testing.md`
- `docs/mutation-experiment/README.md`
- `docs/decisions/0001-mutation-testing-not-a-gate.md`

**Draft notes (DRAFT)**
- The spec calls for Hypothesis, fast-check and Kotest harnesses written by a separate Verifier model from the spec and stubs only, then hash-locked.
- The Verifier agent is configured for this and limited to writing under `tests/properties/`. No harness exists yet.
- A vanilla baseline suite and mutation kill rates on the same diff are the planned measures of whether this finds more than ordinary tests. Mutation testing was built as a gate (Req 24.22, 24.23), then moved to an on-demand report by a user decision dated 2026-11-09, because of run time and agent-round cost. The spec text still describes the gate. See `docs/mutation-testing.md` and `docs/decisions/0001-mutation-testing-not-a-gate.md`.

**Still to prove**
- Produce one real locked harness and run it against an implementation.
- Hardened kill rates exist for task 4.2 (1.0 on 3 mutants), task 6.2 (0.763, one run, about 443 mutants) and a partial experiment on task 8.2 (0.40 and 0.33 of 245 mutants). The vanilla kill rate on the same diff is NOT YET MEASURED (task 32.2 not done). Bugs in production code caught by mutation testing in tasks 1 to 8: none. See `docs/mutation-testing.md` for the conventions and caveats.
- Do not quote a kill rate from this draft. Quote `docs/mutation-testing.md`, with its caveats, and do not claim that the 0.85 threshold was met by any real task.

---

## Kiro powers

**Evidence in repo**
- `powers/capme-verification/plugin.json`
- `powers/capme-verification/mcp.json`
- `powers/capme-verification/skills/capme-verification/SKILL.md`
- `powers/capme-verification/skills/run-the-gate/SKILL.md`
- `powers/capme-verification/skills/arbitrate-a-dispute/SKILL.md`
- `powers/capme-verification/skills/read-the-showcase-report/SKILL.md`
- `powers/capme-verification/skills/bootstrap-on-a-new-project/SKILL.md`

**Draft notes (DRAFT)**
- The verification server is packaged as a Power in the current `plugin.json` format, with five skills as the onboarding manual. It is kept outside `.kiro/` so it is not installed here.
- Both JSON files pass the published Agent Plugins schemas. The docs mark `POWER.md` as legacy.
- The docs say powers install per user, so a scratch workspace does not isolate one. The Power should be uninstalled after a test.

**Still to prove**
- Import the Power from the folder in the IDE or with `kiro-cli powers install`, then record what happened, including any schema error text.
- Check whether the keywords activate the skills in chat.
- Check that the server entry is namespaced and that it does not duplicate a workspace registration.
