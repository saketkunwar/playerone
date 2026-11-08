# Custom agents notes

Agent files are in `.kiro/agents/`, in Markdown format (YAML front matter plus prompt body). Sources: https://kiro.dev/docs/custom-agents/creating and https://kiro.dev/docs/custom-agents/configuration-reference (via the introspect tool), plus `kiro-cli` 3.1.0 help output.

Status: files written; **not yet loaded in a live session**. See "Load check" below.

## Models

| Role | Agent | Model ID | Source |
|---|---|---|---|
| Verifier | `capme-verifier-compiler` | `gpt-5.6-luna` (0.60x credits) | `kiro-cli chat --list-models` |
| Builder | `capme-builder` | `claude-sonnet-5.5` (1.30x) | same |
| Builder model, vanilla arm | `capme-vanilla-baseline` | `claude-sonnet-5.5` | same |
| Arbiter | `capme-arbiter` | `claude-opus-5.5` (2.00x) | same |

All three IDs are different, so Req 24.35 is satisfied on identifiers. The per-agent `model` field exists in the schema. "Medium" effort has no agent field: use `--effort medium` on `kiro-cli chat` or the picker (TODO(verify)).

## Enforcement table

Labels: **native** = a `permissions.rules` entry the agent runtime evaluates. **advisory** = prompt text only. **enforced elsewhere** = a hook, gate or pipeline check (not yet installed).

### capme-verifier-compiler
| Restriction | Label | Notes |
|---|---|---|
| Write only under `tests/properties/` | native | `fs_write` allow plus deny on everything else |
| Tools limited to read and write | native | `tools` field; no shell, web or MCP |
| Cannot read `verification/` or `tests/unit/` | native | `fs_read` deny. Covers the file-read tool only |
| Read only requirements.md, design.md and the task's stubs | advisory | Stubs live in `src/`, so `src/` cannot be denied. Prompt text only |
| Write only to this task's `<lang>/<task id>/` directory | advisory | A glob cannot know the task id |
| Hash lock on the harness | enforced elsewhere | `lock_harness`, `run_locked_harness` |
| Block Builder writes to `tests/properties/` | enforced elsewhere | PreToolUse hook (Req 24.40), not installed |

### capme-builder
| Restriction | Label | Notes |
|---|---|---|
| Write `src/` and `tests/unit/` | native | `fs_write` allow |
| Deny `tests/properties/`, `verification/`, `.kiro/` | native | `fs_write` deny; deny wins over allow |
| `transport/` only for `transport-layer` tasks | native (ask) + advisory | The rule cannot read task tags, so it prompts. You must approve only on tagged tasks |
| `src/capme_verification/` only for `verification-layer` tasks | native (ask) + advisory | Same limit |
| Shell commands can write anywhere | **not restricted** | `shell` is available and not path-scoped here. A shell command could write outside the rules |
| Out-of-scope diff makes the task FAILED | enforced elsewhere | PostTaskExec diff check (Req 24.24), not installed |
| No LLM calls from hooks or MCP | advisory | Prompt text and design rule |

### capme-vanilla-baseline
| Restriction | Label | Notes |
|---|---|---|
| Write only `verification/vanilla/**` | native | `fs_write` allow plus deny on everything else |
| Cannot read `tests/`, other `verification/` paths, `DISPUTE_RESOLUTION.md` | native (file-read tool only) | `shell` can still read these with `cat`, `git show` and similar |
| Cannot read the property IR, run output, log, gate file | native partly | Paths under `verification/` are denied. Langfuse traces are not files here |
| Reads only the Pre_Fix_Snapshot version of `src/` | advisory | The agent reads the working tree. The pipeline's restricted view (design.md) is not applied to a Kiro agent |
| Arbiter changes hidden | advisory | Arbiter edits under `tests/` are denied by path; changes to `design.md` are not hidden |
| Vanilla results never change gate status | enforced elsewhere | Req 26.7 (PostTaskExec) |

### capme-arbiter
| Restriction | Label | Notes |
|---|---|---|
| Write only `tests/**`, spec `design.md`, `DISPUTE_RESOLUTION.md` | native | `fs_write` allow plus deny |
| Never write `src/` or `requirements.md` | native | `fs_write` deny |
| Only one MCP tool | native | `tools` field and `mcp` allow rule |
| Must finish by calling `record_arbiter_resolution` | advisory | Prompt text. The task stays ARBITRATING until the tool accepts a resolution |
| Changes must match the resolution | enforced elsewhere | `record_arbiter_resolution` checks the changed files |
| BOTH discards edits under `tests/properties/` | enforced elsewhere | PostTaskExec (Req 24.28) |

## Limitations

- **This is not a sandbox.** Custom-agent permissions are rules inside the Kiro agent. They are not an operating-system sandbox, and design.md says so in "Barrier enforcement and its limits": agents run with the user's filesystem permissions.
- A `shell` tool can bypass file-path rules. The Builder and Vanilla agents have `shell` because they must run tests. The Verifier has none.
- Deny rules block the file tools. They do not remove a file from the agent's knowledge if it was already in context.
- The glob base directory (workspace root or working directory) is not documented. **Not yet tested.**
- Resources: Kiro limits resource files to 50,000 characters each. `requirements.md` and `design.md` are far larger, so agents read them with search and partial reads. Only the small steering files are listed as resources.
- Violations are detected after the fact by the hooks, not prevented.
- Hooks and `.kiro/settings/mcp.json` do not exist yet (tasks.md task 3), so `capme-arbiter`'s MCP tool will not resolve until then.

## Load check

What I could check without running a model session:

- `kiro-cli agent validate --path` in 3.1.0 parses **JSON only** and rejects Markdown agents ("Json supplied ... is invalid"). That is a limit of the validator, not a finding about these files.
- `kiro-cli agent list` shows only JSON agents. A minimal Markdown probe agent (in a scratch directory, since removed) was also not listed. Documented cause: the default engine is `v2`, and `--agent-engine v3` exists.
- Nothing has been confirmed to load. **NOT YET MEASURED.**

## Differences from the brief
- The Arbiter `includeMcpJson: true` brings in the workspace MCP config so the server is not registered twice. Whether that default matches your intent is TODO(verify).
- The Verifier gets no MCP tools. `lock_harness` is run by the hook or workflow after it finishes.
