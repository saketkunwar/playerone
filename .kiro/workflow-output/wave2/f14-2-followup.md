# Wave 2 follow-up: feature 14 python part (14.1, 14.2)

## Gate
- capme-agent-frontend/14.2: PASSED in gate.json and gate_status.json (consecutive_failures 0). No task is ARBITRATING. No re-run needed.
- Harness collection defect: none seen. The known gap (no collect-only step between Verifier and Builder) was not hit here.

## Missing unit tests per criterion
(b)-only criteria (14.2 cites, 14.1 does not): 6.4, 9.11, 16.3.
- 6.4: covered (`test_hitl_null_message_needs_agent_session` in tests/unit/python/test_agent_wire_events_unit.py: null message_id rejected without agent_session_id, accepted with it). Not tested: the optional `action` field on hitl.request. Minor.
- 9.11: partly covered (`test_withdraw_and_desk_open`: withdrawal goes to the 2 other desktops, the answering phone gets nothing). Not tested: the 1 s bound, and a client of a different session not receiving the withdrawal. Minor.
- 16.3: covered (`test_withdraw_and_desk_open`: `desk.open` goes only to DESKTOP clients, count 2).
- Listed as NONE for blocking gaps; the minor items above are optional.

No Builder "not done" note and no vanilla "not covered" note exist for 14.2 (.kiro/workflow-output/capme-agent-frontend/14.2/ holds only gate.json).

## Vanilla suite
verification/vanilla/capme-agent-frontend/14.2/ exists (conftest.py, test_agent_events_vanilla.py).
Run once, capped 4G, with the default config: 9 failed, 34 passed. All 9 are async tests with no asyncio marker and no `asyncio_mode`, so pytest-asyncio (installed) runs them in strict mode. The failure text is "async def functions are not natively supported":
- test_coalescer_rate_limit_and_order
- test_coalescer_non_chunk_flushes_buffer_first
- test_coalescer_aclose_flushes
- test_withdraw_skips_answerer
- test_withdraw_tolerates_failing_client
- test_desk_open_only_desktops
- test_desk_open_no_desktops
- test_subscribe_replays_from_seq_in_order_then_live
- test_load_stored_events_parses_rows

With `-o asyncio_mode=auto`: 43 passed. So the failures come from the vanilla suite, which has no `pytest.mark.asyncio` and no config. The implementation is not at fault. I did not edit the vanilla suite (it is a spec test). To get a clean run, the vanilla step should add `pytestmark = pytest.mark.asyncio` or run with `-o asyncio_mode=auto`. This is not a Builder follow-up for src/.

Suite missing: no. 14.5 may be ticked once the vanilla step either marks the tests or the runner passes `asyncio_mode=auto`.
