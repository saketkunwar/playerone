# Wave 4 wiring: final report

Sources: plan.md, backend-builder.md, backend-review.md/json, desktop-builder.md, desktop-review.md/json, android-review.md/json, device-smoke.md, gates.md, checks.md, final-review.md/json (all in this directory). Nothing was re-run to write this report. `android-builder.md` does not exist; the Android review used Gradle result XMLs instead.

## 1. What is wired

**Backend (src/capme)**
- `agent/wire.py` (new): `AgentWire` handles `agent.control` (start, cancel, cancel_and_clear, set_mode), `agent.prompt`, `agent.subscribe`, `desk.open.request`. It sends `agent.session` with capabilities, `agent.facts`, and `hitl.request.withdrawn` fan-out.
- `agent/session_state.py` (new): L3 session store and event persistence (nothing wrote `agent_sessions`/`agent_events` before). Facts are recomputed on replay. Approval decisions are stored with the work diff, so replayed facts match live facts.
- `agent/rest.py` (new, read-only, behind the bearer middleware): `GET /api/projects/{id}/sources`, `/budgets`, `/api/agent/sessions/{sid}/views/{template_id}`, `/api/agent/capabilities`. `503 AGENT_DISABLED` without a stack.
- `agent/presenter_run.py` (new): `PresenterRunner`, with status `RELEASED/FAILED/SKIPPED/BUDGET_BLOCKED`. `SKIPPED` when no LLM provider is configured.
- `diff_ignore` field on projects. `CapmeBridge.register(..., event_type)`. Budget defaults now apply.
- Added on device: `DESK_OPENED` / `NO_DESK_CONNECTED` notices for `desk.open.request`.

**Desktop (src/desktop)**
- `agent/state.ts` reducer, `agent/feed.ts` (`AgentFeed` over `AgentEventApplier`), `agent/actions.ts`, `app/AppShell.tsx` (page state, no router).
- Session view: prompt box, Decline, TAP Approve, approval lines for non-file actions, CSP panel via `compile(..., MODE_3_DEEP_AUDIT, DESKTOP_LANDSCAPE)` + `RenderCellView`, Resume only when advertised.
- Pages: project home/editor (`ignore_lists` renamed `diff_ignore`), Sources, Budgets, Ungated review, Chat (the text slice moved here).
- Added on device: `watchToken` (token re-read on `hashchange`); Approve button shows "Approve (2 s)" countdown plus an "unlocks in N s" line while locked.

**Android (src/android, com.example.capme.*)**
- `ProjectsClient` over a `BridgeSocket`, `SessionState` fold into `AgentViewCompiler` input, Session page (Glance and Deep Audit), prompt field, Stop, approve/decline dock (TAP only), Open on desk, Req 2.8 hiding. `AgentViewCompiler.kt` and `transport/` untouched.
- Added on device: `CapmeSocket` (`/ws?client_id=<UUID>&client_type=android`), link state UI ("Connecting…" / "Connection failed: reason" + Retry), `serializeNulls` envelope, notice text on the project list and session page, glance fallback "Agent says (unverified): …", Open-on-desk feedback text, Keystore IV fix in `ConnectionStore`.

## 2. What remains

Flagged by the final review (non-blocking):
- Phone approving a card was not verified. The fake agent's request is classed HIGH_CRITICAL, which allows DESKTOP_DIFF only (by design). Whether `tev1` answered or was unavailable was not determined.
- The DEEP_AUDIT view and the "direct" backend were not seen on the device ("direct" is refused unless the project default is DIRECT).
- A refused start leaves the home screen's `starting` flag set until the next session for that project appears.

Not wired or known gaps (from the builder and review records):
- `presenter: on_demand` not wired. Presenter token use not recorded in the budget.
- Resuming old sessions after a backend restart: not wired (`agent.prompt` gives `SESSION_NOT_FOUND`; replay and Summary only).
- `max_agent_processes` and idle timeout from config not wired.
- Run check and Compact: no wire message in the spec. Hidden, or a `RUN_CHECK_UNAVAILABLE` / `COMPACT_UNAVAILABLE` notice. Open turn is a no-op on desktop.
- Kiro `capabilities()` returns `modes=true` with empty `available_modes`, so the desktop mode picker is hidden.
- Nothing scans Source_Folders; the Sources page shows facts sources, and the Playwright test seeds a skip row by SQL.
- Session status never becomes WAITING_ON_USER on a permission request.
- Usage credits are 0 with the fake agent. `check_runs` are not stored, so replayed facts lack them. Replayed turns have no prompt text.
- Pin is hidden for agent approvals (needs a CSP `message_id`).
- The Mode_Detector is not reachable from the Android activity; the mode is a manual toggle.
- The desk lands on the Projects page after Open on desk; the user still clicks "Open" next to the notice.
- The CSP render path on the desktop is covered by unit tests only (the fake agent produces no Presenter CSP).

NOT YET MEASURED:
- Compose rendering quality and thumb-zone sizing (plan 3.5) were not measured; only what the user saw on the phone is recorded.
- The locked Approve countdown was not seen live (only unit-tested via `approveLabel`).
- The `DESK_OPENED` path live with a real browser (Python unit test only); the "No desk connected" text on the phone (probe notice and unit tests only).
- A real Keystore save is confirmed only by the user's retry result (PASS in the final table). Presenter output with a real LLM provider.
- tev1 tests, mutation runs, and memory peaks for this wave: NOT YET MEASURED / not run.

## 3. Screenshots

In `/home/saket/playerone/.agents/tasks/wave4-wiring/screens/`:
- Desktop Playwright run: `01_project_home_empty.png`, `02_project_editor.png`, `03_project_home.png`, `04_session_live.png`, `05_approval_card.png`, `06_summary_tab.png`, `07_sources.png`, `08_budget.png`, `09_ungated_review.png`. Note: 04 and 05 are byte-identical (same md5), so 05 does not show a separate state.
- Android (adb): `android-01-launch.png` (shows only the notification shade, not the app), `android-02-launch.png` (connect screen, host field clipped under the app bar; cause not determined), `android-03-after-fix.png`.
- No screenshots exist of the phone project list, session view or approval dock; adb input was refused (MIUI), so the user drove the phone.

## 4. Open points chosen

The spec is silent on these; none was written into the spec.
- W1 `CapmeBridge.register(payload_type, handler, event_type=None)` (avoids an import cycle).
- W2 `agent.session` carries `capabilities`; sent on connect (newest 50), status change, start, close.
- W3 `start` replies with `agent.session` and subscribes the starter from seq 1.
- W4 Failures use existing `notice` events with `GatewayNotice` codes plus `AGENT_START_FAILED`, `INVALID_PAYLOAD`, etc.
- W5 `agent.facts` after the Work_Diff step; W6 facts recomputed on subscribe.
- W7 Presenter result delivered as `csp.ready`; `presenter_message_id` and `presenter_status` in the facts.
- W8 `diff_ignore` replaces `ignore_lists`. W9 the three read-only REST routes, no ungated route. W10 non-file approvals show `action.view.lines`.
- Also: hide, not stub, Run check and Compact; no router on desktop; `DESK_OPENED` / `NO_DESK_CONNECTED` notices (no new message type); glance fallback text labelled unverified; `serializeNulls` for the Android envelope.

## 5. Checked visually vs not

Seen (by the reviewers or me, from the PNGs, per final-review.md): desktop project home, editor, live session, approval card with locked countdown, Summary tab, Sources with skipped files, Budgets with overrun note, empty Ungated page. Desktop Summary has an empty "Usage per turn" chart (credits 0).

Seen by the user on the phone (reported, not by screenshot): connect screen, Test connection, Save, project list with Smoke Project, Start session, reply on Glance view, pending approval with "Open on desk", desk open and approve clearing the phone count.

Not seen: any phone screen by an agent beyond the launch/connect screens; a fully black screenshot was taken during DNS settling, so that UI state was NOT SEEN. Deep Audit on the phone, the dock with approve/decline on TAP, the "direct" backend, the "No desk connected" text on the phone, and the locked countdown live were not seen.

## 6. Gate results (gates.md)

| Gate | Attempt | Result |
|---|---|---|
| 24.2 | 2 | PASSED |
| 25.2 | 3 | PASSED |
| 25.6 | 2 | PASSED |
| 25.9 | 2 | PASSED |
| 28.2 | 5 | PASSED |
| 25.3 | 5 | PASSED |

Done-checks (checks.md; its timestamp, 16:14, is after the device fixes, but the gates.md run time is not recorded, so whether the gates ran after the last device fix is NOT YET MEASURED): mypy --strict 160 files clean; tsc and eslint clean; vitest 30 files / 186 tests; Wave 4 Playwright 1 passed; pytest not-tev1 1917 passed, 2 skipped, 32 deselected (a PytestUnhandledThreadExceptionWarning, aiosqlite "Event loop is closed", did not fail a test); Android compile and 203 unit tests, 0 failures. Not run: tev1 tests, `test_desk_approval_playwright.py` in the broad run (it passed alone during the device work). Final review: APPROVED, no blockers.

## 7. 27.1 manual Tailscale run

Reported done by the user on 2026-11-15, over a Let's Encrypt `tailscale cert` certificate at mutex.tailfe82f2.ts.net:8443 (device-smoke.md). The earlier self-signed attempt gave TLS_FAILED. Result PASS for the flow in the device table. Free-text result beyond this was not recorded.

Defects found only on device and fixed, each with a regression test: Keystore IV crash on Save; `/ws` 403 (wrong query params); start frame dropped null `mode`; blank Glance view without a Presenter; no Open-on-desk reply; desk Approve button looked inert during its 2 s lock.

## Cleanup
Test backend stopped; the test bearer token (pasted in chat) was deleted from `/tmp/capme-run/secrets.env` and must not be reused. No stray backend, uvicorn or fake-agent process left. `tasks.md` not edited; nothing committed.
