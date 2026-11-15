# Android device smoke (wave 4)

Pre-checks: free RAM 11 GiB available; disk: / 8.2G free, manta 5.2G free.

## Build / install
- `./gradlew :app:assembleDebug` under systemd-run (6G cap): BUILD SUCCESSFUL. APK: `app/build/outputs/apk/debug/app-debug.apk`.
- My first `find` picked the androidTest APK and installed it by mistake. I uninstalled `ai.capme.android.test` and installed the real APK with `adb install -r -t`: Success.

## Stages
| Stage | Result |
|---|---|
| Build | PASS |
| Install | PASS |
| Launch (adb `am start`) | PASS: app starts, no FATAL EXCEPTION/AndroidRuntime/ANR in logcat |
| Connect screen renders | PASS (partial): CAPME app bar, "Bearer token" field, disabled "Test connection" button (screens/android-02-launch.png) |
| Connect (enter host/token, test connection) | NOT TESTED |
| Project list | NOT TESTED |
| Session view | NOT TESTED |

## Could not do
- `adb shell input` is refused (SecurityException: INJECT_EVENTS). MIUI needs "USB debugging (Security settings)" enabled in Developer options, and that needs a SIM/Mi account. Without it I cannot tap, type or scroll, so connect -> project list -> session view were not exercised.
- `pm clear` also refused (CLEAR_APP_USER_DATA), so the screen state may be left from an earlier install.
- The first screenshot (android-01-launch.png) shows only the notification shade, not the app.
- In android-02 the host field is clipped under the app bar. This may just be a scroll position or the keyboard-inset state. I could not scroll to tell, so I do not call it a defect.
- No backend reachability was checked, and no code was changed.
- The 27.1 manual Tailscale run is the user's and is not claimed.

## Next
Enable "USB debugging (Security settings)" then rerun the tap-through, or do the three stages by hand.

## Manual tap-through (user, backend run by me)
Backend: `python -m capme.main` from /tmp/capme-run, bound to 100.111.166.13:8443, self-signed cert (SAN: IP + mutex.tailfe82f2.ts.net), fake ACP agent, seeded "Smoke Project", HOME=/tmp/capme-run/home, 4G systemd-run cap. `/api/status` with token: 200 (curl -k from PC).

| Step | Result |
|---|---|
| 1. Connect screen: address + token entered | PASS (entry works) |
| 2. Test connection | FAIL: TLS_FAILED with the self-signed cert. Expected for an untrusted cert; the app has no trust-on-first-use path as far as seen. Not a verdict on the app until retried with a trusted cert. |
| 3-6. Project list, session, session view, Open on desk | NOT TESTED yet (blocked by step 2) |

Next: retry with a `sudo tailscale cert` certificate and https://mutex.tailfe82f2.ts.net:8443.

## Defect found on device: Save crashes (fixed)
- Symptom (user, 14:23:39 and 14:24:03, reproducible): tapping Save after Test connection kills the app. `java.security.InvalidAlgorithmParameterException: Caller-provided IV not permitted` at `AesGcmTokenCipher.encrypt` (ConnectionStore.kt:47), from `ConnectionStore.save` via MainActivity.kt:74.
- Cause: Android Keystore AES keys require randomized encryption, so a caller-supplied GCM IV is rejected. Unit tests used a software key, which accepts one, so they did not catch it.
- Fix (src/android/app/src/main/kotlin/com/example/capme/connect/ConnectionStore.kt): `encrypt` now calls `cipher.init(ENCRYPT_MODE, key)` with no params and reads `cipher.iv` (checked to be 12 bytes), then prepends it. Stored format unchanged; decrypt unchanged; randomized encryption stays required. Removed the unused SecureRandom.
- Test added (tests/unit/android/.../ConnectionStoreTest.kt): IV is 12 bytes, two encryptions have different IVs, length = 12 + plain + 16, round-trips.
- Verified: compileDebugKotlin OK; `com.example.capme.connect.*` unit tests: ConnectionStoreTest 7/7, ConnectionTestTest 9/9; assembleDebug OK; installed with `adb install -r -t`. Gradle daemon stopped.
- NOT YET VERIFIED on device: that Save now succeeds on the real Keystore. A software-key unit test cannot show it. The user's retry will.

## Defect found on device: project list never loads, /ws rejected 403 (fixed)
- Symptom (user + logcat + backend.log): the phone's WebSocket went to `wss://mutex.tailfe82f2.ts.net:8443/ws?device=android&name=android` and the backend answered 403 on every attempt. The project list stayed empty with only the Settings button.
- Cause: `VoiceBridgeSocket` (BridgeSocket.kt) and `VoiceBridgeWireLink` (WireSession.kt) reused the vendored transport `VoiceBridgeWebSocket`, which builds the vendored query (`device`, `name`). The CAPME endpoint (`ws_endpoint` in src/capme/app.py) requires `client_id` (UUID) and `client_type`; Starlette returns 403 when a required WebSocket query param is missing. The bearer header was fine.
- Why it was missed: the hardened gates and the JVM unit tests drive fake sockets and never built the real URL or talked to the real backend. Only the device run against a live backend found it.
- Fix (CAPME code only; transport/ untouched):
  - New `capme/wire/CapmeSocket.kt`: OkHttp WebSocket to `/ws?client_id=<per-install UUID>&client_type=android` with the Authorization header, backoff reconnect, outbox, optional auto-ack, `failure` reason (HTTP code or exception message). `capmeWsUrl()` builds the URL. `ClientId.get(context)` keeps a stable UUID in app-private prefs.
  - `BridgeSocket`: `VoiceBridgeSocket` replaced by `CapmeBridgeSocket`; added `link: Flow<LinkState>` (Connecting / Connected / Failed(reason), defaulted so test fakes are unchanged). `VoiceBridgeWireLink` -> `CapmeWireLink`, `VoiceBridgeWireConnector` -> `CapmeWireConnector` (the call session uses CapmeSocket, `autoAck=false`). The vendored class is no longer used by CAPME code.
  - Project list screen shows "Connecting...", or "Connection failed: <reason>" with a Retry button, instead of a blank page. MainActivity wires `link` and Retry (stop + start).
- Test added: tests/unit/android/capme/wire/CapmeSocketUrlTest.kt (3 tests): URL has client_id and client_type=android and no device/name; slash/blank trimming; http->ws, bare host->wss.
- Verified: compileDebugKotlin OK; full `testDebugUnitTest` 189 tests, 0 failures; assembleDebug OK; `adb install -r -t` Success; Gradle daemon stopped.
- Verified on the backend log after relaunch: `WebSocket /ws?client_id=<uuid>&client_type=android" [accepted]` then `connection open` (accepted, not 403). No FATAL EXCEPTION after the fix (the two earlier ones are the Keystore crash, 14:23/14:24).
- Observed, not fixed: right after launch CapmeSocket logged "Software caused connection abort" and 3 x `Unable to resolve host "mutex.tailfe82f2.ts.net"` (phone DNS/VPN settling), then the backoff retry connected. A screenshot taken then was fully black (screen off or secure window), so the UI state was NOT SEEN by me.
- NOT YET VERIFIED on device: that the project list renders "Smoke Project", session start, session view, Open on desk. The user's retry will show it.

## Defect found on device: Start session does nothing (fixed)
- Symptom (user): project list shows Smoke Project with backend "kiro acp"/"direct" (PASS). Tapping Start session with either choice does nothing visible; no crash; backend.log shows nothing after the two accepted /ws connections.
- Cause 1 (the real one): `agent.control` requires `mode` to be PRESENT on the wire (null unless set_mode). `SessionCommands.start` puts `mode = null` and `agent_session_id = null` in the payload map, but the Moshi adapter omits null map values, so the backend got no `mode` and answered `notice INVALID_PAYLOAD`. Proven with a probe client against the live backend (/tmp/capme-run/probe.py): payload without `mode` -> `notice {"code":"INVALID_PAYLOAD"}`; payload with `"mode": null` -> `agent.session` with a new session id (fake agent session started).
- Cause 2: the app received that notice and kept it in `SessionsState.notice`, but only the session page shows it, so on the project list nothing appeared.
- Fix: the CapmeSocket envelope adapter now uses `serializeNulls()` (`capmeEnvelopeJson`), so null payload fields are written. `SessionsState` keeps the notice text (`noticeText`); the project list shows "<CODE>: <text>" with Dismiss.
- Test added: tests/unit/android/capme/wire/CapmeSocketUrlTest.kt `StartMessageTest`: the start frame has type agent.control, action start, project_id, backend, `"mode":null` and `"agent_session_id":null`.
- Verified: compileDebugKotlin OK; full unit suite 190 tests, 0 failures; assembleDebug OK; adb install Success; Gradle daemon stopped. Backend accepts the corrected payload (probe above, a real `agent.session` reply).
- Side effect: my probe started one fake-agent session on Smoke Project; it may show as "Open session" in the app.
- "direct": the backend refuses DIRECT unless the project default is DIRECT ("AGENT_START_FAILED: the DIRECT backend is not available"); the app now shows that text. Test with "kiro acp".
- NOT YET VERIFIED on device: the tap itself. The user's retry will show it.

## End-to-end pass: prompt shows nothing (fixed), plus findings
Method: a Python probe (/tmp/capme-run/probe2.py) replays the app's frames against the live backend: connect, start (KIRO_ACP, mode null), agent.subscribe, agent.prompt "hi", a second prompt that asks for approval, hitl.answer, close. Frames captured to /tmp/capme-run/frames*.json and replayed through the real Android `ProjectsClient` -> `SessionTracker` -> `SessionsState.viewInput` -> `AgentViewCompiler` in a unit test.

Frame-by-frame check (app -> backend, against src/capme/agent/wire.py and bridge/agent_events.py):
- agent.control start/cancel/set_mode: required keys present now (serializeNulls): OK.
- agent.subscribe {agent_session_id, from_seq}: OK. agent.prompt {agent_session_id, text, input "TEXT"}: OK. hitl.answer {proposal_id, decision, surface TAP, confirmation_step 1}: shape OK. All pinned by `SessionFramesTest` (exact JSON for the prompt frame).
- Backend -> app: agent.session, agent.event (STATUS, MESSAGE_CHUNK, TURN_END, PERMISSION_REQUEST), agent.facts, hitl.request, notice all parse; the real frames are replayed in `RealBackendFramesTest`.

Findings:
1. Why "hi" showed nothing: the backend DID stream the reply (probe and the user's own turns in the backend DB show MESSAGE_CHUNK "Hello from the fake agent." and TURN_END). The app stored it, but the default glance view shows only the Presenter headline, and no Presenter runs here (no LLM provider configured), so the headline was empty. The text only appeared under Details. Fix: `glanceFallbackText` in SessionPage.kt shows "Agent says (unverified): <latest agent text>" on the glance view when the plan has no headline. The compiler (parity with the desktop port) is untouched.
2. Backend notices on the session page now show "CODE: text" (was code only).
3. Phone cannot approve in this environment: the backend classifies the fake agent's tool request as HIGH_CRITICAL, whose only allowed surface is DESKTOP_DIFF (src/capme/hitl/gate.py). The app shows the approve/decline dock only when TAP is allowed, so on the phone you see the pending count and "Open on desk", and a TAP answer is rejected with `notice HITL_APPROVAL_REJECTED` (probe confirmed). This is by design for HIGH_CRITICAL; I did NOT determine whether the Jev classifier (tev1) answered or was unavailable (no log line). Approving on the phone needs a LOW/MEDIUM classification.
4. Fake agent scenario (/tmp/capme-run/scenario.json) now has 9 prompts: 1 = plain reply "Hello from the fake agent."; 2 = permission request (execute `ls -la`) then a reply; 3-9 plain replies. It was a 2-prompt scenario before; a new session gets a fresh agent process, so it never ran out in the user's test.
5. Environment: process limit `at most 2 agent processes`, `LOW_MEMORY` refusals (available RAM fell to 1.3 GiB; a different job, /tmp/e2e_deontic.py with tev1 resident at about 8.8 GiB, was using the machine; I did not stop it). For the test backend I set `[limits] memory_floor = "256M"` in /tmp/capme-run/config/capme.toml and restarted it. All probe sessions are closed.
- Verified: compile OK; full unit suite 200 tests, 0 failures; assembleDebug OK; adb install Success; Gradle daemon stopped. Probe proof: for the app's exact prompt frame the backend streams MESSAGE_CHUNK + TURN_END(END_TURN) + agent.facts; the second prompt yields PERMISSION_REQUEST + hitl.request.
- NOT YET VERIFIED on device: the UI after these changes.

## User result (phone): PASS
- Sending "hi" shows the reply text on the Glance view: PASS (user).
- "run ls" shows the pending approval count with "Open on desk": PASS (user).
- Open on desk: nothing visible. Expected: no Desktop_Client connected (the test backend served no desktop build).

## Desk wiring
- Built the desktop client: `vite build` in src/desktop (2G cap; available RAM was 1.9 to 2.4 GiB, below the 4 GiB rule, because the user's separate tev1 job holds about 8.8 GiB; I did not touch it). Output src/desktop/dist (index.html + assets/index-*.js, 338 kB). Not run: `tsc --noEmit`, vitest.
- Test backend restarted with CAPME_STATIC_DIR=/home/saket/playerone/src/desktop/dist (same cert, token, scenario, 4G cap). `GET /` = 200; `/api/status` with token = 200 (curl with --resolve for the MagicDNS name).
- Feedback for Open on desk (decided from existing wire messages): the backend gave no reply (`on_desk_open` ignored the count of desks reached). `src/capme/agent/wire.py` now sends a `notice` to the requester: `DESK_OPENED` when at least one Desktop_Client got `desk.open`, else `NO_DESK_CONNECTED`. The phone maps them to "Sent to desk" / "No desk connected" (`describeNotice`), shown on the session page and project list. No new message type.
- Tests: Python `test_desk_open_request_reaches_only_desktops` (now also checks DESK_OPENED) and new `test_desk_open_request_without_a_desktop_tells_the_phone`; Android `DeskFeedbackTest` (2). Verified: 39 python tests matching "agent_wire or desk" pass; `mypy --strict src/capme/agent/wire.py` clean; Android unit suite 202 tests, 0 failures; assembleDebug OK; adb install Success; Gradle daemon stopped.
- Probe against the restarted backend (no desktop connected): `notice NO_DESK_CONNECTED` on desk.open.request. The DESK_OPENED path is covered by the Python unit test only; NOT YET VERIFIED live with a real browser.

## Desk results (user): connect PASS after reload; Open on desk PASS; approve FAIL
- Connect after reload: the token in `#token=` was read only at page load. Fix: `watchToken` (src/desktop/src/app/connect.ts) re-reads it on `hashchange`; App.tsx uses it. Vitest: `tests/unit/desktop/desk_approve_ux.unit.test.ts` (token pasted into an open page connects; no token = ignored; cleanup removes the listener).
- Open on desk: backend.log showed a desktop client and GET .../views/session_summary 200.
- Approve "does nothing": reproduced with Playwright (system chromium, live test backend, /tmp/capme-run/desk_repro.py; a probe android client starts the session, sends "hi" and "run ls", then desk.open.request). Findings:
  - The path itself works: clicking the enabled button sends `hitl.answer` (diffApproval); the backend answered `hitl.request.withdrawn`, the agent continued (MESSAGE_CHUNK, TURN_END, agent.facts). The android client receives the withdrawn frame, so the phone's pending count clears (Android test `after the desk approves, hitl.request.withdrawn clears the pending approval on the phone`, using the captured frame shape).
  - Why the user saw nothing: (1) after Open on desk the desk lands on the Projects page with a small "Open" link beside the notice; the card is on the next page. (2) The control was labelled "Confirm", unstyled, and DISABLED for the first 2 s (Req 22.6) with no countdown, and it looked the same as an enabled button, so an early click did nothing. (3) The text "approve" typed into the Chat page is a chat message, not an approval (no agent-intent path handles it; not changed).
  - Fix (src/desktop/src/agent/SessionView.tsx): the button now reads "Approve (2 s)" while locked, counting down (re-render every 250 ms), then bold "Approve"; "Approved" after the send. A status line "Approve unlocks in N s. Read the action first." shows while locked. Two-step stays: Req 22.6 delay. Decline unchanged. `data-action="confirm"` kept, so the Playwright desk test still passes.
- NOT changed: the Open step on the Projects page (user still clicks "Open" next to "Open on desk: turn N"); the locked state was not seen live (the repro clicks after the delay); only unit-tested (`approveLabel`).
- Verified: `tsc --noEmit` clean; vitest 30 files, 186 tests pass; vite build OK (dist rebuilt, the backend serves it from disk); test_desk_approval_playwright.py 1 passed; Android unit suite 203 tests, 0 failures; Gradle daemon stopped. No Android app change in this step, so the installed APK is unchanged.
- Token handling: the user pasted the test bearer token into chat. `/tmp/capme-run/secrets.env` stays until the retry is done, then it is deleted (never reused; a new run must generate a fresh one).

## Final per-step results (user on device, 2026-11-15)
| Stage | Result |
|---|---|
| Build / install (`adb install -r -t`) | PASS |
| Launch, no crash | PASS |
| Connect screen: address + token entry | PASS |
| Test connection | PASS after a trusted cert (self-signed gave TLS_FAILED) |
| Save | PASS after Keystore IV fix (crashed before) |
| Project list shows Smoke Project | PASS after /ws query fix (403 before) |
| Start session (kiro acp) | PASS after null-field fix (INVALID_PAYLOAD before) |
| Prompt "hi": reply on Glance view | PASS after glance fallback fix |
| "run ls": pending approval count + Open on desk | PASS |
| Open on desk feedback ("Sent to desk" / "No desk connected") | PASS (user ran the full flow; the "No desk connected" text was seen only via the probe notice and unit tests) |
| Desk connects (token in hash, reload; hashchange added) | PASS |
| Open on desk opens the session on the desk | PASS |
| Approve on the desk -> phone pending count clears -> reply arrives | PASS (after the Approve label/countdown fix) |

Defects found on device and fixed (all missed by gates and JVM tests): Keystore IV crash; /ws 403 (wrong query params); start frame dropped null `mode`; glance view blank without a Presenter; backend gave no Open-on-desk reply; desk Approve button looked inert during its 2 s lock.
Not verified: the phone approving a card (backend classes the fake request HIGH_CRITICAL, desk only); "direct" backend (refused by design here); the locked countdown live.

## 27.1 manual Tailscale run: DONE
Done by the user on 2026-11-15 over a Let's Encrypt `tailscale cert` (mutex.tailfe82f2.ts.net:8443).

## Cleanup
Test backend stopped; /tmp/capme-run/secrets.env deleted (token was pasted in chat, burned, never reuse). No backend, uvicorn or fake-agent process left.
