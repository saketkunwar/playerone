# Session summary: adding Kiro features to CAPME, and why

Date: 2026-11-08. Agent: Kiro, Claude Sonnet 5.5. Work was done in six phases (0 to 5), pausing after each for review.

This file explains the context, the reasons behind each choice, what each Kiro feature is, and what we did with it. It claims no results. Anything not measured is marked NOT YET MEASURED. Per-feature entries with "Human edits" fields are in `kiro-usage-log.md`.

Source of the project context below: `requirements.md` (Introduction, Glossary, Requirements 24 to 26) and `design.md` (Design Amendment A, pipeline decisions, barrier section). I did not read the PDFs and notes in `pre-plans/`, so nothing here comes from them.

---

## 1. Context

### 1.1 What CAPME is

CAPME (Context-Adaptive Presentation & Modality Engine) is a presentation engine. The language model emits a schema-validated structured payload (the CSP) instead of prose. Deterministic code then renders that payload for the user's mode and device (a desktop browser client, an Android app, and voice). Truth-bearing content such as derivations and conflicts is computed and verified by deterministic code, not by the model.

The code is planned in three languages: Python (backend and the verification server), TypeScript (desktop client) and Kotlin (Android).

### 1.2 What is unusual about it: hardened verification

Requirements 24 to 26 make verification a first-class deliverable, not a side task. The idea in short:

- Some tasks are "Tier 2", the highest risk. For these, a **separate model** (the Verifier) writes property-based tests from the specification and code stubs only, **without seeing the implementation**. The tests are then hash-locked so the Builder cannot change them.
- A **Builder** model writes the implementation. As written in the spec (Req 24.22, 24.23), a mutation gate then checks that the locked tests kill at least 85% of mutants on the changed lines, and a task passes only if the tests pass, were not tampered with, and the kill rate is 0.85 or higher. **Update, 2026-11-09:** after measuring tasks 6.2 and 8.2 the user decided that mutation testing no longer decides PASSED or FAILED and the post gate no longer runs it. It is an on-demand report (`python -m capme_verification.mutation_report <task_id>`). The spec text has not been updated. See `docs/mutation-testing.md`.
- After three failures in a row, an **Arbiter** model decides whether the spec or the test is wrong.
- A **Vanilla baseline** agent writes an ordinary, conventional test suite for the same code. The pipeline compares both arms in a generated **Showcase_Report**, so the project can say which bugs the hardened route caught that ordinary tests would have missed.

Two rules matter for everything below:
- Hooks and the verification server make **no LLM calls**. The four roles are separate Kiro agent sessions (Design Amendment A). Version 1 of the design, which ran agent loops inside the server (decision V-1), was superseded.
- Three roles use three different models. The server refuses to start if any two declared models are equal (Req 24.35).

### 1.3 What you asked for, and why

You wanted a project that really uses, explores and experiments with Kiro, plus a repo that proves it. The evidence is for a write-up with these prompts: Kiro IDE/CLI/Web/Crew differences, custom agents, agent hooks, spec-driven development versus vibe coding, steering, MCP, property-based testing, and Powers.

That goal explains the shape of the work:
- Every Kiro feature that the project can honestly use gets a real file in the repo.
- Every claim is labelled with how strong it is. A write-up that invents results would be worse than one with gaps.
- Experiments are set up as comparisons that can be measured later, not as claims.

### 1.4 Why these ground rules

| Rule | Reason |
|---|---|
| Do not edit `requirements.md`, `design.md`, `tasks.md` | They are the source of truth and drive the hooks and tiers. Editing them to fit my work would defeat the verification |
| Do not edit `src/`, `tests/`, `verification/`, `.kiro/settings/mcp.json`, the hook files | These are pipeline-owned or locked. A change by the wrong role would fail the gate |
| Create no new hooks | A hook that writes files during a Builder step would show up in the Builder's diff, and the gate would fail that task. The spec already defines the PreTaskExec, PostTaskExec and PreToolUse hooks |
| Do not guess Kiro syntax | Kiro formats change. A wrong field name fails silently or late, so I checked the docs and wrote `TODO(verify)` when unsure |
| Label every restriction (native, advisory, enforced elsewhere) | Custom-agent permissions are not an operating-system sandbox, and design.md says so. Overclaiming enforcement would mislead the write-up |
| No secrets, names only | The spec requires secrets to come from the environment (Req 23.8, 24.32) |
| Do not add `.kiro` to `.gitignore`, do not commit | The `.kiro/` files are the evidence, so they must stay tracked. Commits are your decision |
| Mark anything unmeasured NOT YET MEASURED | The write-up must not contain invented numbers |

---

## 2. What we found at the start (Phase 0) and why it mattered

Phase 0 was read-only. Its purpose was to confirm the real state and the real Kiro formats before writing anything.

| Finding | Why it mattered |
|---|---|
| The spec lives in `.kiro/specs/capme-engine/` | Confirms where the source of truth is |
| `.kiro/` held only `specs/`. No hooks, no `mcp.json`, no steering, no agents | Your brief assumed existing hooks. They do not exist: bootstrap task 3 is not done and 0 of 143 tasks are checked. This shaped Phases 3 and 4, because the Power and the workflow depend on code that does not exist yet |
| `src/`, `tests/`, `powers/`, `docs/` did not exist | The whole pipeline is still to be built |
| Direct fetches of kiro.dev HTML pages returned empty pages | I used the introspect sub-agent first, then the `.md` versions of the doc pages |
| Powers are now `plugin.json` plus `skills/`; `POWER.md` is legacy | Your brief assumed `POWER.md`. I followed the current docs |
| Workflows have no plain "run a command" step | This shaped the adapter in Phase 4 |

Setup done in this phase:
- **Kiro CLI 3.1.0** was installed with the official installer. I read the script before running it. It installs to `~/.local/bin` without sudo, and the PATH was left alone. You logged in.
- **Model IDs** were read from `kiro-cli chat --list-models`, because per-agent and per-step model fields need the exact strings:

| Role | Model | ID | Credits |
|---|---|---|---|
| Builder and Vanilla | Claude Sonnet 5.5 | `claude-sonnet-5.5` | 1.30x |
| Verifier | GPT-5.6 Luna | `gpt-5.6-luna` | 0.60x |
| Arbiter | Claude Opus 5.5 | `claude-opus-5.5` | 2.00x |

All three differ, which satisfies Req 24.35 on identifiers.

---

## 3. Phase 1: Steering

**What steering is.** Markdown files in `.kiro/steering/` give the agent persistent project knowledge. The front matter sets an inclusion mode:

| Mode | Front matter | Loaded when |
|---|---|---|
| always | `inclusion: always` (default) | every interaction |
| fileMatch | `inclusion: fileMatch` and `fileMatchPattern` | the agent touches a matching file |
| manual | `inclusion: manual` | you include it, for example `#dispute-playbook` |
| auto | `inclusion: auto` with `name` and `description` | the request matches the description |

**Why we did it.** The spec's hooks only detect rule violations after the fact. The design says so: the barrier "detects violations after the fact, it does not prevent them". Steering moves the same rules into text the agent reads first, so fewer violations happen. It is advisory, not enforcement, and the files say so.

**Why several modes.** Using all four shows steering properly, and it keeps context small. Rules that apply to everything are `always`. Language conventions load only for matching files. The dispute playbook is only needed by one role, so it is `manual`. The report rules load when the request is about the report.

**What was created**

| File | Mode | Content and reason |
|---|---|---|
| `product.md`, `tech.md`, `structure.md` | always | Foundation files from the spec, so any task knows what CAPME is, the stack and the layout. Written by hand, because the Generate Steering Docs button cannot be clicked from the agent |
| `info-barrier.md` | always | Who may read and write what, plus how each rule is enforced. This is the most important file, because the information barrier is what makes the tests independent |
| `testing-conventions.md` | fileMatch `tests/**` | Hypothesis, fast-check, Kotest; the `tev1` and no-mock rules (Req 24.30, 24.42, 24.43) |
| `python-conventions.md`, `desktop-conventions.md`, `android-conventions.md` | fileMatch | Only rules stated in design.md. No invented style rules |
| `dispute-playbook.md` | manual | The four Arbiter resolutions (Req 24.27 to 24.29) |
| `showcase-report-rules.md` | auto | Report structure and the required Limitations text (Req 26.11 to 26.18) |
| `AGENTS.md` (root) | always | Five most important rules, 16 lines. Supported on all surfaces |

**Observed.** The always-included files and `AGENTS.md` were injected into this same session as soon as they were created. That is an observation, not a measured improvement. The "What changed in the agent's behaviour" section is NOT YET MEASURED.

Docs: `docs/kiro-experiments/steering-notes.md`.

---

## 4. Phase 2: Custom agents

**What a custom agent is.** A profile in `.kiro/agents/` (Markdown with YAML front matter, or JSON). It sets the model, the tools, path-scoped permissions, resources and MCP servers. The Markdown body is the system prompt.

**Why we did it.** Design Amendment A says the Verifier, Builder, Vanilla agent and Arbiter are **separate Kiro Agent_Steps**, each with its own context and its own model. A custom agent is the Kiro feature that holds exactly that: one role, one model, one set of allowed paths.

**Why the roles are restricted as they are**

| Agent | Model | Writes only | Why |
|---|---|---|---|
| `capme-verifier-compiler` | `gpt-5.6-luna` | `tests/properties/` | Reads only the spec and stubs, so its tests do not depend on how the code was written. A different model from the Builder adds diversity |
| `capme-builder` | `claude-sonnet-5.5` | `src/`, `tests/unit/` | Cannot touch the locked tests, so it cannot weaken the check that judges it. `transport/` and `src/capme_verification/` only prompt, because only tagged tasks may change them |
| `capme-vanilla-baseline` | `claude-sonnet-5.5` | `verification/vanilla/` | Same model as the Builder, and blind to the hardened artifacts, so the comparison is fair (Req 26.2) |
| `capme-arbiter` | `claude-opus-5.5` | `tests/`, `design.md`, `DISPUTE_RESOLUTION.md` | Strongest model for the hardest judgment. Cannot edit `src/`, so it cannot "fix" a failure by changing the code. Must finish with `record_arbiter_resolution` |

Each agent uses the narrowest tool set that works. Only the Arbiter gets an MCP tool, and only one.

**Limits, stated in the files.** Permissions are not an operating-system sandbox. The Builder and Vanilla agents have `shell`, which path rules do not cover. The Verifier's "read only the spec and stubs" is advisory, because the stubs live in `src/`. `agents-notes.md` has an enforcement table for every restriction.

**Findings from the CLI**
- `kiro-cli agent validate --path` parsed JSON only.
- `kiro-cli agent list` showed only JSON agents under the default `v2` engine, and a minimal Markdown probe agent was not listed either. Markdown agents are documented for V3.
- "Medium" effort is not an agent field. It is the CLI flag `--effort` or a workflow step field.
- Whether the four agents load is **NOT YET MEASURED**.

Docs: `docs/kiro-experiments/agents-notes.md`.

---

## 5. Phase 3: A Power for the verification server

**What a Power is.** A package that bundles knowledge and optionally an MCP server, and loads on demand when your conversation matches its keywords. Current format: `plugin.json`, optional `mcp.json`, and `skills/<name>/SKILL.md`.

**Why we did it.** Req 24.41 says any project can register the same server, namespaced by `VERIFICATION_PROJECT_ID`. A Power is the natural Kiro package for that: the server plus a manual for the agent on when to use each tool.

**Why this layout and location**
- `powers/` is outside `.kiro/`, so it is not auto-installed. Installing it in this workspace would register a second copy of the same MCP server once the real one exists.
- `plugin.json` plus skills is the current format. The docs do not document a `steering/` folder inside a Power, so the four guides became skills.
- `mcp.json` lists the eight environment variables by name only, and the command is copied from design.md because the real file does not exist yet.

**What was created.** `plugin.json`, `mcp.json` and five skills: the manual for the nine tools, how to run the gate, how to arbitrate, how to read the report, and how to bootstrap on a new project (including the refusal-to-start rules of Req 24.33 and 24.35).

**Checked.** Both JSON files pass the public Agent Plugins schemas. Import into Kiro is **NOT YET MEASURED**. Powers install per user, not per workspace, so a scratch workspace does not isolate one. Uninstall it after any test.

---

## 6. Phase 4: A workflow experiment

**What a workflow is.** A declarative recipe in `.kiro/workflows/` that runs agent steps in separate sessions. Node types are `step`, `sequence`, `repeat`, `parallel` and `watch`. Each step can pick its own agent, model and effort.

**Why we did it.** Req 24.37 fixes the order of the per-feature loop but lets design.md choose the mechanism. Version 1 chose spec tasks plus hooks, with the operator picking the model per task. Req 24.39 says a Kiro Workflow can be used instead with no requirement change. Rather than switching, we built **a comparison**: the same loop as a recipe, to measure against the hook route. The spec stays as it is until there is evidence.

**What was created**
- `.kiro/workflows/capme-tier2-feature.workflow.json`: tier lookup, Verifier, a repeat of up to three (checks and lock, Builder, gate), then Arbiter, Vanilla and the vanilla run.
- `.kiro/workflows/scripts/capme_step.py`: an adapter.

**Why the adapter.** The docs describe no plain "run a command" step. The documented way to run a program is a `watch` node with a `command` handler, which has its own JSON protocol. The adapter translates between that and the pipeline's hook CLI. It makes no LLM calls, only reads the registry and gate files, and fails closed with exit 2, which fails the node and stops the run. That is how Req 24.39 gets its exit code 2.

**Why the model is set on every step.** In a workflow the model resolves as step, then workflow default, then the parent session, then the agent's default. Without a step-level `modelId`, your chat's model would override the agent's `model`.

**Known gaps**
- There is no conditional node, so the Arbiter and Vanilla steps start and then skip themselves by a prompt instruction. That is advisory, and its credit cost is NOT YET MEASURED.
- Tier 0 and Tier 1 hook criteria (25, 26) are not mapped. Criterion 28 cannot be mapped inside one run.
- The recipe was checked by a local script only. It was not validated by `validate_workflow` and not run.
- The workflows setting was off at first. You turned it on in the IDE.

**Dry run.** `workflow-vs-spec-tasks.md` maps each Req 24 hook criterion to a step, proposes task 12.2 (Allen_Verifier) as the first component, and has a comparison table where every result cell is NOT YET MEASURED.

---

## 7. Phase 5: Evidence and write-up scaffolding

**Why.** The repo should prove what was done, and the write-up should not claim more than the repo shows.

| File | Purpose |
|---|---|
| `docs/kiro-usage-log.md` | One dated entry per Kiro feature, with a blank "Human edits:" line for you |
| `docs/kiro-writeup-draft.md` | One section per write-up prompt. Each has Evidence in repo (paths checked to exist), Draft notes (no results) and Still to prove |
| `docs/kiro-experiments/surfaces-checklist.md` | What to try on CLI, headless, Web and Crew, with the limits the docs state |

I also checked `.gitignore` and confirmed `.kiro/`, `.kiro/agents/`, `.kiro/steering/` and `.kiro/workflows/` are not ignored. Only `.kiro/sessions/` and `.kiro/cache/` are.

---

## 8. What the docs say about the surfaces

- One agent harness sits behind the IDE, CLI, Web and Mobile. Crew is a separate local agent.
- `PreTaskExec` and `PostTaskExec` run in the IDE and CLI V3 but not on Web.
- Headless mode needs `KIRO_API_KEY`. A headless run that names no harness runs V2.
- Spec tasks run in the CLI with `/spec run <name>`.
- Kiro's built-in correctness (property-testing) feature is IDE only. That is separate from this project's own Hypothesis harness.
- Web cloud sessions need a connected GitHub or GitLab repo. This repo has no git remote yet.

Details: `docs/kiro-experiments/surfaces-checklist.md`.

---

## 9. Where the spec conflicts with the docs (reported, not edited)

1. Task 3 writes `.kiro/settings/mcp.json` and the hook files, but the permissions docs (second-hand) say agent writes there may be denied or always prompt.
2. design.md still contains superseded text: the `pre` flow calls `generate_locked_harness`, and the Arbiter section describes a `hook arbitrate` command.
3. Amendment A assumes a manual model picker. The docs also offer a per-agent `model` and per-step `modelId`.
4. The design documents no standalone CLI for Stage 0, the red-state check, `lock_harness` or the vanilla run.
5. The brief assumed existing hooks and `mcp.json`. Neither exists.

---

## 10. Why bootstrap comes next

The gate cannot verify itself before it exists (design, "Bootstrap order"). Tasks 1 to 4 build the project scaffold and the verification server, install the hooks and run the pipeline's own first checks. Until then:
- the Power's server does not exist,
- the workflow cannot run,
- the agents' MCP tool does not resolve,
- no hook has fired, so nothing about hooks can be claimed.

So the plan is:
1. Do tasks 1 to 4 in the IDE. Task 3 may need manual file creation (see conflict 1).
2. Set the eight environment variables by name in the shell that starts Kiro, with three different model values.
3. Come back and check that the hooks fire and exit 2 blocks, that the server lists nine tools, that the hook payload field names match the design's assumption, and that the agents load under `kiro-cli chat --agent-engine v3`.
4. Validate the workflow, import then uninstall the Power, and run the dry-run plan.
5. Try the CLI, headless and Web routes from the surfaces checklist.

---

## 11. Open `TODO(verify)` items

- The glob base directory for permission rules, and `exclude` inside a deny rule.
- How Kiro resolves a relative command path in a Power.
- The hook payload fields and the registry and gate file layouts.
- Whether `hook pre` calls `lock_harness`, and whether `hook backfill` runs the vanilla baseline.
- Whether Markdown agents load inside a workflow.
- Whether fileMatch arrays and auto steering match as expected.

---

## 12. Files created this session

| Area | Paths |
|---|---|
| Steering | `.kiro/steering/*.md` (10 files), `AGENTS.md` |
| Agents | `.kiro/agents/capme-*.md` (4 files) |
| Power | `powers/capme-verification/` (`plugin.json`, `mcp.json`, 5 skills) |
| Workflow | `.kiro/workflows/capme-tier2-feature.workflow.json`, `.kiro/workflows/scripts/capme_step.py` |
| Docs | `docs/kiro-experiments/` (`steering-notes.md`, `agents-notes.md`, `workflow-vs-spec-tasks.md`, `surfaces-checklist.md`), `docs/kiro-usage-log.md`, `docs/kiro-writeup-draft.md`, this file |
