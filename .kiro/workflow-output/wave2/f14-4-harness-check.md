# 14.4 harness check (rerun after Verifier fix)

Memory: free -h showed 9.3 GiB available before the run.

## (a) Desktop (vitest list)
Only the expected failure: cannot resolve `src/agent/wire` (agent_wire.property.test.ts:3). No other error.

## (b) Android (:app:compileDebugUnitTestKotlin)
The previously reported defects (shouldNotContain import, Arb `map` import) are gone. 94 errors remain. All come from the not-yet-written `com.example.capme.agent.wire` layer:
- Unresolved `agent`, `AgentWireEnvelope`, `AgentEventApplier`, `parseAgentEnvelope`, `serializeAgentEnvelope`, and the "Cannot infer type" errors that follow.
- Lines 179, 180, 190, 205, 206, 214, 215, 231, 232, 239, 241, 253, 254, 263, 273-275: unresolved `it`, `payload` and `type`. These are lambda parameters and members of `AgentEventApplier` or `AgentWireEnvelope`, so they are cascades from those types.

I could not confirm that the cascade errors will clear once the wire types exist. That is only visible after the Builder writes them.

## (c) Package line
AgentWirePropertyTest.kt, line 1: package capme.properties.`14_4`. OK.

The Gradle daemon was stopped afterwards.

Defects: NONE
