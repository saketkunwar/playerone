# Spike: kiro-cli over the Agent Client Protocol (ACP)

Date: 2026-11-11. kiro-cli 3.1.0. Script: `.agents/tasks/agent-frontend-spike/acp_spike.py`. Raw message log: `.agents/tasks/agent-frontend-spike/acp_log.json`.

Method: spawn `kiro-cli acp` in an empty scratch directory (`/tmp/acp-spike`) with no `--trust-*` flags, speak newline-delimited JSON-RPC 2.0 on stdio. Client capabilities sent: `fs.readTextFile=false`, `fs.writeTextFile=false`, `terminal=false`. Two prompts in one session. Turn 1: "Reply with exactly the word: ready. Do not use any tools." Turn 2: "Create a file named hello.txt containing the word hi." The client answered the permission request with `reject_once`. Run under `systemd-run --user --scope -p MemoryMax=4G`.

One run only. Timings are single samples, not distributions.

## Measured

| Item | Value |
|---|---|
| `initialize` round trip | 1.29 s |
| `session/new` round trip | 2.25 s |
| Turn 1, prompt sent to first text chunk | about 6.9 s (Kiro-reported turn `elapsedTime` 5,253 ms) |
| Turn 1 total | 6.97 s |
| Turn 2 total (one tool call, rejected) | 10.08 s |
| Credits | 0.078 (turn 1), 0.101 (turn 2), reported in `session_info_update` |
| File written after reject | no (`hello.txt` absent) |

## Protocol facts observed

- `initialize` returns `protocolVersion: 1`, `loadSession: true`, prompt capabilities `image` and `embeddedContext`, MCP capabilities `http` and `sse`, session capabilities `list`, `close`, `delete`, `fork`. Auth methods: AWS Builder ID, AWS IAM Identity Center.
- Kiro extensions in `_meta.kiro`: checkpoints, session list, policy notifications, and extension methods including `_kiro/session/history`, `_kiro/session/export`, `_kiro/session/compact`, `_kiro/workflow/*` (new, invoke, inspect, pause, cancel, resume, list), `_kiro/memory/*`.
- `session/new` returns `sessionId`, `modes`, `configOptions`. Modes include `vibe` (default), `spec`, `quick-spec`, `bug-fix`, `plan`, `autonomous`, plus user agents. Config options: `mode`, `memoryReflection` (off), `autopilot` (on), `contentCollection` (enabled). No model option is exposed; the model is set by `--model` at launch. **Correction (2026-11-12): this was wrong.** On kiro-cli 3.2.1 (v3 engine), `configOptions` includes a `model` select (default `auto`), and `session/set_config_option {configId: "model", value}` sets it. `--model` is v2-only.
- `session/update` kinds seen: `agent_message_chunk` (text, streamed in pieces), `tool_call`, `tool_call_update`, `session_info_update`, `config_option_update`, `available_commands_update`.
- `session_info_update._meta.kiro.kind` values seen: `focus_update` (status `in_progress`, `waiting_on_user`, `idle`), `turn_start`, `turn_end`, `turn_completion` (credits, elapsed time, tools used), `session_usage`, `context_usage`, `pendingInteraction`, `interaction_resolved`, `user_message_id_assigned`.
- A file write arrives as `tool_call` with `kind: "edit"`, `rawInput: {path, text}`, `locations`, then a `session/request_permission` request from the agent with options `allow_once`, `allow_always`, `reject_once`, `reject_always` and `_meta.kiro.consent {capability: "fs_write", resource, workspaceRoot}`. The write did not happen until answered, and did not happen after `reject_once`. The failed `tool_call_update` carried `content: [{type: "diff", path, newText}]`.
- The permission request came even though `autopilot` was `on`.

## Not tested

- `session/load` (resume), `session/cancel`, shell command execution, MCP servers passed in `session/new`, reads outside the workspace, plan updates, thought chunks, crash behaviour, behaviour with `--trust-tools`.
- Whether any tool runs without a permission request. Only `fs_write` was exercised.
- Latency distribution; only one sample.

## Consequences for the requirements

1. The permission request can be mapped one-to-one onto a HITL_Proposal, and the deterministic risk gate can answer it. Write content is available before execution, so the approval view can show the real diff.
2. Kinetic voice cannot wait for the agent: about 7 s for a one-word reply. CAPME must acknowledge locally and report progress.
3. CAPME cannot sandbox kiro-cli. It can gate what kiro-cli asks about and detect, after the fact, tool calls that changed things without asking.
4. Credits and context usage are reported per turn, so budgets can be enforced from the stream.
5. Kiro modes (`spec`, `plan`, `bug-fix`) and workflows are reachable over ACP, so CAPME can drive spec-style project work, not only chat.

## Task 2.1 results (2026-11-12, kiro-cli 3.2.1)

Probe: `tests/unit/python/kiro_acp_probe.py`. Tests (marker `kiro`): `tests/unit/python/test_kiro_acp_facts.py`, 8 passed in 162 s. All runs in temporary git repositories; every permission request answered `reject_once` unless stated. Single samples, not distributions.

| Question | Answer |
|---|---|
| Engine | Plain `kiro-cli acp` runs the v3 engine. `--model`, `--agent`, `--effort`, `-a`/`--trust-all-tools` and `--trust-tools` are "v2 engine only". Without `--agent-engine`, any of them silently switches to v2 (no `replayMarking`, no Kiro modes). With `--agent-engine v3` they are rejected at startup (checked 2026-11-12). CAPME runs `kiro-cli acp --agent-engine v3` with no other flags (design A2 amendment). |
| `session/load` replay marking | Replayed `user_message_chunk`, `agent_message_chunk`, `tool_call`, `tool_call_update` and the `turn_start`/`turn_end` `session_info_update` carry `_meta.kiro.replay: true`. `config_option_update`, `available_commands_update` and some `session_info_update` are NOT marked. Live updates after the load are never marked. 4 updates arrived AFTER the `session/load` response (kinds not recorded). Load took 2.3 s. Context survived: the agent recalled a code word from the first run. |
| `session/cancel` (running) | `stopReason: "cancelled"` on the `session/prompt` response, 0.04 s after the notification. |
| `session/cancel` (permission pending, unanswered) | `stopReason: "cancelled"` in 0.03 s. No permission answer is needed. Nothing was written. The session answered the next prompt. |
| Shell command asks permission | Yes. `consent.capability: "shell"`, `_meta.kiro.command` holds the command, `tool_call.kind: "execute"`, `rawInput: {command, description, run_in_background[, cwd]}`. Autopilot was on. |
| Delete | Version-dependent. Spike (2026-11-12): own tool, `kind: "delete"`, `rawInput: {targetFile, explanation}`, `locations`, `consent.capability: "fs_write"`, `toolId: "delete_file"`. kiro-cli 3.3.0 (checked live 2026-11-15, `test_kiro_acp_facts.py`): the delete arrives as a shell command, `kind: "execute"`, `consent.capability: "shell"`. Handled since 2026-11-16 (`autonomy.shell_file_effects`, tests in `tests/unit/python/test_shell_delete_hardstop_unit.py`): shell `rm`, `unlink`, `mv` and `find ... -delete` / `-exec rm` are parsed, operands and find start paths are resolved through realpath (symlinks), and a delete or move touching a Critical_Scope or outside the Project_Root is a hard stop like an `fs_write` there, in every autonomy level. A command word built by expansion (`$A`, `$(...)`, backticks, `eval`, `source`) or another unparseable possible delete is unsafe and asks, never auto-allowed. Both delete shapes are classified as FILE_DELETE. |
| Move | No move tool. The agent ran `mv a.txt b.txt` through the shell tool (`kind: "execute"`, capability `shell`). |
| Fetch | `kind: "fetch"`, `rawInput: {url, mode}`, `consent.capability: "web_fetch"`, `resource` is the host. Asks permission. |
| Write | `kind: "edit"`, `rawInput: {path, text}`; the failed update carries `content: [{type: "diff", path, newText}]`. `consent.capability: "fs_write"`. |
| Read | In the workspace: no permission request, no trust flag needed. Outside the workspace: `consent.capability: "fs_read"` request (`toolId: "read_file"`), rejected here. |
| Permission options | Always `accept` (allow_once), `always-accept` (allow_always), `reject` (reject_once), `always-reject` (reject_always). Never send an `always-*` option. |
| `mcpServers` in `session/new` | A stdio server works. The model first loads the tool (a `Tool Load` call), then calls it. Tool title `@probe/probe_echo`, `kind: "other"`, `_meta.kiro.serverName`. |
| MCP permission | Asks. `consent: {capability: "mcp", resource: "probe/probe_echo"}`, `toolId: "mcp_probe_probe_echo"`, `mcpTool.identity: {serverName, toolName}`. |
| MCP output in `tool_call_update` | Yes: `rawOutput: {response, message}` and `content[0].content.text` hold the tool result. |
| `--trust-tools` value syntax | **Measured on the v2 engine** (the run passed no `--agent-engine`, so `--trust-tools` switched it to v2); it does not apply to CAPME, which runs v3 only. On v2, `--trust-tools=@probe/probe_echo` ran the MCP tool with 0 permission requests, `--trust-tools=mcp_probe_probe_echo` hung for 120 s, and the built-in names `fs_read` and `read` were accepted. On v3, trust is implemented by CAPME's Permission_Bridge (design A6). |
| Mode setter | Both work. `session/set_mode {sessionId, modeId}` answers `{}` and then a `config_option_update` with the new mode arrives. `session/set_config_option {sessionId, configId: "mode", value}` answers with the full `configOptions`. An unknown value is NOT an error: the mode falls back to `vibe` (both methods). |
| `systemd-run --user --scope` | Keeps the stdio pipes. Handshake and a prompt worked; the child's cgroup ends in `.scope`. |

With `--trust-tools` set (that is, on v2), a read call looked like `rawInput: {operations: [{mode: "Line", path, limit}]}` and the title `Reading README.md:1-1`, against `rawInput: {path, offset, limit}` and title `Read File` without it. So `rawInput` keys depend on the engine.

### Consequences for the design

1. The Permission_Bridge must classify from `_meta.kiro.consent.capability` (`fs_write`, `shell`, `web_fetch`, `fs_read`, `mcp`) and `kind`, and use `rawInput` only for display and the diff. Do not key on `rawInput` shapes: they differ by engine.
2. A shell request is the only way a move or a rename arrives. A shell command can do anything, so every `shell` request needs its own risk floor; "move" and "delete" cannot be told apart from the other shell commands by `kind`.
3. Reads inside the project never ask. The read-only tool table is a trust list for outside-workspace reads and the Span_Tool, not a gate for in-workspace reads.
4. Replay: use `_meta.kiro.replay` (Kiro advertises `replayMarking`). Do not rely on "everything before the load response". Credits must be counted only from updates that are not marked and that arrive after the load response; the unmarked `session_info_update` during replay may repeat earlier turn credits (NOT checked).
5. Cancel needs no permission answer. The gateway can send `session/cancel` and treat the prompt response `cancelled` as the end of the turn.
6. Mode: use `session/set_mode`, then confirm the `config_option_update` carries the wanted mode. Validate the mode against `modes.availableModes` before sending, because the agent never rejects a bad one.

## Task 2.2 results (Muse, 2026-11-12)

Probe: `tests/unit/python/muse_probe.py`. Tests (marker `muse`): `tests/unit/python/test_muse_facts.py`, 2 passed. Key from `~/.config/muse/auth.json` (`providers.meta.api_key`, file mode 0600); the key was never printed. Base URL `https://api.meta.ai`, model `muse-spark-1.3`, `anthropic` SDK 0.104.1, prompt "Reply with exactly the word: ready.".

| Item | Value |
|---|---|
| Streaming through `messages.stream` | Works. Event kinds: `message_start`, `content_block_start`, `content_block_delta` (`TextDelta`), `content_block_stop`, `message_delta`, `message_stop`. One `text` block, `stop_reason: end_turn`. |
| Time to first token | 2.1 s (single sample). The whole reply took 2.1 to 2.8 s. |
| Usage | `usage.input_tokens` 16, `usage.output_tokens` 106 to 148 for the one-word answer. The output count includes hidden reasoning that is not delivered. |
| Small `max_tokens` | With `max_tokens=32` the reply was EMPTY and `stop_reason: max_tokens`: the hidden reasoning used the whole budget. Use a large `max_tokens` (the design default 4096 is fine). |
| Non-streaming `messages.create` | Works too (1.8 to 2.3 s). The Chat Completions fallback was not needed and not tested. |
| Bad key | `anthropic.AuthenticationError`, HTTP 401, no `Retry-After` header. |
| 403, 429, 5xx | NOT tested (no way to trigger them safely). The mapping in design A19 rests on the SDK's exception classes only. |

## Task 18.1 results (Policy_Profile facts, 2026-11-14, kiro-cli 3.3.0, v3 engine)

Probe: `tests/unit/python/kiro_policy_probe.py`. Tests (marker `kiro`): `tests/unit/python/test_kiro_policy_facts.py`, 4 passed, run one at a time with `CAPME_KIRO_TEST_MODEL=claude-haiku-5.5` under `systemd-run --scope -p MemoryMax=4G`. Profiles were generated JSON files `~/.kiro/agents/capme-probe-<uuid>*.json` (shape of design A25: `name`, `tools`, `includeMcpJson`, `prompt`, `permissions.rules[]` with `capability`, `match`, `exclude`, `effect`); every run deleted its files (checked: none left). Every permission request was rejected, so nothing was approved. Each result is from ONE run (single sample); the model is Haiku, so wording of the agent's text varies.

| Fact | Result |
|---|---|
| Generated JSON profile in the global `~/.kiro/agents/` | Listed in `session/new` `modes.availableModes` (written before `session/new`); `session/set_config_option {configId: "mode", value: <name>}` answered `currentValue` = the name. |
| Re-read of a changed profile | YES, and WITHOUT re-selection. Rules v1 allowed `shell` `echo *`; the file was rewritten (same name) to drop it. The next `echo` already sent a `shell` permission request, with no re-select. Re-selecting the same value, and `vibe` then back, gave the same result (ask). NOT checked: whether the new rules are read at the prompt or when the file changes; whether a rewrite that ADDS an allow rule is also picked up (only the removal was tested); a profile that is made invalid. |
| `effect: ask` | EXISTS. The profile `fs_write` allow `<root>/**` plus `fs_write` ask `<root>/asked/**` was listed and applied; a write to `asked/c.txt` arrived as an `fs_write` permission request, a write to `plain/d.txt` was allowed with none. So `ask` is accepted and wins over the wider allow. |
| `exclude` on an `fs_write` allow rule | WORKS. Allow `<root>/**` with `exclude` `<root>/secret/**`: write to `ok/a.txt` ran with no request; write to `secret/b.txt` arrived as an `fs_write` permission request (rejected, file not created). |
| Absolute globs | `<root>/**` matched files under the repo (above). |
| Relative globs | Anchored to the session `cwd` (the repo): allow `rel/**` let `<repo>/rel/c.txt` through with no request. The same relative path under another directory (`<tmp>/outside/rel/d.txt`) and a non-matching path in the repo (`other/e.txt`) both asked. Caveat: writes outside the workspace may ask regardless of rules (not separated); the proof of anchoring is the in-repo match plus the non-match elsewhere. NOT checked: a `cwd` that differs from the folder `session/new` gets, `~` and `..` in globs. |
| Allowed actions still arrive as events | YES. The allowed write arrived as `tool_call` (`kind: "edit"`, `rawInput {path, text}`) and `tool_call_update`; the allowed `echo` as `kind: "execute"`, `rawInput {command, description, run_in_background}`. No `session/request_permission` for them. |
| Timeout of an unanswered `session/request_permission` | NO timeout seen in 650 s (10 min 50 s). The request arrived, was left unanswered, the prompt did not end, nothing was written, only `_kiro/*` notifications came. Then the turn was cancelled by `session/cancel`. NOT measured: any wait longer than 650 s. Max_Hold values up to 1440 min (Req 25.14) are therefore NOT VERIFIED against kiro-cli; the gateway must not rely on kiro-cli to time out or to stay waiting. |

### Consequences for 18.3
1. The profile design of A25 stands: global JSON file, `exclude` on the `fs_write` allow rule, absolute globs. The fallbacks (an `ask` rule, or no `fs_write` allow) are not needed; `effect: ask` could also be used for `critical_scopes` instead of `exclude`.
2. Re-reading works without a restart, so the "restart the child on autonomy change" fallback is not needed. Still re-select and check `currentValue` as Req 25.2 says, and send no prompt if the check fails.
3. Keep the approach of fail-closed on a hold longer than what was measured: if the child dies or the connection drops while a request is pending, resume (Req 4.7) and ask again.
