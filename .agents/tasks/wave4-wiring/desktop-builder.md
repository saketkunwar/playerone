# Desktop section 2: Builder record

## Changed
src/desktop/src:
- projects/model.ts, api.ts, ProjectEditor.tsx, ProjectHome.tsx: `ignore_lists` -> `diff_ignore` (model, form, request body, editor textarea); bearer header on every REST call (`restHeaders`); `getSources`, `getBudgets`; optional Start session / Sources / Budgets buttons on the home.
- agent/state.ts (new): `reduceAgent` over agent.session, agent.event, hitl.request(.withdrawn), agent.facts, csp.ready, desk.open, project.list, notice, plus local actions (prompt, answered, dismiss_desk_open); `agentViewInput` selector; `sessionCapabilities`.
- agent/feed.ts (new): `AgentFeed` wraps the existing `AgentEventApplier` (order, one agent.subscribe per gap, resubscribe after reconnect, own-start expectation).
- agent/actions.ts (new): session controls as agent.control messages.
- agent/SessionView.tsx, sessionUi.ts, model.ts: prompt box, Decline, TAP Approve, approval lines for non-file actions (Req 9.12), CSP panel through `compile(..., MODE_3_DEEP_AUDIT, DESKTOP_LANDSCAPE)` + `RenderCellView` (unverified label with facts when it cannot compile), Resume only when advertised and resumable, Stop hidden when CLOSED/FAILED, Run check hidden unless `caps.runCheck`.
- agent/index.ts, wire/answers.ts (declineAnswer, promptRequest, controlRequest, startRequest).
- app/AppShell.tsx (new), app/App.tsx, app/state.ts: page state (home, edit, session, sources, budget, ungated, chat), no router; text-slice reducer ignores agent hitl.request; desk.open banner opens the session.
Not touched: agent/compiler.ts, views/ (git status empty).

tests/unit: desktop/agent_state_reducer.unit.test.ts (new, 14), session_view_screens (+7 cases), project_screens (diff_ignore); python/test_wave4_wiring_playwright.py (new); python/test_desk_approval_playwright.py (one line: click the Chat nav, since the text slice is now the chat page).

## Ran
- `tsc --noEmit -p src/desktop`: clean. `npx eslint .` (src/desktop): clean.
- `vitest run` (4G cap, alone): 29 files, 183 tests passed, including locked 25.2, 25.9, 14.4, 16.4 property tests.
- `test_wave4_wiring_playwright.py` (4G cap, alone): 1 passed (8 s). Screens in screens/ (01 to 09).
- `test_desk_approval_playwright.py` (alone): 1 passed.
- NOT RUN: `vite build` via npm run build separately (the Playwright fixture runs vite build: passed); locked gates 25.2/25.6 beyond what vitest includes.

## Playwright checks
Create project, edit it (diff_ignore round trip through project.list), Start session, prompt, live timeline, approval card (path, Decline, Confirm disabled then enabled), confirm, Decision APPROVED, Idle. Summary tab: all six tiles equal the Turn_Facts rows read by a second wire client (Files changed 1, Commands 0, Approvals 1, Declines 0, Ungated 0, Credits 0), files list and ungated list match. Sources (facts source + seeded skip with reason), Budgets, Ungated review.

## Open points / findings
- Kiro backend `capabilities()` returns modes=true with an empty `available_modes`, so the mode picker is hidden (nothing to pick). Backend gap: Req 4.3 list is not on the wire.
- Nothing in the backend scans Source_Folders, so the sources page shows only facts sources and the test seeds one `source_skips` row by SQL.
- Session status never becomes WAITING_ON_USER on a permission request (stays RUNNING), so no "waiting" label.
- USAGE credits are 0 with the fake agent (unreported).
- Approval card is removed when this client answers; a refused answer shows as a notice. Replayed turns have no prompt text (events do not carry it).
- Run check, compaction, Open turn: no wire message; hidden (Run check, Compact) or a notice RUN_CHECK_UNAVAILABLE / COMPACT_UNAVAILABLE (Summary actions). Open turn is a no-op.
- The text slice moved to the Chat page; deep links and a router are not added.
