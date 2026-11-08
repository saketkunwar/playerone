# Surfaces checklist

What to try on each Kiro surface, what to record, and the limits the docs state. Everything here is a plan. Nothing has been tried, so every result is NOT YET MEASURED.

Rule for this file: only statements read on the named doc page are included. Where the docs are silent, the file says "not documented".

Pages read in full during Phase 5 (2026-11-08): `how-kiro-works`, `cli/headless`, `cloud-sessions`, `crew` (quick start), `hooks/types` (availability section), `steering` (availability table), `workflows`, `workflows/authoring`. All at `https://kiro.dev/docs/<name>.md`.

## Baseline fact: one harness, different front ends

Source: https://kiro.dev/docs/how-kiro-works.md

- The IDE, CLI, Web and Mobile are front ends to one agent harness. Steering, custom agents and MCP servers are configured once.
- IDE and CLI run the harness on your machine by default. Web and Mobile run it in a managed cloud sandbox and deliver changes as pull requests or merge requests.
- Project configuration under `.kiro/` in the repository travels with the repo. `~/.kiro/` stays on your machine.
- Each feature page has its own availability table. That is where gaps between surfaces are stated.

## 1. CLI (interactive)

Docs: https://kiro.dev/docs/cli.md, https://kiro.dev/docs/cli/headless.md

**Install state:** `kiro-cli` 3.1.0 is installed at `~/.local/bin/kiro-cli` and logged in (Phase 0).

**Try**
1. `kiro-cli chat --agent-engine v3` (or `--v3`), then `/agent list`. Expect the four `capme-*` agents. Record whether each loads and shows the expected model. (The default engine in 3.1.0 is `v2`, from `kiro-cli chat --help`. In my Phase 2 test, `kiro-cli agent list` showed only JSON agents.)
2. `/agent swap capme-builder`, then `/tools`. Record the tools the agent really has.
3. `/agent schema` on each agent to check it against the schema (reported by introspect in Phase 2; the page was not re-read).
4. Ask for a change to a file under `src/python/...` and a change to a file under `tests/...`. Record which steering files were loaded (the CLI honours steering inclusion modes in V3).
5. `/workflow run` after `chat.enableWorkflows` is set and the CLI is restarted. Record whether the recipe picker lists `capme-tier2-feature`.

**Record:** CLI version, engine used, which agents loaded, tool lists, any schema errors, credits per turn (the CLI has `chat.turnUsage.*` settings; their output format is not documented here).

**Limits stated by the docs**
- Steering inclusion modes: CLI V3 full, V1/V2 partial (https://kiro.dev/docs/steering.md, availability table).
- Pre and Post Task Execution triggers: IDE yes, CLI V3 yes, Web no (https://kiro.dev/docs/hooks/types.md, availability table). This repo has no hook files yet.
- CLI Prompt Submit hooks cannot block a prompt. To block in the CLI, use a `PreToolUse` hook (same page).
- Workflows are opt-in; in the CLI they are stored as `chat.enableWorkflows`, and "Workflow commands are determined when the process starts", so restart after enabling (https://kiro.dev/docs/workflows.md).
- Not documented: whether Markdown custom agents with `permissions` rules load in V2.

## 2. CLI (headless mode)

Docs: https://kiro.dev/docs/cli/headless.md

**Try**
1. Create an API key (https://kiro.dev/docs/getting-started/authentication.md#api-key-authentication-cli, linked from the headless page). Set `KIRO_API_KEY` in the shell. **Never write the value into a file.**
2. A read-only run: `kiro-cli chat --v3 --no-interactive --trust-tools=read_file,grep_search "List the steering files and their inclusion modes"`.
3. The same with `--output-format stream-json` and save the output for the evidence log.
4. `--agent capme-verifier-compiler` with an unavailable name, to see exit code 4 (the page says the run exits with code 4 if the agent is not available).
5. `--require-mcp-startup` once the `capme-verification` server exists (exit code 3 on MCP failure).
6. Launch the workflow from a headless run once it is runnable, with `KIRO_HEADLESS_WORKFLOW_TIMEOUT_SECS` set low.

**Record:** exact command, exit code, the stream-json events, whether `--trust-tools` was enough, how long it took.

**Limits stated by the docs**
- Requires `KIRO_API_KEY`. API-key authentication is available only for Pro, Pro+, Pro Max and Power subscribers; an administrator may need to enable it.
- Needs a non-empty initial instruction. No mid-session input is possible. `/model` and `/agent` pickers are unavailable. Terminal UI features are disabled.
- A local headless run that names no harness runs V2. Name `--v2` or `--v3` in every command. `--output-format stream-json` needs V2 or V3.
- In V3, a sub-agent tool call that the parent policy does not allow is denied in non-interactive mode.
- V3 non-interactive runs load hooks from the selected agent and workspace (CLI 2.27.1 or later). `PreToolUse` hooks can deny a call.
- A non-interactive V3 run waits up to six hours (default) for an in-flight workflow.
- Not documented: how the `capme-*` Markdown agents behave under `--no-interactive`.

## 3. Kiro Web (cloud session)

Docs: https://kiro.dev/docs/cloud-sessions.md, https://kiro.dev/docs/workflows.md

**Blocker found:** this repository has **no git remote**. Cloud sessions clone from a connected GitHub or GitLab account, so the repo must be pushed first. Pushing is your decision; I have not pushed anything.

**Try**
1. Push the repo to GitHub or GitLab and connect it at app.kiro.dev (a Pro, Pro+, Pro Max or Power subscription is required).
2. Start a cloud session on the branch. Record whether `.kiro/steering`, `.kiro/agents` and `AGENTS.md` are picked up (the page says project configuration under `.kiro/` arrives with the clone).
3. In Settings, turn on Enable workflows and upload the recipe, or ask Kiro in the session to run it. Record whether the recipe loads (workspace recipes need a trusted workspace).
4. Confirm that task hooks do not run on Web (see limit below).
5. Try the same session from the CLI with `kiro-cli --resume-id <session-id>` and record what carries over.

**Record:** whether each steering mode applied, which agents appeared, what happened to the workflow, credits, wall-clock time, and anything that failed because a local path or `.venv` does not exist in the sandbox.

**Limits stated by the docs**
- Cloud sessions run in a managed sandbox. The local `~/.kiro/` is not applied. Personal configuration is synced through Configuration Sync (https://kiro.dev/docs/web/cloud-configuration.md).
- Web does not run Pre and Post Task Execution triggers: "Web sessions do not run these triggers" (hooks/types).
- No Supervised mode. No session renaming from the IDE or CLI. Up to 10 concurrent cloud sessions.
- For AWS Identity Center organisations, an administrator must enable Cloud Sessions. Those sessions run in US East (N. Virginia) only.
- In cloud sessions from the CLI, `/spec`, `/rewind`, `/agent create` and `/agent edit` are unavailable.
- Powers in the cloud are managed under Agent Config > Powers & MCP; bundled MCP configuration belongs to the Power.
- Not documented: whether a stdio MCP server run through a relative `.venv/bin/python` can start in the sandbox. Test it, do not assume it.

## 4. Crew (optional)

Docs: https://kiro.dev/docs/crew.md and the pages it links under https://kiro.dev/docs/crew/

**Try**
1. Install with `curl -fsSL https://download.crew.kiro.dev/cli.sh | sh`, then `kirocrew setup`, `kirocrew doctor`, `kirocrew gateway`. The dashboard is at `http://localhost:5476`. (Read the installer before running it, as I did for `kiro-cli`.)
2. Check whether Crew reads this repo's `.kiro/steering` and AGENTS.md (the Crew steering page is at `docs/crew/capabilities/steering.md`; not read in full).
3. Try its Task Runner on a small, non-critical spec to compare with spec tasks.

**Record:** install method, what the first-run flow asked for, whether steering and agents were picked up.

**Limits stated by the docs**
- Crew is an open-source personal agent that runs on your own machine or remote host.
- The first launch guides you through installing `kiro-cli` and signing in.
- Kiro Workflows are "distinct from ... KiroCrew Workflows" (workflows.md). Crew workflows are authored Python scripts (per the search summary of `docs/crew/features/workflows.md`; the page was not read). The recipe in `.kiro/workflows/` is **not** portable to Crew.
- Crew hooks react to Gateway chat events. The search summary of the Crew hooks page says Kiro Agent task, file and manual event names can be stored for on-demand testing. Do not assume Pre and Post Task Execution run in Crew. Not read in full.

## Cross-surface comparison to fill in later

| Feature | IDE | CLI | Web | Crew |
|---|---|---|---|---|
| Steering inclusion modes | NOT YET MEASURED | NOT YET MEASURED | NOT YET MEASURED | NOT YET MEASURED |
| Custom agents with permissions | NOT YET MEASURED | NOT YET MEASURED | NOT YET MEASURED | NOT YET MEASURED |
| Pre/Post Task hooks | NOT YET MEASURED | NOT YET MEASURED | docs say no | NOT YET MEASURED |
| Workflows | NOT YET MEASURED | NOT YET MEASURED | NOT YET MEASURED | different feature |
| Power import | NOT YET MEASURED | NOT YET MEASURED | NOT YET MEASURED | NOT YET MEASURED |
