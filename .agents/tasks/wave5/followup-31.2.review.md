# Review: 31.2 follow-up (Inspector panel and gate mapping)

Verdict: APPROVED. No blockers.

Evidence (re-run, one job at a time, 4G cap, >=9.9 GiB available):
- `tests/unit/python/test_spec_inspector_report_unit.py`: 3 passed.
- `tests/properties/python/capme-agent-frontend/31.2`: 5 passed.
- `tests/unit/python/test_wave5_inspector_playwright.py`: 1 passed (real backend, real build).
- `python -m capme.inspect .` on the live repo: only reason is "Tier_Registry is stale relative to tasks.md". No "gate entry is missing" reasons.

Checks: `_resolve_gates` in `src/capme/inspect/report.py` keeps an own entry first, maps (a) to the next sibling, (c) to the nearest earlier (b), and a parent to the worst (b) child status only when every (b) child has an entry. FAILED and missing gates still block (unit test). `verdict.py` is unchanged. The panel is reachable from ProjectHome (`data-action="inspect"`) through AppShell page `inspect` and the existing REST route, and the Playwright test compares it with the REST JSON.

Not blocking: the vitest, tsc, eslint and mypy results were taken from the builder's record, not re-run. The Tier_Registry is stale, which is a separate checkpoint item.
