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

---

## Task 24.4: Affect combination and the privacy perimeter (design components 5, 15; Property 33)

- **Date:** 2026-11-10 (gate status timestamp 2026-11-10T11:32:53Z).
- **Gate status before arbitration:** ARBITRATING, three consecutive FAILED results, failing oracle `kotlin.runner`, reason "locked harness failed".
- **Harness files:** `tests/properties/python/24.4/test_affect_combination.py` and `tests/properties/android/24.4/ModeStatePrivacyPropertyTest.kt`.
- **Resolution:** BOTH.

### Failure history, checked

- `verification/log/verification_log.jsonl` lists the five Python oracles for attempts 1, 2 and 3 (seeds 1132401166, 601759554, 1395824401). All five PASSED in every attempt. The Python half of the harness and `capme/affect/combine.py` are not at fault.
- `verification/gate_status.json` names only `kotlin.runner` as failing. The log has no Kotlin oracle row, so no Kotest test result was ever read. The Gradle run failed before or without running a test. No `verification/runs/24.4/` output exists, so the exact Gradle message is NOT YET MEASURED.

### Cause

- `src/capme_verification/harness/runner.py` (`command_for`) runs `./gradlew :app:testDebugUnitTest --tests capme.properties.24_4.* -Pcapme.seed=<seed>`.
- The Kotlin harness declares `package com.example.capme.mode`, so its class is `com.example.capme.mode.ModeStatePrivacyPropertyTest`. The filter matches no class. Gradle fails a test task whose `--tests` filter matches nothing ("No tests found for given includes"). This happens on every attempt, whatever the Builder writes. That matches three identical failures with all Python oracles passing.
- Kotest is declared (`kotest-runner-junit5`, `kotest-assertions-core`, `kotest-property` 5.9.1), JUnit Platform is enabled, and `tests/properties/android` is a test source directory in `src/android/app/build.gradle.kts`. So the wiring is in place, and the package is the only mismatch found by reading. This is the first Kotlin harness in the repository, so the convention had not been exercised before.

### Spec check

- design.md "Locked harness run and Hypothesis_Telemetry", step 3, gave the Kotlin filter as `capme.properties.<task_id>.*`. With the literal task id this is `capme.properties.24.4.*`. The segments `24` and `4` are not valid Kotlin identifiers, and the runner uses `24_4` anyway. Nothing in the spec told the Verifier_Compiler which package a Kotlin harness file must declare. The Verifier reads only the spec and stubs, so it could not discover the runner's convention. It chose the package of the code under test. The spec was incomplete and the harness encoded the gap. Hence BOTH, not TEST_UPDATED: a harness fixed only by the Arbiter would follow `runner.py`, not the specification, and the next Kotlin harness (for example Property 20's Kotlin side) would repeat the fault.
- Property 33, Req 3.3, 16.4 and 16.6 are unaffected. Reading `src/android/app/src/main/kotlin/com/example/capme/mode/ModeDetector.kt`: `modeStatePayload` emits exactly the five permitted keys, and `sanitizedAffect` returns null for null input or `confidence < 0.40`, otherwise a copy holding only the six permitted keys. That is what the harness asserts. `modeStatePayload`, `CognitiveMode` and `ActivityState` are public, so a harness in another package can import them. The Builder's Kotlin code is expected to pass once the test is selected. This is NOT YET MEASURED.
- Design Amendment A has nothing on the Kotlin harness package, so it does not affect this dispute.

### What changed

- `.kiro/specs/capme-engine/design.md`, "Locked harness run and Hypothesis_Telemetry", step 3, Kotlin bullet: the filter now reads `capme.properties.<task_pkg>.*`, with `<task_pkg>` defined as the task id with `.` replaced by `_`. Every Kotlin harness file must declare `` package capme.properties.`<task_pkg>` `` (backticked because the segment starts with a digit). It must not use the package of the code under test, and it imports the public declarations it tests. No other design text changed.
- `tests/properties/android/24.4/ModeStatePrivacyPropertyTest.kt`: the package line became `` package capme.properties.`24_4` ``, and imports were added for `com.example.capme.mode.ActivityState`, `CognitiveMode` and `modeStatePayload`. No assertion, generator or run count changed. Under BOTH this edit is discarded, and the Verifier_Compiler regenerates the harness from the updated design.md. The edit shows the intended shape.
- No change to `src/`, `requirements.md`, `tasks.md` or the Python harness.

### Weakness noted, not changed

- The runner passes `-Pcapme.seed=<seed>`, but `build.gradle.kts` does not forward it to the test JVM and the harness's `checkAll(200, ...)` uses no fixed seed. So Kotest runs are not reproducible from the recorded seed. The design defines no Kotlin seed mechanism (there is no Kotlin counterpart to `_telemetry.ts`). That is a separate gap for a `verification-layer` task, not a cause of this failure.

### Recording

`record_arbiter_resolution` does not exist, so it was not called. The orchestrator records the resolution (BOTH), runs a Verifier_Compiler step to regenerate the 24.4 harness from the updated design.md, re-locks it and reruns the gate.

---

## Task 25.4: Kotlin compiler, Graph_Pruner, Viewport_Verifier and earcon dedupe (design components 6 to 9; Properties 18 to 22, 50)

- **Date:** 2026-11-10 (gate status timestamp 2026-11-10T12:35:36Z).
- **Gate status before arbitration:** ARBITRATING, three consecutive FAILED results, failing oracle `kotlin.runner` only, reason "locked harness failed".
- **Harness files:** `tests/properties/android/25.4/RenderingPropertyTest.kt`, `RenderingReflection.kt`, `DifferentialProperty22Test.kt` (fixtures in `tests/properties/android/25.3/fixtures/render/`).
- **Resolution:** TEST_UPDATED.

### Failure history, checked

- `verification/gate_status.json` names only `kotlin.runner`. `runner.py` reports `kotlin.runner` only when Gradle exits non-zero and no JUnit case from `app/build/test-results/testDebugUnitTest` reports a failure. So no Kotest test ran in any attempt. `verification/runs/25.4/{1,2,3}/` are empty and the log has no 25.4 row, so the Gradle message is NOT YET MEASURED.
- The package is correct this time (`capme.properties.`25_4``, per the 24.4 resolution), so the runner filter is not the cause.

### Cause

- `RenderingReflection.kt`, `D4Reflection.classes()`: the line `if (f.name.endsWith(".class")) names += "..." }` closed the inner lambda early. The next two `}` then closed the outer lambda and the function, which left `names += ...` and `return ...` at object-body level and one unmatched `}` at the end of the file. That is a Kotlin syntax error. The file is in the shared `test` source set, so `compileDebugUnitTestKotlin` failed before any test ran, whatever the Builder wrote. That matches three identical failures. It also breaks every other Android test in the source set, including the 24.4 harness, while the file is present.

### Other harness defects found by reading and fixed

These would have failed correct code once the file compiled.

- **Property 20 naive reference, path tie-break** (`bestPath`): `maxWithOrNull(... .thenByDescending { -size })` selected the path with the most intermediates. Req 7.7 requires fewest. It is now `.thenByDescending { size }` under `max`, which selects the fewest. The lexicographic tie-break was already correct and is unchanged.
- **Property 20 reachability check** (`reachabilityInvariant`): `queue.removeFirst()` was called inside the `filter` lambda, once per edge rather than once per visited node. That throws `NoSuchElementException` or skips nodes. It now dequeues once per iteration.
- **Graph generator** (`graphJson`): the chain edge `n_i→n_{i+1}` and a random edge for the same ordered pair could both be emitted with different weights. Req 7.7 identifies a path by its node `id` sequence, so the weight of such a path is undefined. `verifyBridges` and the naive reference took the first matching edge, which an implementation using ⊕ = max over parallel edges would legitimately disagree with. The generator now emits at most one edge per ordered pair. Node, status, weight and cycle generation are otherwise unchanged.
- **Property 22 TypeScript child** (`runTypeScript`): it ran `npx --no-install tsx -e ...` from the repository root. `tsx` is installed only in `src/desktop/node_modules`, and the root has no `package.json`, so `npx --no-install` would not find it. The driver now runs from `src/desktop`, from a temporary `.mts` file that imports `src/desktop/src/compiler/index.ts` by absolute file URL. Output is read before `waitFor`, so a large result cannot block the child on a full pipe. The driver logic, the inputs and the comparison are unchanged.

No assertion, property statement, run count or fixture changed. The edits fix syntax, two reference-oracle bugs that contradicted Req 7.7 and the reachability definition (Req 7.9), an input domain the spec leaves undefined, and how the child process is launched.

### Spec check

- Req 7.1 to 7.9, 8.1 to 8.9, 9.10 and Properties 18 to 21 and 50 are stated clearly enough. The faults were in the harness. design.md needs no change, hence TEST_UPDATED rather than BOTH.
- I read the Builder's `pruner/Pruner.kt` and `earcon/EarconEngine.kt`. Kept-node selection and order, direct-edge copying (kind, label, k and viaIds null, which Moshi omits), and the bridge choice (widest path, then a shortest path at that bottleneck, then smallest id at each step) agree with the corrected naive reference. `EarconEngine` emits play, stop, play for a changed cue and applies gating before dedupe, as the Property 50 checks expect. Whether the implementation passes is NOT YET MEASURED. The fixtures' `expected_plan` values and the TypeScript/Kotlin agreement were not executed.

### Weakness noted, not changed

- **Fixture location.** Property 22 in design.md names `tests/unit/fixtures/render/`. The Verifier put the fixtures in `tests/properties/android/25.3/fixtures/render/` so the Builder cannot write expected values (see its README). `tests/unit/fixtures/render/` does not exist. That choice is sound, but it diverges from design.md. The fixtures are not hash-locked under 25.4 because `lock_harness` hashes only `tests/properties/android/25.4/`. A later spec update should name the locked path and lock the fixtures. Under TEST_UPDATED I made no design.md edit.
- **Seed.** The Kotest checks do not use the recorded seed (same gap as in 24.4).

### Re-lock

I re-locked the harness with the `capme-verification` `lock_harness` tool for 25.4. `verification/harness_hashes.json` now holds the new hashes (for example `DifferentialProperty22Test.kt` `dfd80b66...`). The gate for 25.4 must be rerun.

### Recording

`record_arbiter_resolution` does not exist, so it was not called. The orchestrator records TEST_UPDATED, resets the failure count and reruns the 25.4 gate.

---

## Task 25.4 (second dispute): DEEP_AUDIT_MOBILE render fixture contradicts Req 6.13

- **Resolution:** TEST_UPDATED.
- **Files changed:** `tests/properties/android/25.3/fixtures/render/02_deep_audit_mobile.json` (expected_plan only), `tests/properties/android/25.3/fixtures/render/03_deep_audit_mobile_full.json` (new), `tests/properties/android/25.3/fixtures/render/README.md` (reading 12 added).

### Cause

The locked fixture `02_deep_audit_mobile.json` has a CSP with no `comparative_matrix` and no `hitl_proposal`, yet its `expected_plan` listed `EntityDeck` and `InlineDiffCard`. `EntityDeck` is the component of `comparative_matrix` and `InlineDiffCard` is the component of `hitl_proposal`. Req 6.13 says that if an optional CSP field is absent, the Presentation_Compiler omits the components for that field and renders the rest. The Verifier read Req 6.8 as "always render every listed component" and did not apply 6.13 to DEEP_AUDIT_MOBILE. The other fixtures already follow 6.13 (for example `01_glanceable_mobile.json` has no hero KPI card, pruned stack or thumb dock).

### Evidence

- The vanilla suite, written from the spec only, expects both components omitted for this CSP.
- The Builder changed both ports to follow 6.13: Kotlin `Compiler.kt` and TypeScript `plan.ts` (`deepAuditMobile` in each). Both ports must agree under Property 22, and the fixture was the only thing requiring the contradicting output.

### Changes

1. `02_deep_audit_mobile.json`: `expected_plan.components` is now `HeaderSummaryBar`, `CalloutBox` (`text` = `bluf_headline`), `EpistemicChips`. Nothing else in the file changed.
2. `03_deep_audit_mobile_full.json` (new): the same CSP plus a `comparative_matrix` with two non-anomalous entities `e1`, `e2` (one attribute, two cells citing `s1`, field names from the design.md CSP schema), a `hitl_proposal` (`human_rationale` "because"), and `allowedSurfaces` `["TAP"]`. Expected plan from Req 6.8, 6.11 and 6.13: `HeaderSummaryBar`; `CalloutBox`; `EntityDeck` with `entityIds` `["e1","e2"]` (one card per entity, CSP order; both entities are non-anomalous so no ordering reading is needed); `EpistemicChips`; `InlineDiffCard` with `rationale` "because" and `approve` "TAP" (6.11: DEEP_AUDIT_MOBILE's active surfaces are {TAP}, and TAP is allowed). No `FoldedDagTD` (no `visual_topology`) and no `PinForDesk` (6.8 lists no pin control for this cell when approval is possible; 6.12 applies only when no active surface is allowed).
3. README: reading 12 records how 6.13 applies on DEEP_AUDIT_MOBILE.

The prop names (`entityIds`, `rationale`, `approve`) and keys are a fixture format reading, as in the existing fixtures. The spec defines which components render, not their prop schemas. In particular, Req 6.8 describes a Before/After toggle, but the plan carries no `state_before`/`state_after` props; the renderer is assumed to read them from the CSP. This fixture does not check that.

### Next steps

The gate has NOT been re-run, and the harness has NOT been re-locked by this step. The orchestrator must re-lock the 25.4 harness with `lock_harness` and re-run the 25.4 gate. Whether both ports pass the new fixtures is NOT YET MEASURED. The fixture directory is still outside the 25.4 hash set (see the earlier 25.4 entry), so a re-lock does not hash these fixtures.

### Recording

`record_arbiter_resolution` does not exist, so it was not called. The orchestrator records TEST_UPDATED.
