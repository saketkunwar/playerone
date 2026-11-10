# Dispute resolutions

One entry per Arbiter_Agent dispute (Req 24.27 to 24.29). Newest entries go at the end.

---

## Task 14.2: Continuity_Ledger (design component 13)

- **Gate status before arbitration:** ARBITRATING, three consecutive FAILED results, reason "locked harness failed".
- **Failing oracles:** `test_property_28_terminal_state_invariant`, `test_property_29_pinning_is_idempotent_per_message_id`, `test_property_30_hydration_filters_and_orders_entries`.
- **Harness file:** `tests/properties/python/14.2/test_continuity_ledger.py`.
- **Resolution:** TEST_UPDATED.

### Builder's claims, checked

1. **Function-scoped fixture under `@given`.** Confirmed. All three tests took pytest's `tmp_path` as a parameter of a `@given` test. Hypothesis fails such tests with `FailedHealthCheck` (`function_scoped_fixture`) before the body runs. The `capme-gate` profile in `src/capme_verification/pytest_capme.py` (and the conftest template in `src/capme_verification/harness/templates/conftest.py.tmpl`) registers `max_examples=200, deadline=None, print_blob=True, database=None` and no `suppress_health_check`. So no ledger code ran in any of the three gate attempts.
2. **One database shared by every example.** Confirmed by reading the harness and `src/capme/ledger/ledger.py`. `tmp_path` is created once per test function, so every Hypothesis example of a test opened the same `capme_l3.db`.
   - P30 creates entries for `message_id = UUID(int=index + 100, version=4)` and leaves some PINNED_UNRESOLVED. In a later example, `unresolved_for_hydration` also returns the earlier examples' open entries, and `create` for a reused `message_id` returns `ExistingEntry` with the old entry (correct per Req 14.6). The expected list holds only the current example's entries, so the exact-list assertion fails for a correct implementation.
   - P29 passed only by accident: after the first example, the fixed `message_id` already had an open entry, so `first` was an old entry and the test no longer exercised a fresh first pin. This weakened the property without failing it.
   - P28 resolves its entry each example, so leakage did not change its outcome.

### Spec check

The implementation matches Requirement 14 and component 13 on the points the tests cover:
- `transition` updates only `WHERE status = 'PINNED_UNRESOLVED'` and rejects non-terminal targets (Req 14.13, 14.14, 14.17; Property 28).
- `create` returns `ExistingEntry` for an open `message_id` and keeps it unchanged (Req 14.6; Property 29).
- Hydration orders by `(defer_reason = 'HIGH_CRITICAL_DEFERRED') DESC, created_at ASC, entry_id ASC`, and `created_at` is strictly increasing per insert, so creation order equals `created_at` order (Req 14.15; Property 30).

The spec is clear and consistent here, so no `design.md` change is needed. The fault is test isolation only. Hence TEST_UPDATED, not SPEC_UPDATED or BOTH.

### What changed

Only `tests/properties/python/14.2/test_continuity_ledger.py`:
- Added `_fresh_db_path()`, a context manager that yields `<new tempfile.TemporaryDirectory()>/capme_l3.db` for each example. This matches the pattern already used by the locked harnesses for tasks 4.2 and 8.2.
- Removed the `tmp_path` parameter from all three tests. Each test body now opens its ledger on a fresh path and closes it in `finally` before the directory is removed.
- Moved each test's assertions, unchanged, into `_check_property_28/29/30` helpers. P29 still closes the first ledger, reopens a new `ContinuityLedger` on the same per-example path and checks the restored entry (Req 14.12).
- No assertion, strategy, `max_examples` setting or expected value was changed or removed. No health check is suppressed.

The harness hashes change. The orchestrator must re-lock the harness and rerun the gate. The Arbiter has no shell, so the updated tests are NOT YET MEASURED.

### Notes for a future Verifier_Compiler pass (not changed here)

These are existing gaps in property strength. Fixing them would go beyond the isolation fix, so they were left as they are:
- P28 checks rejections but does not re-read the stored entry after the rejected requests to prove it is byte-identical (Property 28 text). It also does not cover concurrent requests.
- P30 uses creation order as a proxy for `created_at` and does not generate `created_at` ties, which Property 30 mentions. The public `create` API does not accept `created_at`, so tie coverage would need a clock injection that design.md does not specify.

### Recording

`record_arbiter_resolution` is not implemented in the `capme-verification` server yet, so it was not called. The orchestrator records the resolution, re-locks the harness and reruns the gate.
