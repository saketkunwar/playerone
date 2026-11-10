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

---

## Task 16.4: TypeScript Graph_Pruner, Viewport_Verifier, earcon dedupe (design components 7, 8; Properties 18, 19, 20, 21, 50)

- **Date:** 2026-11-10 (gate status timestamp 2026-11-10T06:38:03Z).
- **Gate status before arbitration:** ARBITRATING, three consecutive FAILED results, failing oracle `typescript.runner`, reason "locked harness failed".
- **Failing test:** Property 20, `matches the naive kept-node and bridge reference and preserves reachability`.
- **Harness file:** `tests/properties/desktop/16.4/graph_pruner.property.test.ts`.
- **Resolution:** TEST_UPDATED.

### Builder's claim, checked

The claim is confirmed by reading the harness. The Property 20 test makes two assertions that cannot both hold for some inputs:
1. `prune(...)` must `toEqual` `referencePrune(...)`. The reference skips `source === target` when it bridges, so it never emits a self-bridge.
2. For every pair of kept nodes, including a node paired with itself, output reachability must equal input reachability. The local `reachability` helper is non-reflexive: it adds a node only when a path of length 1 or more reaches it.

Counterexample: kept node `n2`, unkept node `n1`, edges `n2 -> n1 -> n2`. In the input, `n2` reaches `n2` through the cycle. Assertion 1 forces an output with no edges, so `n2` does not reach `n2` in the output and assertion 2 fails. Any output that satisfies assertion 2 needs a self-bridge and fails assertion 1. No implementation can pass.

### Spec check

- Req 7.6 bridges "every simple directed path between two kept nodes". A closed walk `u -> x -> u` is not a simple path, and "two kept nodes" means distinct ones. So the requirement defines no self-bridges.
- Design component 7 says the same in its pseudocode (`for v in keep, v != u`). Its Req 7.9 argument splits a `u`-to-`v` path into kept-to-kept segments and does not cover `u = v`.
- Req 7.9 ("a kept node u SHALL reach a kept node v ... iff ...") and the last clause of Property 20 do not say that u and v must differ. Under the standard reflexive meaning of reachability (every node reaches itself by a path of length 0), the `u = v` case holds trivially in both graphs. Read that way, Req 7.6 and 7.9 agree. Read non-reflexively, they would contradict each other. Reading the requirements so they agree, the invariant applies only where it can fail: distinct ordered pairs.
- Design Amendment A (design.md lines 52 to 75) covers verification orchestration and Req 11.2 only. It has nothing on the Graph_Pruner, so it does not affect this dispute.
- `src/desktop/src/pruner/index.ts` follows component 7: `vId === uId` is skipped, and the code uses widest-path search, a restricted reverse BFS and a greedy smallest-id walk. The harness reference also skips self-pairs, so the Builder's implementation and the reference agree on the defined behaviour.

The spec is consistent, so `design.md` is unchanged. The fault is in the test. Hence TEST_UPDATED, not SPEC_UPDATED or BOTH.

### What changed

Only `tests/properties/desktop/16.4/graph_pruner.property.test.ts`, in the Property 20 test. Inside the inner `for (const other of actual.nodes)` loop of the reachability check, this line was added before the `expect`, with a three-line comment that cites Req 7.6, component 7 and this entry:

```ts
if (other.id === node.id) continue;
```

No other assertion, arbitrary, `numRuns` (200, from `_telemetry.ts`), seed handling or reference function was changed. fast-check has no health checks, and nothing is suppressed. `toEqual(referencePrune(...))` and the reachability check on every ordered pair of distinct kept nodes still apply. The harness hash changes, so the orchestrator must re-lock the harness and rerun the gate. The Arbiter has no shell. The updated test is NOT YET MEASURED by the Arbiter. A Builder reported that the same exclusion in a temporary copy passed 3 of 3 runs. That report is unverified here.

### Review of the other seven harness tests (not changed)

No other contradictory assertion was found. These weaknesses are noted for a future Verifier_Compiler pass:
- **Property 21, tap targets:** `for (const target of output)` passes vacuously if `placeTapTargets` returns an empty array or drops a target. The test does not assert that both `approve` and `pin-for-desk` are present. The initial rectangles are also two fixed shapes per viewport, not generated ones as Property 21 says ("all initial tap-target rectangles").
- **Property 21, camera:** `toEqual(expectedCamera(...))` fixes tie-breaks among equally good candidates that Req 8.6 and Property 21 do not define. These are smallest `|dy|` then smaller `dy` when all nodes clear, and longest prefix, then smallest `|dy|`, then larger `dy` otherwise. The two branches break ties in opposite directions. A correct implementation could fail on a tie. This is a likely future dispute but not this one.
- **Property 50, both tests:** the adapter tries `createEarconEngine`, then `EarconEngine`, then a module-level `onCue`. If an implementation exposes only a module-level `onCue` with module state, that state is shared across fast-check runs and across the two calls in the idempotence test. The model also treats every earlier cue as "still playing" (no playback end), which is stricter than Req 9.10's "if it is still playing". The idempotence test compares the implementation with itself. It is not vacuous only because the first Property 50 test also checks the engine against the reference.
- **Properties 18 and 19:** no flaw found. Property 19 checks only the bridges that the implementation emits. Missing bridges are caught by Property 20's `toEqual`.

### Follow-up suggestion (not done here)

Property 20 also targets Kotlin. A one-line clarification in design.md Property 20 / Req 7.9 text ("for distinct kept nodes u ≠ v") would stop the Kotlin harness from repeating this defect. It was not made because changing design.md would make this resolution BOTH and force a harness regeneration.

### Recording

`record_arbiter_resolution` does not exist, so it was not called. The orchestrator records the resolution, re-locks the harness and reruns the gate.

---

## Task 19.2: Voice_Intent_Resolver dispatch (design component 14; Properties 31, 32)

- **Date:** 2026-11-10 (gate status timestamp 2026-11-10T09:32:17Z).
- **Gate status before arbitration:** ARBITRATING, three consecutive FAILED results, reason "locked harness failed".
- **Failing test:** Property 32, `test_tev1_voice_intent_evaluation_set_meets_accuracy_and_normalization`.
- **Harness file:** `tests/properties/python/19.2/test_voice_intent_resolver.py`.
- **Resolution:** BOTH (chosen by the user from the options the Arbiter presented).

### Failure history, checked

All three attempts (`verification/runs/19.2/{1,2,3}/junit-python.xml`) ran 7 tests with 1 failure. The six Property 31 tests (injected classifier) passed against `src/capme/voice/intent.py` every time. The single failure was always the Property 32 test, at its first step: `required locked evaluation set is missing: .../verification/jev_eval/kinetic_voice_intent.jsonl`. No `verification/jev_eval/` directory exists in the repository. No `tev1` call was made, so the Builder's implementation was not at fault in any attempt.

### Spec check

- Property 32 asks `tev1` about the labelled examples in `verification/jev_eval/kinetic_voice_intent.jsonl`. That file is the evaluation set of Req 21.21. In tasks.md the only task that produces evaluation sets is 30.1 (Jev evaluation runner), which comes long after task 19.
- tasks.md 19.1 put Property 32 into the 19.2 harness. So the 19.2 gate depended on an artifact that no earlier task makes and that the Builder may not write (`verification/` is outside its scope).
- design.md "Classifier testing rule" turns any skip of a `tev1` test into a failure, so the test could not be skipped while the file is absent.
- The Property 32 text itself is correct and matches Req 15.1 and 21.21 to 21.23. Only the point where it is checked was wrong. That is a spec ordering fault plus a harness that encoded it, hence BOTH.

### What changed

- `.kiro/specs/capme-engine/design.md`:
  - "Property 32: tev1 voice-intent accuracy meets its minimum": added one line, `**Checked with:** task 30.1 ...`, after the Oracle line. The property statement, the Validates line and the Oracle line are unchanged.
  - "Testing Strategy > Classifier testing rule" table, `tev1` (real model) row: "Property 32" now reads "Property 32 (checked with task 30.1, which produces its evaluation set, not with the task 19.2 harness)".
- `tests/properties/python/19.2/test_voice_intent_resolver.py`: removed the Property 32 test and the helpers only it used (`_evaluation_path`, `_ollama_host`, `_choice_probabilities`, `_top_choice`, `_tev1_request`), the now-unused imports `json`, `os`, `pathlib.Path` and `httpx`, and the Property 32 bullet in the module docstring. The docstring now says Property 32 is checked with task 30.1. The six Property 31 tests, their strategies, settings and assertions are unchanged.
- No change to `src/`, `requirements.md` or `tasks.md`.

Under BOTH, the playbook discards Arbiter edits under `tests/properties/` and has a Verifier_Compiler regenerate the harness from the updated design.md. The user directed the harness edit above. Either way the result should be the same: a 19.2 harness with Property 31 only. The updated harness is NOT YET MEASURED (the Arbiter has no shell).

### Follow-ups for the orchestrator (not done here)

- Update tasks.md 19.1 so it lists Property 31 only and drops 21.1, 21.21, 21.22 and 21.23 from its requirements. Update 30.1 so it checks Property 32 once `kinetic_voice_intent.jsonl` exists.
- Task 30.1 is Tier 1, so Property 32 will not be checked by a locked harness or the Mutation_Gate there. If that is not wanted, 30.1's tier or a separate Property 32 task needs a decision.

### Recording

`record_arbiter_resolution` does not exist in the `capme-verification` server, so it was not called. The orchestrator records the resolution (BOTH), updates tasks.md, re-locks the harness and reruns the gate.
