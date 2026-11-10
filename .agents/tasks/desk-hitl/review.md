# Review: desk HITL / pin / resolve wiring

Evidence checked: git log -1 = 3805b77; no node_modules, no src/desktop/dist; gate.py has no diff; reports record mypy clean, pytest 1326 passed, tsc/eslint clean, vitest 69 passed x3, vanilla 136.

- (a) hitl.request: DeskHitl wired to bridge; test_high_critical_proposal_produces_hitl_request. Desktop state.ts handles hitl.request.
- (b) DESKTOP_DIFF step 2 executes once, duplicate not: dedicated test.
- (c) Other surface/step rejected test; gate.py unchanged.
- (d) Pin hydrated in order, resolve sends ledger.update: test; LedgerPanel "Mark resolved" button sends ledger.resolve.
- Names: ledger.pin / ledger.resolve match between events.py and answers.ts; both reports flag them as assumptions (not in spec).
- Scope: changes only under src/ and tests/unit/. Reports include slice, checks, assumptions.

No blockers. Non-blocking: resolving a still-awaiting pinned proposal does not cancel it (reported).
