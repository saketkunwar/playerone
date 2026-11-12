# f14-4 follow-up (audit of 14.4 (b) vs 14.3 (a))

Gate: no task ARBITRATING; 14.4 PASSED at attempt 5 (from the regate step). 14.2 Python vanilla suite, default config, no flags: 43 passed. No failing 14.4 vanilla tests (TS 32 pass, Kotlin 22 pass). No Builder 'not done' notes were given. Harness collection defects: none reported.

Unit-test gaps for criteria cited only by 14.4 (6.4, 9.11):

1. Req 6.4, Desktop: no unit test and no implementation. `/home/saket/playerone/src/desktop/src/agent/wire.ts` `payloadValid` has no `hitl.request` case (falls to `default: true`), so it never rejects `message_id: null` without `agent_session_id`. No file in `/home/saket/playerone/tests/unit/desktop/` checks this (only `hitl.request.withdrawn` and `AgentEventApplier` tracking). Fix needed: add a `hitl.request` case in `payloadValid` (optional `agent_session_id` and `action`; `message_id` may be null only when `agent_session_id` is a string) plus a new `*.unit.test.ts` with a distinctive basename.
2. Req 6.4, Android: covered by `/home/saket/playerone/tests/unit/android/capme/wire/HitlRequestAgentFieldsTest.kt`, through `WireProtocol.payloadValid`. The `com.example.capme.agent.wire` `AgentWire.kt` payload validator has no `hitl.request` case in its own validation (only the applier records pending), so it is not covered at the agent-wire layer. Low priority; confirm which validator the client uses.
3. Req 9.11, Android: `/home/saket/playerone/tests/unit/android/AgentWireApplierUnitTest.kt` has no test for `hitl.request.withdrawn` (no "withdraw" match). Add one: a pending proposal, then a withdrawn envelope, expects `onApprovalWithdrawn(proposal_id)` called once and the proposal no longer pending.
4. Req 9.11, Desktop: covered by `agent_wire_applier.unit.test.ts` ("tracks permission requests until withdrawn"). No gap.
