# Android Wave 4 wiring review

Verdict: APPROVED. No blockers.

Evidence:
- `android-builder.md` does not exist. I used the Gradle result XMLs in `src/android/app/build/test-results/testDebugUnitTest` (written 06:44, after the sources): ProjectsClientTest 6, ProjectsStateTest 5, SessionStateTest 12, 0 failures. They compiled, so the sources compile. I did not re-run anything.
- Bridge client: `ProjectsClient` takes a `BridgeSocket`. `parseAgentEnvelope(lenient = true)` accepts the object-shaped `agent.facts` and `hitl.request.action` the backend sends. The list loads from `project.list`, and send goes through `socket.send`.
- Collector leak: `start` cancels the old collector and starts a new one UNDISPATCHED. `stop` cancels it. A test covers two start/stop cycles delivering each frame once.
- Session pages: `MainActivity` keeps the client online on HOME and SESSION. "Start session" navigates when a new session id arrives. The backend `_start` subscribes the sender from seq 1, so no extra subscribe is needed. "Open" sends `agent.subscribe` from the first unapplied event. A reconnect resubscribes on `project.list`.
- Approvals: the dock is TAP-capable only, because the locked compiler filters on `allowed_surfaces`. `hitl.answer` carries surface TAP and step 1. Cancel and set_mode match `agent.control` in the backend wire.
- Req 2.8: Stop shows only while RUNNING or AWAITING_APPROVAL. Prompt is hidden for CLOSED and FAILED. Usage and mode chips show only when advertised. Pin for Desk is hidden (`onPin = null`).
- No new trust or mode layer was added. `AgentViewCompiler.kt` is untouched.

Non-blocking notes (no action required):
- A start that the backend refuses (a `notice`) leaves `starting` set on the home screen. It clears when the next session for that Project appears.
- The manual run on the phone is still pending.
