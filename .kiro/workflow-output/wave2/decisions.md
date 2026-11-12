# Wave 2 decisions

## D-1. kiro-cli engine and launch flags (Step 0), 2026-11-12

**Decision:** option (a), v3 only. Approved by the user on 2026-11-12. Phone and voice approval of agent actions is a must-have, so CAPME stays the ACP client.

### Flags
| Flag | Design before | Engine effect (kiro-cli 3.2.1) | Now |
|---|---|---|---|
| `--model` | passed when `kiro_model` set | v2 only: switches to v2 silently, rejected with `--agent-engine v3` | not passed; `session/set_config_option {configId:"model"}` |
| `--agent` | passed when `kiro_agent` set | v2 only (help text) | not passed; applied as the session mode |
| `--effort` | not used | v2 only (help text) | not passed |
| `--trust-tools` | passed with `trusted_tools` | v2 only: plain run lost `replayMarking`; rejected with `--agent-engine v3` | not passed; Permission_Bridge auto `allow_once` |
| `-a` / `--trust-all-tools` | banned | v2 only | still banned |

**Engine:** v3, pinned. The argv is exactly `kiro-cli acp --agent-engine v3`.

### Reasoning
- Option (b), pinning v3 and keeping the flags, is impossible. `kiro-cli acp --agent-engine v3 --trust-tools=fs_read` and `... --model claude-haiku-5.5` both exit at once with "the following arguments are not supported with --agent-engine=v3" (probed 2026-11-12, handshake only).
- Option (c), v2 when flags are set, loses `_meta.kiro.replayMarking` (Req 4.7) and the Kiro modes (Req 4.3), and needs two `rawInput` mappings.
- On v3 everything can be set over ACP after `session/new`. `configOptions` has `model` (default `auto`), `autopilot` (`on`/`off`, default `on`) and `mode`, and agents are listed as modes. Trust moves into the Permission_Bridge, which CAPME controls.

### Facts recorded (kiro-cli 3.2.1, v3, model claude-haiku-5.5, autopilot on; supplied by the user's session)
- Reads do not ask permission.
- A file write and a shell command each send `session/request_permission` with the options `allow_once`/`accept`, `allow_always`/`always-accept`, `reject_once`/`reject` and `reject_always`/`always-reject`.
- With autopilot `off`, an extra turn-level "Review changes" request (`allow_once`/`reject_once`) follows the write.
- NOT YET MEASURED: how a permission request times out, what `allow_always` does to later requests, and whether config set before `session/load` survives the load.
- The task 2.1 `--trust-tools=@probe/probe_echo` test ran on v2, because it passed no `--agent-engine`.

### Design choices made with this decision
- `autopilot` is always set to `on`, so each action arrives as its own request. A stray "Review changes" request maps to OTHER (HIGH_CRITICAL).
- `kiro_agent`, when set, is the wanted mode in place of `kiro_mode`, validated against `modes.availableModes`.
- If `kiro_model` is not among the advertised `model` options, or setting it fails, the model is not set. Notice AGENT_MODEL_UNAVAILABLE is sent and the session continues on the Kiro default.
- The read-only tool table is exactly the three `@capme-sources/...` Span_Tool tools. Kiro's built-in `read_file` is excluded, because outside-workspace reads can reach secret files.
- Trust key: `@{serverName}/{toolName}` from `_meta.kiro.mcpTool.identity`. It counts only with `consent.capability == "mcp"` and a matching `consent.resource`.
- The bridge never sends `allow_always` or `reject_always` (Req 9.7, Property A11 unchanged).

### Files changed
**requirements.md** (user-approved edit; only these lines):
- line 96, Glossary `Trusted_Tools`: no longer "passed to `--trust-tools`"; now the tools the Permission_Bridge auto-answers `allow_once`.
- line 137, Req 3.2: the bare argv `kiro-cli acp --agent-engine v3`; none of `--model`, `--agent`, `--effort`, `--trust-tools`, `--trust-all-tools`, `-a`; model and autopilot set by `session/set_config_option`; agent applied as the mode; trusted tools answered `allow_once` without a HITL_Proposal and recorded.
- line 244, Req 9.4: exception for Trusted_Tools requests answered under Req 3.2.

**design.md** was edited for this decision, in these sections:
- A2 Kiro_ACP_Backend: argv builder, the new "Amendment 2026-11-12: engine v3 only" paragraph with the facts, the read-only table and trust key paragraph, and handshake step 3 (model, autopilot, mode).
- A6 Permission_Bridge: new paragraph "Trusted read-only requests".
- Property A10: allows `allow_once` for a committed `trusted_tools` decision; validates gains Req 3.2.
- Property A29: argv is exactly `[bin, "acp", "--agent-engine", "v3"]`.
- Error Handling table: new row AGENT_MODEL_UNAVAILABLE.

**acp-spike.md**: the line-25 "no model option" note corrected; the task 2.1 Engine row and `--trust-tools` row corrected (measured on v2); the line-69 read-shape note marked as v2.

**Not edited:** tasks.md, tests/unit/python/test_kiro_acp_facts.py.

### Follow-ups
- **Task 10 Builder:** `tests/unit/python/test_kiro_acp_facts.py::test_trust_tools_value_for_an_mcp_tool_is_at_server_slash_tool` (and `kiro_acp_probe.scenario_trust`) tests v2-only behaviour. Replace it with a v3 test: launch `kiro-cli acp --agent-engine v3`, call an MCP tool, assert a permission request with `consent.capability == "mcp"`, a `consent.resource` of `probe/probe_echo` and `mcpTool.identity` `{serverName: "probe", toolName: "probe_echo"}`. Optionally assert that `kiro-cli acp --agent-engine v3 --trust-tools=x` and `... --model x` exit non-zero. Also add `--agent-engine v3` to `kiro_acp_probe.ACP`. `tool_table.READ_ONLY_TOOLS` holds the three `@capme-sources/...` names only.
- **Task 11 (11.1 Verifier, 11.2 Builder):** argv and Property A29 tests follow the amended A2. The handshake implements step 3 (model, autopilot, mode/agent) and AGENT_MODEL_UNAVAILABLE. Refresh the 11.x spec slices after this edit.
- **Task 18 (18.1 Verifier, 18.2 Builder):** the Permission_Bridge needs the read-only auto-answer path (A6 "Trusted read-only requests") and the amended Property A10. Property A11 must still hold.
