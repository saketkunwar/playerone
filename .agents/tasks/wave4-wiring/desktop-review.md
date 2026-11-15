# Desktop Wave 4 wiring: review

Verdict: APPROVED. No blockers.

Evidence read: builder record, state.ts, AppShell.tsx, App.tsx/state.ts diffs, SessionView.tsx and sessionUi.ts diffs, actions.ts, screenshots 05 and 06. Suites were not re-run. The builder reports tsc, eslint, vitest (183) and both Playwright tests passing.

Checked:
- Reducer feeds Agent_View input via `agentViewInput`. Agent `hitl.request` is ignored by the text-slice reducer, so there is no double card.
- Approval beyond file diffs: non-FILE_WRITE actions show kind and lines, with TAP Approve and Decline. The approval answer goes through `hitl.answer`, journaled and retried by the session on reconnect (confirm.ts comment), so removing the card on answer does not lose the answer.
- CSP panel uses `compile(csp, MODE_3_DEEP_AUDIT, DESKTOP_LANDSCAPE)` + RenderCellView, with an unverified label and facts on failure.
- Req 2.8: Run check, compaction and mode picker are hidden unless advertised. Resume appears only when advertised and resumable.
- No new trust or mode layers. compiler.ts and views/ are untouched.

Non-blocking notes (no change required):
- The CSP render path is covered by unit tests only. The Playwright run uses a fake agent with no Presenter CSP.
- Summary screenshot shows an empty "Usage per turn" chart with credits 0 (known: the fake agent reports no usage).
