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
- `session/new` returns `sessionId`, `modes`, `configOptions`. Modes include `vibe` (default), `spec`, `quick-spec`, `bug-fix`, `plan`, `autonomous`, plus user agents. Config options: `mode`, `memoryReflection` (off), `autopilot` (on), `contentCollection` (enabled). No model option is exposed; the model is set by `--model` at launch.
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
