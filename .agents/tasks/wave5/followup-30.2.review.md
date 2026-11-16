# Review: task 30.2 unfinished scope

Verdict: APPROVED. No blockers.

Evidence
- Re-ran `pytest test_audit_session_unit.py test_wave4_wiring_playwright.py` under the 4G systemd cap (10 GiB free): 5 passed.
- The Builder's recorded runs (mypy --strict, tsc, eslint, vitest 205, targeted pytest 437 passed) were read, not rerun.
- All seven routes are mounted through `build_audit_router` in `src/capme/app.py`, and the desktop Audit button reaches them. The Playwright test covers the full path.
- The CLI `python -m capme.audit export` builds the bundle from L3 and verifies it.
- Deletion: the route computes snapshot candidates before the purge. It tolerates a missing runtime (`GatewayNotice`). The purge runs in one transaction under the deletion marker. `forget_session` keeps any snapshot still cited or still named by a title.
- Screenshots go to `wave5/screens/`. The wave4-wiring screenshots are unmodified (git status shows no changes there).
- Download names are restricted by regex, so there is no path traversal. Source ids must be 64 hex characters.

Non-blocking notes (not findings)
- Gateway-initiated session deletion (not via REST) purges rows but does not GC snapshots.
- The action to decision link relies on matching by order, as the Builder disclosed.
