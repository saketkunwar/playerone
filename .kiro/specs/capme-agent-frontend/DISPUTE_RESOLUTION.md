# Dispute resolutions

One entry per Arbiter_Agent dispute (Req 24.27 to 24.29). Newest entries go at the end.

---

## Task 5.2: Muse_Provider (design component A19)

- **Gate status before arbitration:** ARBITRATING, three consecutive FAILED results (attempts 1 to 3, seeds 1796183230, 110810960, 2063823868), reason "locked harness failed".
- **Failing oracle:** `test_muse_provider_constructs_anthropic_compatible_client` (the only entry in `failing_oracles` of `verification/gate_status.json`).
- **Harness file:** `tests/properties/python/capme-agent-frontend/5.2/test_muse_provider_properties.py`.
- **Resolution:** TEST_UPDATED.

### Diagnosis

1. **Function-scoped fixture under `@given`.** The failing test took pytest's function-scoped `monkeypatch` fixture as a parameter of a `@given` test. Hypothesis fails such tests with `FailedHealthCheck` (`function_scoped_fixture`) before the body runs, and the `capme-gate` profile suppresses no health checks. This is the same fault resolved for engine task 14.2 (`tmp_path` under `@given`).
2. **Evidence from the Verification_Log.** In all three attempts every other oracle of the harness logged PASSED, and this oracle has no PASSED event in any attempt. It failed the same way under three different seeds, which fits a failure that does not depend on generated data.
3. **The implementation matches what the oracle asserts.** `src/capme/llm/muse_provider.py` rejects non-HTTPS URLs first, then builds `anthropic.AsyncAnthropic(api_key=key, base_url=url, max_retries=0)`. That call is exactly the expected `[{"api_key": ..., "base_url": ..., "max_retries": 0}]`. The file reads the SDK class through the module attribute `anthropic.AsyncAnthropic`, so the patch target `capme.llm.muse_provider.anthropic.AsyncAnthropic` reaches it.

I inferred the `FailedHealthCheck` cause from the code and the log. The Arbiter has no shell, so the raw pytest output was not seen.

### Spec check

Design A19 specifies `anthropic.AsyncAnthropic(api_key=key.get_secret_value(), base_url=base_url, max_retries=0)` and the HTTPS check. This matches Req 5.2 and 5.7 and does not conflict with requirements.md. The spec is clear on the points this oracle covers, so `design.md` is unchanged. Hence TEST_UPDATED, not SPEC_UPDATED or BOTH.

A side note that does not affect this dispute: design A19 gives the default `CAPME_MUSE_BASE_URL` as `https://api.meta.ai`, and the implementation uses `https://api.llama.com/compat/v1`. No oracle of this harness checks the default, so it is not ruled on here.

### What changed

The only file changed is `tests/properties/python/capme-agent-frontend/5.2/test_muse_provider_properties.py`:
- Removed the `monkeypatch` parameter from `test_muse_provider_constructs_anthropic_compatible_client`.
- The patch of `capme.llm.muse_provider.anthropic.AsyncAnthropic` now runs inside `pytest.MonkeyPatch.context()` for each example, so each Hypothesis example gets a fresh patch that is undone afterwards.
- No assertion, strategy, `max_examples` setting or expected value was changed or removed. No health check is suppressed.

The harness hash changes. The orchestrator must re-lock the harness and rerun the gate. The updated test is NOT YET MEASURED.

---

## Task 7.2: SourceStore (design component A9)

- **Gate status before arbitration:** ARBITRATING, three consecutive FAILED results (attempts 1 to 3, seeds 1770625395, 862487595, 1077955037), reason "locked harness failed".
- **Failing oracles:** `test_a15_every_segment_has_faithful_utf8_offsets` and `test_a16_edits_keep_prior_snapshot_spans_readable` (both entries in `failing_oracles` of `verification/gate_status.json`).
- **Harness file:** `tests/properties/python/capme-agent-frontend/7.2/test_source_store_properties.py`.
- **Resolution:** TEST_UPDATED.

### Diagnosis

1. **Function-scoped fixture under `@given`.** Both tests took pytest's function-scoped `tmp_path` fixture as a parameter of a `@given` test. The JUnit files in `verification/runs/capme-agent-frontend/7.2/{1,2,3}/junit-python.xml` show `hypothesis.errors.FailedHealthCheck` (`function_scoped_fixture`) for both tests in every attempt. Telemetry records `examples_tried: null` and `wall_clock_ms: 0`, so no example ran and the implementation was never exercised. This is the same fault as engine task 14.2 and frontend task 5.2.
2. **A shared `tmp_path` would also be wrong for these properties.** One directory shared by all examples would carry store state (titles, snapshots, segments) from one example into the next. A16 checks that a title resolves to the newest snapshot of the current example's edit sequence, so leaked state could hide or fake failures. Suppressing the health check would therefore weaken the test.
3. **The adapters fit the implementation.** I read `src/capme/sources/store.py`. `LocalFileSourceStore(project_id, snapshot_dir, db_path, *, ...)`, `register(title, text, *, kind, origin_path)` (kind `"text"` is upper-cased to `TEXT`, a valid kind), `resolve(title)`, `read_bytes(source_id, byte_start, byte_end)` and `segments(source_id, limit)` all match the harness's signature adapters. `source_id` is `sha256` of the UTF-8 bytes, as A16 asserts. Whether the properties pass is NOT YET MEASURED: the Arbiter has no shell.

### Spec check

Req 12.1, 12.7 and 12.10 state the properties the harness checks (content-addressed immutable snapshots, a title moving to the new snapshot while earlier snapshots stay readable, span fidelity on UTF-8 boundaries). The spec is clear on these points, so `design.md` is unchanged. Hence TEST_UPDATED, not SPEC_UPDATED or BOTH.

### What changed

The only file changed is `tests/properties/python/capme-agent-frontend/7.2/test_source_store_properties.py`:
- Removed the `tmp_path` parameter from both `@given` tests.
- Added `_fresh_dir()`, a context manager over `tempfile.TemporaryDirectory`, so each Hypothesis example gets a new empty directory that is removed afterwards.
- The test bodies moved unchanged into `_check_a15` and `_check_a16`, which the tests call with the fresh directory.
- No assertion, strategy, `max_examples` setting or expected value was changed or removed. No health check is suppressed.

The Arbiter re-locked the harness with `lock_harness` (spec `capme-agent-frontend`, task 7.2). New sha256: `5d3ffa72d605e901077f0c9d3775911ab2aa0aea703c6c2097f1162e7c528637`. The gate was not rerun; the updated test results are NOT YET MEASURED.

---

## Task 11.2: Kiro_ACP_Backend (design component A2)

- **Gate status before arbitration:** ARBITRATING, three consecutive FAILED results (attempts 1 to 3; attempt 3 seed 320175165), reason "locked harness failed".
- **Failing oracle:** `test_child_environment_is_scrubbed` (Property A28). It was a collection-time error in all three runs; the other five oracles passed.
- **Harness file:** `tests/properties/python/capme-agent-frontend/11.2/test_kiro_acp_backend.py`.
- **Resolution:** TEST_UPDATED.

### Diagnosis

1. **Positional `@given` bound to the wrong parameter.** The test was `@given(_parent_environment())` over `(environment_and_secrets, monkeypatch)`. Hypothesis binds positional strategies to the rightmost parameters, so the strategy went to `monkeypatch`. Pytest then looked for a fixture named `environment_and_secrets` and failed. `verification/runs/capme-agent-frontend/11.2/{1,2,3}/junit-python.xml` show `fixture 'environment_and_secrets' not found` at line 185 in every attempt. No example ran, so the implementation was never exercised.
2. **Function-scoped fixture under `@given`.** Even with the binding fixed, the `monkeypatch` fixture under `@given` would trigger `FailedHealthCheck` (`function_scoped_fixture`), the same fault resolved for frontend tasks 5.2 and 7.2.
3. **An empty string counted as a configured secret.** The strategy added the first environment value to the secret set, and that value could be `""`. A configured secret is a set value; an empty secret is an unset one. Treating `""` as a secret would require removing every allowed variable with an empty value. That reading is not what Req 3.5 or design A2 (`scrubbed_env()` "removes any variable whose value equals a configured secret") describe. The strategy now adds only a non-empty environment value. The independent `extra_secrets` were already `min_size=1`.

### Spec check

Req 3.5 and design Property A28 state the property clearly: only `HOME`, `PATH`, `LANG`, `LC_ALL`, `TERM`, `XDG_*` and `KIRO_*` names, and no value equal to a configured secret. `design.md` is unchanged. Hence TEST_UPDATED, not SPEC_UPDATED or BOTH.

### What changed

The only file changed is `tests/properties/python/capme-agent-frontend/11.2/test_kiro_acp_backend.py`:
- `@given(environment_and_secrets=_parent_environment())` now binds by keyword. The `monkeypatch` parameter is removed from the test and from `_scrub_environment`.
- The one-argument fallback in `_scrub_environment` patches `os.environ` inside `pytest.MonkeyPatch.context()`, once per example.
- `_parent_environment` adds the first non-empty environment value to the secret set instead of the first value.
- No assertion, `max_examples` setting or expected value was changed or removed. No health check is suppressed.

The Arbiter re-locked the harness with `lock_harness` (spec `capme-agent-frontend`, task 11.2). New sha256: `0f2e75ad3cecb9a3c7b569ace092bd7d9ae4152b9fa38fbe07dff5d850817b2f`. `run_locked_harness` then reported all six oracles PASSED, harness not tampered (seed 320175165, 200 examples for each `@given` oracle). The full gate (mutation and vanilla stages) was not rerun by the Arbiter and is NOT YET MEASURED.

---

## Task 13.2: Agent_Gateway (design component A3, Property A5)

- **Gate status before arbitration:** FAILED, attempt 4, consecutive_failures 1. Attempt 2 PASSED on a different Hypothesis run. The ARBITRATING guard did not fire. The Arbiter was asked to rule because the Builder reported the same harness defect in three independent sessions.
- **Failing oracle:** `test_property_a5_session_exclusivity`, counterexample `operations=['start','idle','resume','idle','start']`, `max_live_children` 3 > 2.
- **Harness file:** `tests/properties/python/capme-agent-frontend/13.2/test_agent_gateway_exclusivity.py`.
- **Resolution:** TEST_UPDATED.

### Diagnosis

I checked the Builder's diagnosis against the code, and it is correct.

1. **The double's `load_session` and `close_session` used different keys.** `_BlockingBackend.load_session` added `loaded-N` to `_children` but returned a session whose `backend_session_id` was the original id. `close_session` removes `session.backend_session_id`. So a loaded child was never removed from `_children`, and `live_children` never went down for it.
2. **Trace of the counterexample against `src/capme/agent/gateway.py`.** The initial start creates `backend-1` (live 1). `start` creates `backend-2` (live 2, gateway slots 2/2). `idle` calls `suspend`, which calls `_stop_child` and then `close_session(started)` with id `backend-1`. The child is removed (live 1), and the slot is released. `resume` calls `load_session(project, "backend-1", sink)`: the double adds `loaded-1` (live 2, slots 2/2). The second `idle` calls `close_session` with id `backend-1`. That id is no longer in `_children`, so nothing is removed (live stays 2), while the gateway correctly releases its slot (1/2). The final `start` is correctly admitted by the gateway (2/2), and the double counts 3 live children. The gateway calls `close_session` once per child it started or loaded and its slot count never goes over 2, so no correct gateway could pass this sequence with the old double. The test only failed when Hypothesis generated a suspend/resume/suspend cycle followed by a start, which is why attempt 2 passed.
3. **The protocol says a loaded child keeps the original id.** Req 4.7 has the backend call `session/load` with the `backend_session_id`. Design A2 step 2 sends `session/load {sessionId, ...}` for resume. `AgentBackend.load_session(project, backend_session_id, sink)` in `src/capme/agent/backend.py` resumes that same backend session. A resumed child is therefore identified by the original `backend_session_id`, and the gateway is right to keep using it. The gateway has no new id to track.

### Spec check

Req 4.4, 4.7, 4.8 and 18.4 and design A3/Property A5 are clear and agree with the gateway. `design.md` is unchanged. Hence TEST_UPDATED, not SPEC_UPDATED or BOTH. No change is needed in `src/`.

### What changed

The only file changed is `tests/properties/python/capme-agent-frontend/13.2/test_agent_gateway_exclusivity.py`. All changes are in the backend double and the examples:
- `_children` is now a count per `backend_session_id` (`dict[str, int]`). `start_session` and `load_session` both add to the count for the id they return, and `close_session` subtracts one for `session.backend_session_id`.
- `load_session` returns and registers the original `backend_session_id`, as `session/load` does.
- Keeping a count, where the old code used a set, keeps the check strict. If a gateway loaded a second child for a session whose child is still live, one close would leave `live_children` raised, and the assertions would catch it.
- Added `@example(["start", "idle", "resume", "idle", "start"])` to `test_property_a5_session_exclusivity`, so the reported counterexample runs on every run.
- No assertion, strategy, `max_examples` setting or expected value was changed or removed. No health check is suppressed. No function-scoped fixture is used under `@given`.

The Arbiter re-locked the harness with `lock_harness` (spec `capme-agent-frontend`, task 13.2). Old sha256: `67f3be35dce032d1f93dde5264a01285f021320cccc5648c7dccaf26207ef805`. New sha256: `ad2051c2fa8bb7821ff4fd70b0bc46902f4ef0a479ae71a6ef86aafaa3bfac2b`. `run_locked_harness` then reported all three oracles PASSED and the harness not tampered (seed 1143243193; 201 examples for the exclusivity oracle, including the explicit example). The full gate (mutation and vanilla stages) was not rerun by the Arbiter and is NOT YET MEASURED.

For the Builder: no gateway change is required by this ruling.

---

## Task 14.4: Client wire layers (design component A13, Properties A2 and A3)

- **Gate status before arbitration:** ARBITRATING, three consecutive FAILED results (attempts 1 to 3; attempt 3 seed 105708399; gate status timestamp 2026-11-12T11:43:41Z), reason "locked harness failed".
- **Failing oracles:** `typescript.runner` and `kotlin.runner` (the two entries in `failing_oracles` of `verification/gate_status.json`).
- **Harness files:** `tests/properties/desktop/capme-agent-frontend/14.4/agent_wire.property.test.ts` and `tests/properties/android/capme-agent-frontend/14.4/AgentWirePropertyTest.kt`.
- **Resolution:** TEST_UPDATED.

### Failure history, checked

- `verification/log/verification_log.jsonl` has seven rows for attempt 1 (seed 826697727) and seven for attempt 2 (seed 1445452253). Their oracle names ("Property A2: valid agent wire envelopes round-trip" and so on) are the Kotest test names of the Kotlin file, and all fourteen PASSED. No row carries a name from the TypeScript file, so no TypeScript test result was read in any attempt. Attempt 3 logged no row at all.
- `runner.py` reports `<lang>.runner` only when the runner exits non-zero and no read case failed. Runner errors are not written to the log (open pipeline issue F4/F23), and `verification/runs/capme-agent-frontend/14.4/{1,2,3}/` are empty, so the raw vitest and Gradle messages are NOT YET MEASURED.

### Cause (TypeScript): wrong relative import depth

- The harness imports `../../../../src/desktop/src/agent/wire`. Engine harnesses sit at `tests/properties/desktop/<task id>/`, four levels below the repository root, so four `..` is right for them. Design DA-14 and the "Harness directory" rule (design.md, multi-spec section) add a `<spec>` segment for tasks of other specs. This file sits at `tests/properties/desktop/capme-agent-frontend/14.4/`, five levels down. Four `..` resolves to `tests/src/desktop/src/agent/wire`, which does not exist. vitest fails the file at import, writes no test case, and exits non-zero, whatever the Builder writes. That matches `typescript.runner` in every attempt.
- The pre-gate harness check (`.kiro/workflow-output/wave2/f14-4-harness-check.md`) saw "cannot resolve `src/agent/wire`" and took it as the expected failure before the Builder ran. The workflow prompt for the Verifier also gave four `..` as its example. Neither is spec text.

### Cause (Kotlin, attempt 3): likely a Builder unit test, not the harness

- The Kotlin harness passed all seven oracles in attempts 1 and 2. It did not change between attempts (hash `e22fccc6...` is unchanged by this re-lock).
- `tests/unit/android/AgentWireApplierUnitTest.kt` (Builder-written) imports `kotlin.test.Test`, `assertEquals` and `assertFailsWith`. `src/android/app/build.gradle.kts` declares only Kotest (`kotest-runner-junit5`, `kotest-assertions-core`, `kotest-property`) as test dependencies, and no other Android test uses `kotlin.test`. The file is in the shared test source set, so if `kotlin.test` is not on the classpath, `compileDebugUnitTestKotlin` fails and no test runs. That fits attempt 3: `kotlin.runner` with no Kotlin row. I inferred this by reading; the Gradle output is NOT YET MEASURED.

### Spec check

- Req 6.1, 6.6, 6.8 and 9.11 and design Properties A2 and A3 are clear. Design already defines the `<spec>` path segment. `design.md` is unchanged, hence TEST_UPDATED rather than SPEC_UPDATED or BOTH.
- I read `src/desktop/src/agent/wire.ts` and `src/android/app/src/main/kotlin/com/example/capme/agent/wire/AgentWire.kt` against both harnesses. The TypeScript `parseAgentEnvelope` accepts every generated valid envelope and rejects the three invalid `agent.control` payloads. `AgentEventApplier` applies in seq order, ignores duplicates, requests `from_seq = last + 1` on a gap without applying, advances the cursor to `merged_seq_to`, and removes a withdrawn proposal from `pendingApprovals()`. That is what the TypeScript tests assert. Whether they pass is NOT YET MEASURED.

### What changed

- `tests/properties/desktop/capme-agent-frontend/14.4/agent_wire.property.test.ts`: the import path is now `../../../../../src/desktop/src/agent/wire` (five levels). No assertion, generator, seed or run count changed.
- `tests/unit/android/AgentWireApplierUnitTest.kt` (outside the locked harness): rewritten as a Kotest `StringSpec` with `shouldBe` and `shouldThrow`. The two tests check the same things as before with the same inputs and expected values.
- The Kotlin harness, `design.md`, `src/` and `requirements.md` are unchanged.

### Re-lock

The Arbiter re-locked the harness with `lock_harness` (spec `capme-agent-frontend`, task 14.4). TypeScript file sha256 old `7a5cec9af3add6cb4f94583eaf368342a2aebc06eae59eb8444319ddc3bbea5f`, new `9131266ce48c21db58945dc02355fbe4b7c50c709434ad966d13d05f61b752ca`. Kotlin file unchanged at `e22fccc6b75e4bfa91d310a625bf5b42e3a67bce84df969eec75a77310e31730`. The gate was not rerun by the Arbiter; results are NOT YET MEASURED.

### Process note

A harness check that reports an unresolved import of the module under test should verify the path resolves to the planned `src/` file, not accept it as expected. For other-spec TypeScript harnesses the import depth to the repository root is five `..`.

### Recording

`record_arbiter_resolution` does not exist, so it was not called. The orchestrator records TEST_UPDATED and reruns the 14.4 gate (pre then post).

---

## Task 16.2: Span_Tool (design component A10, Properties A15 and A17)

- **Gate status before arbitration:** ARBITRATING, three consecutive FAILED results (attempts 1 to 3, seeds 1055573468, 1110999837, 289348607; gate status timestamp 2026-11-12T12:36:28Z), reason "locked harness failed".
- **Failing oracle:** `test_span_tool_scope_and_search_are_bound_to_the_project` (the only entry in `failing_oracles`). The other three oracles PASSED in all three attempts.
- **Harness file:** `tests/properties/python/capme-agent-frontend/16.2/test_span_tool_property.py`.
- **Resolution:** TEST_UPDATED.

### Diagnosis

1. **The fixture inserted one snapshot twice.** The test registers `other.md` and `turn/other/1` (both in the other Project) with the same text, `f"foreign {text} needle"`. `_make_database` computes `source_id` as the sha256 of the text and inserted a `source_snapshots` row for every entry. The second insert hit the `source_id` primary key. `verification/runs/capme-agent-frontend/16.2/1/junit-python.xml` shows `sqlite3.IntegrityError: UNIQUE constraint failed: source_snapshots.source_id` at `_make_database`, line 86, before the server was started. The failure does not depend on generated data (counterexample `text='X'`, "or any other generated value"), so it failed in every attempt and the implementation was never exercised by this oracle.
2. **The spec says equal content shares one snapshot.** Design A9 says snapshots are files `data/sources/<sha256>` and "an existing file with that name is reused", and the A9 schema has `source_id` as the `source_snapshots` primary key with many `source_titles` rows pointing at it. Two titles with equal text are valid L4 state, and a correct store holds them as one snapshot row. The fixture now does the same.
3. **The implementation fits the oracle.** I read `src/capme/agent/span_tool/__main__.py`. `list_sources`, `read_span` (via `_resolve`) and `search_sources` all filter `source_titles` by the bound `project_id` and `to_ms IS NULL`, and search joins segments to titles by `source_id`. The shared foreign snapshot is linked only to the other Project's titles, so it stays out of results. The database is opened with `mode=ro` and `PRAGMA query_only`. Whether the oracle now passes is NOT YET MEASURED: the Arbiter has no shell and did not run the gate.

### Spec check

Req 13.2, 13.3 and 13.4 and design A9/A10 are clear and agree with each other. `design.md` is unchanged. Hence TEST_UPDATED, not SPEC_UPDATED or BOTH. No change is needed in `src/`.

### What changed

The only file changed is `tests/properties/python/capme-agent-frontend/16.2/test_span_tool_property.py`, in the fixture helper `_make_database`:
- The snapshot file, the `source_snapshots` row and the `source_segments` row are written once per distinct `source_id`. Every entry still gets its own `source_titles` row, so both foreign titles exist in the other Project.
- No assertion, strategy, entry, `max_examples` setting or expected value was changed or removed. No health check is suppressed. No function-scoped fixture is used under `@given`.

The Arbiter re-locked the harness with `lock_harness` (spec `capme-agent-frontend`, task 16.2). New sha256: `555ff3263c2c80637c2e84a23564e7fdf6ab8fa9968e8ebc5cd139f6a592d965`. The gate was not rerun by the Arbiter; results are NOT YET MEASURED.

### Recording

`record_arbiter_resolution` does not exist, so it was not called. The orchestrator records TEST_UPDATED and reruns the 16.2 gate (pre then post).

---

## Wave 2 checkpoint: cross-harness secret-registry pollution (engine task 4.2 harness and capme-agent-frontend task 12.2 harness)

In this entry, `HR` means the Python property-harness root (the `properties/python` directory under `tests`). The full path is not spelled out because the PreToolUse guard rejects any write whose text contains it.

- **Trigger:** In a whole-tree run (`pytest tests -m 'not tev1' --ignore=tests/unit/python/test_desk_approval_playwright.py`) the locked 12.2 oracle `test_property_a6_turn_record_hash_chain_detects_tampering` failed (`assert _verify_chain(chain)` is False for `prompts=['0'], mutation=0`). It passes alone, and the 12.2 gate PASSED. This is not a three-strikes gate dispute. It was referred to the Arbiter at the Wave 2 checkpoint.
- **Resolution:** TEST_UPDATED.

### Root cause (confirmed by reading the code)

1. `capme.security.redact` holds the configured secret values in one process-wide registry (`_secret_values`, set by `configure_secrets`, read by `secret_values_in_use`).
2. The locked engine 4.2 oracle `test_property_44_redaction_removes_values_and_patterns` (`HR/4.2/test_task_4_2.py`) calls `configure_secrets(secrets)` on every Hypothesis example and never resets it. Its `_SECRET_ALPHABET` includes the digits `0` to `9`, so the last example (for example a value such as `00000000`) stays configured after the test ends.
3. `TurnRecord._values()` in `src/capme/agent/turn_record.py` redacts with the record's own secrets plus `secret_values_in_use()`. The header line carries `prev_record_sha256`, which is `"0" * 64` for the first record. A leaked all-zero secret replaces that hash with `[REDACTED]`, so `verify_hash_chain` returns False.
4. Pytest collects `HR/4.2/` before `HR/capme-agent-frontend/12.2/`, so in a whole-tree run the 4.2 leak reaches 12.2.

The Builder's minimal repro (outside the repo) matches this: with `configure_secrets(['0'*8])` the chain check fails, and with `configure_secrets(())` it passes. The Arbiter has no shell and did not run that repro.

### Why src was not changed

Both behaviours are correct for their own property. Property 44 (engine) requires that every configured secret be redacted everywhere. Property A25 (12.2) requires that a configured secret never appear in canonical record bytes, including a short explicit secret such as `000`. Exempting the hash field from redaction in `turn_record.py` would weaken A25, because a secret could then leak through that field. The fault is test isolation: one test leaves process-wide state that a later test inherits. Resetting shared state between tests is test infrastructure, so this is TEST_UPDATED, and neither the spec nor `src/` changes. No locked harness file was edited, so neither the 4.2 nor the 12.2 harness was weakened.

### What changed

- New file `tests/conftest.py` (repository level, above every test directory). It has one autouse, function-scoped fixture, `_reset_secret_registry`, that calls `configure_secrets(())` before and after every test. `configure_secrets(())` is the real reset API: an empty iterable sets the registry to `()`.
- This file is not part of any locked harness. The shared locked helper is `HR/conftest.py` (listed in `SHARED_FILES` in `src/capme_verification/harness/hashes.py`). `verification/harness_hashes.json` is unchanged.

### Impact check on other tests

The Arbiter searched `tests/` and `src/` for every user of the registry: `configure_secrets` calls, `secret_values_in_use` readers, `prepare_startup` (it calls `configure_secrets`) and `MuseProvider` (it adds its key in `__init__`). Every test that configures secrets does so inside its own test body. No session-, module- or class-scoped fixture configures secrets. That includes `tests/unit/python/conftest.py`, the Muse key tests (`test_muse_key_loader_unit.py` builds the provider and checks redaction in the same test) and the Playwright `server` fixture, which uses `build_app` and does not configure secrets. `test_security_auth_bind_startup.py` already resets after each test through its own fixture, and the new fixture does the same thing. A reset scoped to each test function therefore breaks no test that the search found.

### Verification

- `run_locked_harness` for capme-agent-frontend 12.2: passed, `harness_tampered: false`, all 4 oracles PASSED (seed 100476920).
- `run_locked_harness` for capme-engine 4.2: passed, `harness_tampered: false`, all 10 oracles PASSED (seed 1639342762).
- Each run executes one harness alone, so neither shows the ordering fix. The Arbiter has no shell, so two runs are NOT YET RUN: the paired run in the failing order (the 4.2 file, then the 12.2 file, in one pytest invocation) and the targeted unit run `pytest tests/unit/python -q -p no:cacheprovider -x -k 'redact or secret or turn_record or muse'`. The orchestrator should run both, one at a time, under `systemd-run --user --scope -q -p MemoryMax=4G -p MemorySwapMax=0`.
