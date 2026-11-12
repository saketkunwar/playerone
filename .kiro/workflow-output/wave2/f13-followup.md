# Feature 13 follow-up (13.1-13.3, capme-agent-frontend)

## Gate
capme-agent-frontend/13.2: PASSED in gate_status.json and in .kiro/workflow-output/capme-agent-frontend/13.2/gate.json. The log shows attempts 1 and 2 for 13.2, so the attempt number rose. No task of this spec is ARBITRATING. No rerun was needed.
Harness collection defect: none seen. Known gap stays: no collect-only step between Verifier and Builder.

## Missing unit tests (criteria cited only by 13.2, no test in tests/unit/python)
Existing gateway unit file: tests/unit/python/test_agent_gateway_lifecycle_unit.py. It has 2 tests and covers 4.2 (80-char title), 4.8 (manual suspend), 4.9/4.11 (close, list of one) and 18.4/18.6 only.
- 4.1: record fields and L3 persistence before the first prompt. No test.
- 4.2: backend-reported title (set_backend_title) overriding the prompt title. No test.
- 4.4: one turn at a time, FIFO queue. No test.
- 4.5: PROMPT_QUEUE_FULL at 5 queued. No test.
- 4.6: cancel, "stop and clear" versus plain stop, pending permissions on cancel. No gateway test (see carried item 1).
- 4.7: gateway resume of a SUSPENDED session. Only incidental, and replay not appended is not tested at gateway level. Backend load is covered in test_kiro_backend_criteria_unit.py.
- 4.8: idle-timeout timer firing. No test (only manual suspend).
- 4.9: close cancels a running turn. No test.
- 4.10: delete removes records, `delete_in_kiro` flag honoured. No test.
- 4.11: ordering newest first. Only a one-element list is tested.
- 4.12: session exclusivity invariant over operation sequences. No unit test (the property harness may cover it).
- 16.1 and 16.2: fan-out to several subscribers, prompts from several clients into one queue. No test.
- 18.5: memory-capped systemd scope is a backend criterion. Not checked in tests/unit/python gateway tests; not confirmed in the backend tests.
- 19.6: session continues when a client disconnects, and catch-up. No test.
Covered by unit tests: 18.4 (AGENT_LIMIT_REACHED), 18.6 (LOW_MEMORY).

## Carried items from t13-builder-notes.md: BOTH UNDONE
1. Req 4.6 / 9.9: `AgentGateway.cancel` (src/capme/agent/gateway.py) does not touch pending permissions. There is no "permission" handling in gateway.py, so the gateway does not handle a pending permission request on cancel. There is no gateway unit test either. (test_kiro_backend_criteria_unit.py::test_pending_permission_answered_cancelled... covers the backend only.)
2. Req 3.4: `validate_trusted_tools` is defined in src/capme/agent/tool_table.py but is not called from src/capme/agent/projects.py or the gateway. No unit test exists.

## Builder "not done" notes
Only the two carried items above were found in the notes file. No separate 13.2 Builder note exists in .kiro/workflow-output (only gate.json). No vanilla "not covered" notes were found for 13.2 (the vanilla dir holds only the test file).

## Vanilla suite
Present: verification/vanilla/capme-agent-frontend/13.2/test_gateway_vanilla.py (53 tests).
- Run as is (capped 4G): 52 failed, 1 passed. Every failure has the same cause: "async def functions are not natively supported". The suite has no `@pytest.mark.asyncio` markers, and the repo runs pytest-asyncio in strict mode.
- Run with `-o asyncio_mode=auto`: 53 passed. There are no spec-level assertion failures.
- Action: the vanilla suite needs the asyncio marker (or a module-level `pytestmark = pytest.mark.asyncio`) to run under the repo config. The Builder must not edit verification/. The vanilla agent or the user fixes it. This is not a src/ defect.

## Verdict
13.3 should NOT be ticked until the two carried items are implemented with unit tests, the missing unit tests above are added, and the vanilla suite runs unmodified without the asyncio_mode override.
