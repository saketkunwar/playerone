# Feature 11 follow-up (tasks 11.1-11.3, capme-agent-frontend)

## Gate
- 11.2 was ARBITRATING (3 failures, test_child_environment_is_scrubbed). The Arbiter had re-locked the harness.
- Reran `capme_step.py pre` (attempt 4, base 4ea143beca6f), then `post` capped at MemoryMax=4G.
- Result: PASSED (gate.json status PASSED, stop true). The attempt number rose from 3 to 4.
- Only 11.2 was checked: no other task I looked at was ARBITRATING. I did not scan every task in gate_status.json.

## Criteria cited only by 11.2 (b), compared with 11.1 (a): 3.1, 3.6-3.14, 4.3, 4.6, 4.7
(11.1 cites 3.2-3.5 and 3.15.) The existing unit tests are `tests/unit/python/test_kiro_backend_flow_unit.py` and `test_agent_models_backend_fakeagent_unit.py`. I read the flow file. For the fakeagent file I read only the test names. I did not run them.

## Work for a Builder: missing unit tests (src/ and tests/unit/ only)
New file with a distinctive basename: `tests/unit/python/test_kiro_backend_criteria_unit.py`. It reuses the `_backend`, `_project` and `Sink` helpers and the fake agent.

- 3.1: assert the child has cwd == Project_Root and its own process group (os.getpgid(child.pid) != os.getpgid(0)).
- 3.6: record the `initialize` params the fake agent receives. Assert protocolVersion == 1 and fs.readTextFile, fs.writeTextFile and terminal all false.
- 3.7: the version mismatch is covered. Missing: no initialize response within 30 s gives AGENT_UNAVAILABLE and the child is stopped. Make the timeout injectable, or monkeypatch it small. Also assert the session is FAILED and a notice is emitted.
- 3.8: missing: the child exits before initialize completes, and "no user logged in" output. Each gives AGENT_UNAVAILABLE, with notice text naming the fix (install kiro-cli, or `kiro-cli login`). Only the missing binary is covered today.
- 3.9: only MESSAGE_CHUNK, STATUS and RAW are tested. Add agent_thought_chunk -> THOUGHT_CHUNK, plan -> PLAN, tool_call -> TOOL_CALL, tool_call_update -> TOOL_CALL_UPDATE, turn_completion and session_usage -> USAGE.
- 3.10: assert the PERMISSION_REQUEST payload carries the request id, the toolCallId, title, kind, rawInput, locations and content, the options (optionId, kind), and `_meta` unchanged. The current test checks only that the event kind appears.
- 3.11: assert the backend wrote a JSON-RPC error with code -32601 and the same id (77) for the `fs/read_text_file` request. Today only the RAW event is checked.
- 3.12: assert stderr goes to the session log after redaction. Assert at most 20 redacted lines are shown to the user, and only when the child exits unexpectedly (not on a normal close). Only the ring is tested today.
- 3.13: fewer than 20 bad lines are logged redacted and ignored. A valid line resets the consecutive count (19 bad + 1 good + 19 bad does not crash). The 20th consecutive bad line makes the session crash under Req 19.1 (check at the backend level, not only AcpConnection.on_closed).
- 3.14: assert the turn is NOT cancelled by the stall (no session/cancel is sent). Assert the stall timeout is validated to the range 30-3600 s, with default 300.
- 4.3: assert `kiro_mode` is applied before the first prompt (order of set_mode and prompt on the fake agent). Assert the rejection notice names the advertised modes. Today only ValueError is checked.
- 4.6: assert a pending permission request is handled under Req 9.9 when the turn is cancelled. Check against the spec slice whether "stop and clear" belongs to the gateway or to the backend.
- 4.7: assert session/load is sent with the `backend_session_id`, and that the child is spawned when it is not running. Replay suppression is covered.

## Vanilla suite (11.3)
NONE to run. `verification/vanilla/capme-agent-frontend/11.2/` does not exist. Task 11.3 is still `[ ]`, and no f11 builder output or "not done" notes exist yet under `.kiro/workflow-output/`. The vanilla step has not run. Failing vanilla tests: NOT YET MEASURED. The old `verification/vanilla/11.2/` belongs to the capme-engine spec, not this feature, so I did not run it.
