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

---

## Task 18.6: Permission_Bridge (design component A6, Properties A7 to A11)

- **Gate status before arbitration:** ARBITRATING, three consecutive FAILED results (attempts 1 to 3; attempt 1 seed 50544025, attempt 2 seed 372705210, attempt 3 seed 400338446; gate status timestamp 2026-11-13T04:14:05Z), reason "locked harness failed".
- **Failing oracles:** `test_a7_agent_prose_cannot_change_deterministic_action` and `test_a8_tool_kind_mapping_is_fixed_and_fails_closed` (both entries in `failing_oracles` of `verification/gate_status.json`). A9, A10 and A11 PASSED in all three attempts.
- **Harness file:** `tests/properties/python/capme-agent-frontend/18.6/test_permission_bridge.py` (locked by task 18.5).
- **Resolution:** TEST_UPDATED.

### Diagnosis

1. **Function-scoped fixture under `@given`.** Both tests took pytest's function-scoped `tmp_path` fixture as a parameter of a `@given` test. `verification/runs/capme-agent-frontend/18.6/{1,2,3}/junit-python.xml` show `hypothesis.errors.FailedHealthCheck` (`function_scoped_fixture`) for both tests in every attempt. Telemetry for attempt 3 records `examples_tried: null` and `wall_clock_ms: 0`, so no example ran and `build_action` was never exercised by these oracles. This is the same fault as engine task 14.2 and frontend tasks 5.2 and 7.2.
2. **A shared directory would also be weaker.** Each example writes `tracked.txt`, and `build_action` reads it into `state_before`. A fresh directory per example keeps one example's filesystem state out of the next, so suppressing the health check was not chosen.
3. **The implementation fits the oracles.** I read `build_action(request, root, fs)` in `src/capme/agent/permission.py`. It reads only `tool_call.kind`, `raw_input`, locations and MCP identity, never the agent message, and maps edit, delete, move, execute and fetch to FILE_WRITE, FILE_DELETE, FILE_MOVE, COMMAND_EXEC and NETWORK, with OTHER for unknown or incomplete data. That is what A7 and A8 assert.

### Spec check

Req 9.1 to 9.3 and 20.2 and design A6 and Property A7 are clear on the points these oracles cover and agree with each other. `design.md` is unchanged. Hence TEST_UPDATED, not SPEC_UPDATED or BOTH. No change is needed in `src/`.

### What changed

The only file changed is the harness file named above:
- Removed the `tmp_path` parameter from both `@given` tests.
- Added `_fresh_dir()`, a context manager over `tempfile.TemporaryDirectory` (path resolved, as `tmp_path` is), so each Hypothesis example gets a new empty directory that is removed afterwards.
- The test bodies moved unchanged into `_check_a7` and `_check_a8`, which the tests call with the fresh directory.
- No assertion, strategy, `max_examples` setting or expected value was changed or removed. No health check is suppressed.

### Re-lock and run

The Arbiter re-locked the harness with `lock_harness` (spec `capme-agent-frontend`, task 18.6). New sha256: `4142d8bed3a1a3df16d60a2fcedb625dac4d3e45ec0e4f59d715edb8f85f0a32`. `run_locked_harness` then reported all five oracles PASSED and the harness not tampered (seed 400338446; A7 200 examples, A8 6, A9 56, A10 6, A11 3). The full gate (mutation and vanilla stages) was not rerun by the Arbiter and is NOT YET MEASURED.

### Recording

`record_arbiter_resolution` is not available in this session, so it was not called. The orchestrator records TEST_UPDATED and reruns the 18.6 gate (pre then post).

---

## Task 19.2: Work_Verifier (design component A8, Properties A13 and A14)

- **Gate status before arbitration:** ARBITRATING (`.kiro/workflow-output/capme-agent-frontend/19.2/gate.json`), three consecutive FAILED results (attempts 1 to 3; attempt 3 seed 2121218642), reason "locked harness failed".
- **Failing oracles:** `test_a13_non_git_diff_is_the_hash_reference` and `test_a13_git_diff_uses_the_work_tree_snapshot`. The other three oracles (`test_a13_tracks_rename_binary_and_symlink_changes`, `test_a13_non_git_limit_marks_diff_unavailable`, `test_a14_stale_iff_later_same_session_mutation`) PASSED in all three attempts.
- **Harness file:** `tests/properties/python/capme-agent-frontend/19.2/test_work_verifier_properties.py` (locked by task 19.1).
- **Resolution:** TEST_UPDATED.

### Diagnosis

1. **Function-scoped fixture under `@given`.** `test_a13_non_git_diff_is_the_hash_reference` took pytest's `tmp_path` as a parameter of a `@given` test. `verification/runs/capme-agent-frontend/19.2/{1,2,3}/junit-python.xml` show `hypothesis.errors.FailedHealthCheck` (`function_scoped_fixture`) in every attempt, so no example ran. Suppressing the health check would not work either: the body calls `root.mkdir()` on a fixed path, so the second example would hit `FileExistsError`, and files from one example would leak into the next. This is the same fault resolved for tasks 5.2, 7.2 and 18.6.
2. **Git fixture setup depended on the operator's global git config.** `test_a13_git_diff_uses_the_work_tree_snapshot` failed in every attempt at the fixture's `git commit` with exit status 128, before the Work_Verifier was called. The machine's `~/.gitconfig` sets `commit.gpgsign = true` with a signing key. A non-interactive gate run cannot sign, so the commit fails. The test passed `user.name` and `user.email` but did not isolate itself from the rest of the global config. I inferred the gpg cause from the config and the exit code; stderr was not captured in the JUnit file.
3. **The implementation was not the cause.** `snapshot` and `compute_work_diff` in `src/capme/agent/work/diff.py` run only read-only git commands (`rev-parse`, `status --porcelain`, `ls-files --modified --others --exclude-standard`), so signing config does not affect them. The adapter names (`snapshot`, `compute_work_diff`, `available`, `reason`, `changes[].path`) match.

### Spec check

Req 11.1, 11.2 and 11.6 and design A8 with Properties A13 and A14 are clear on what these oracles check. `design.md` is unchanged. Hence TEST_UPDATED, not SPEC_UPDATED or BOTH. No change is needed in `src/`.

### What changed

The only file changed is `tests/properties/python/capme-agent-frontend/19.2/test_work_verifier_properties.py`:
- Removed `tmp_path` from the `@given` test. Added `_fresh_dir()`, a context manager over `tempfile.TemporaryDirectory`, so each example gets a new empty directory. The body moved unchanged into `_check_a13_non_git`.
- The git fixture's `init`, `add` and `commit` calls run with `GIT_CONFIG_GLOBAL=/dev/null` and `GIT_CONFIG_NOSYSTEM=1`, and the commit also passes `-c commit.gpgsign=false`. This affects only fixture setup. The Work_Verifier calls still run in the normal environment.
- No assertion, strategy, `max_examples` setting or expected value was changed or removed. No health check is suppressed.

### Re-lock and run

The Arbiter re-locked the harness with `lock_harness` (spec `capme-agent-frontend`, task 19.2). Old sha256: `ca57fe17649b885934e83075fcfaf22cc2c848a1165c5aadf8a7c6d6d0fd5e79`. New sha256: `ae6dfe450fc14a086f69adcbe7d43ae584eafd7ae4e949d3eaf510eb10c2019a`. `run_locked_harness` then reported all five oracles PASSED and the harness not tampered (seed 2121218642; 35 examples for the non-git A13 oracle, 50 for A14). The Arbiter did not rerun the full gate (mutation and vanilla stages), so those results are NOT YET MEASURED.

### Process note

A locked harness that creates git commits should isolate its setup from global and system git config. This machine signs commits by default.

### Recording

`record_arbiter_resolution` is not available to the Arbiter step, so it was not called. The orchestrator records TEST_UPDATED for 19.2 and reruns the gate (pre then post).

---

## Task 20.2: Ungated action detection (design component A7, Properties A12 and A32)

- **Gate status before arbitration:** ARBITRATING (`.kiro/workflow-output/capme-agent-frontend/20.2/gate.json`), three consecutive FAILED results (attempt 1 seed 29565131, attempt 2 seed 232527713, attempt 3 seed 1613865633), reason "locked harness failed".
- **Failing oracles:** `test_a12_ungated_detection_is_complete_and_sound` and `test_a32_completed_state_changing_calls_are_classified_exactly_once`, CAUGHT_BUG in all three attempts (`verification/log/verification_log.jsonl`).
- **Harness file:** `tests/properties/python/capme-agent-frontend/20.2/test_ungated.py` (locked by task 20.1).
- **Implementation read:** `src/capme/agent/ungated.py`, `detect_ungated_actions`.
- **Resolution:** BOTH.

### Diagnosis

The three shrunk counterexamples each show a different fault. None is an implementation bug.

1. **The oracle depends on inputs the detector never receives (harness fault).** Attempt 1, A12: ASK, no tool calls, Work_Diff `[a]`, `approved_command=True`. The reference treats `a` as explained by an approved command. But `Case.approved_command`, `policy_command`, `approved_targets` and `policy_targets` are drawn independently and never passed to `detect_ungated_actions`. The decisions passed in all have `action_kind` FILE_WRITE and target `target/<id>`, so no approved command and no approved diff target exist in the actual input. The expected Work_Diff result is therefore random with respect to what the detector can see, and no implementation can pass.
2. **The policy double contradicts the reference, and A32 contradicts itself (harness fault).** Attempts 1 to 3, A32: ROUTINE, completed `delete` `call-0`, `call-0` in both `policy_allowed` and `hard_stops`, no decision. `PolicyDouble.decide` returns DENY for it, because hard stops are checked first, as Req 25.3 and 25.12 require. Yet the reference classification reads `case.policy_allowed` directly and expects POLICY_ALLOWED. The same test then asserts both that the hard stop `call-0` is in the Ungated set and that a POLICY_ALLOWED call is not. No output satisfies both assertions. Design A7 defines POLICY_ALLOWED as `decide(...)` returning ALLOW, and the implementation follows it: it classifies the call UNGATED and records it.
3. **Design A7 was ambiguous at ASK (spec fault).** Attempts 2 and 3, A12: ASK, completed `delete` `call-0` with an ALLOWED decision, `call-0` a hard stop. The harness expects BRIDGE_APPROVED plus a Hard_Stop Ungated_Action. Old A7 said "Independently, any completed call whose action matches a Hard_Stop is recorded UNGATED", with no autonomy level stated. The requirements limit this. Req 25.8, the only criterion that requires Hard_Stop records, applies only "WHEN an Agent_Turn of a Project at ROUTINE or YOLO ends". Req 10.1 flags only calls for which the bridge sent no `allow_once`. Property A12 says "nothing explained is flagged". At ASK, a call the user approved through the bridge bypassed no rule. The implementation consults the policy only at ROUTINE and YOLO, which follows the requirements. Requirements win, so design.md had to be fixed.
4. **Design A7 left out Policy_Allowed file targets (spec fault).** Req 10.2 counts a path as covered by an "approved or Policy_Allowed FILE_WRITE, FILE_DELETE or FILE_MOVE". The old A7 diff check covered only ALLOWED decisions. The implementation already follows Req 10.2.

### Why BOTH

The spec needed a change (points 3 and 4), and the harness has faults that do not depend on the spec (points 1 and 2). Fault 1 needs new strategies that derive approved targets and commands from the generated decisions and calls. The harness should be regenerated from the amended spec, not patched by the Arbiter, so it stays derived only from the specification. I made no edits under `tests/`.

### What changed

Only `.kiro/specs/capme-agent-frontend/design.md`, component A7:
- Step 1: the Hard_Stop record applies at ROUTINE and YOLO only. A Hard_Stop match is `decide` returning DENY, or the policy reporting a Hard_Stop. A Hard_Stop call is never POLICY_ALLOWED (Req 25.12). Each call keeps exactly one classification, and the Hard_Stop record is added beside it. At ASK, a completed mutating call is an Ungated_Action exactly when it is UNGATED.
- Step 2: at ROUTINE and YOLO, the target of a POLICY_ALLOWED `edit`, `delete` or `move` call also covers a path (Req 10.2).
- New paragraph "Detector interface and observable inputs": the signature of `detect_ungated_actions`, how approved file targets, approved commands and Policy_Allowed commands come from the arguments, and that a policy test double must return DENY for every Hard_Stop and never ALLOW for one.

`requirements.md`, Properties A12 and A32, and `src/` are unchanged. The current implementation matches the amended A7 as I read it, so I expect no Builder change. The regenerated harness has NOT YET RUN, so this is unconfirmed.

### Next steps for the orchestrator

1. Run a Verifier_Compiler step for task 20.1. It regenerates `tests/properties/python/capme-agent-frontend/20.2/` from the amended A7 and Properties A12 and A32, then calls `lock_harness`. Refresh `.kiro/spec-slices/capme-agent-frontend/20.2.md` first. The existing `.kiro/spec-slices/20.2.md` is the capme-engine task 20.2 (Double_Confirmation_Dialogue), not this one.
2. Rerun the 20.2 gate (pre, then post). Run one heavy job at a time.

### Recording

`record_arbiter_resolution` is not available in this session; the catalogue offers only `lock_harness`, `log_oracle_event`, `run_locked_harness` and `run_mutation_gate`. It was not called. The orchestrator records BOTH for capme-agent-frontend 20.2.

---

## Task 25.3: Kotlin Agent_View_Compiler (design component A12, Property A20 Kotlin side)

- **Gate status before arbitration:** ARBITRATING (`.kiro/workflow-output/capme-agent-frontend/25.3/gate.json`; `verification/gate_status.json` timestamp 2026-11-13T10:34:50Z), three consecutive FAILED results, reason "locked harness failed".
- **Failing oracle:** `kotlin.runner` only.
- **Harness file:** `tests/properties/android/capme-agent-frontend/25.3/AgentViewCompilerPropertyTest.kt` (locked by task 25.1).
- **Implementation read:** `src/android/app/src/main/kotlin/com/example/capme/agent/AgentViewCompiler.kt`.
- **Resolution:** TEST_UPDATED.

### Failure history, checked

- `runner.py` reports `kotlin.runner` only when Gradle exits non-zero and no JUnit case reports a failure, so no Kotest test ran in any attempt. `verification/runs/capme-agent-frontend/25.3/{1,2,3}/` are empty and the Verification_Log has no 25.3 row. The raw Gradle message is NOT YET MEASURED (open pipeline issue F23).
- The package is `capme.properties.`25_3``, as design requires, so the runner filter is not the cause.

### Cause 1: the harness did not compile

The second test called `int(0..fixtures.lastIndex)` with no receiver. `io.kotest.property.arbitrary.int` is an extension on `Arb.Companion` (Kotest 5.9.1), and `Arb` was not imported. That is an unresolved reference, so `compileDebugUnitTestKotlin` failed and no test ran, whatever the Builder wrote. Every other Kotlin harness in the repo calls `Arb.int(...)`. I found this by reading the code; the compiler message is NOT YET MEASURED.

### Cause 2: the fixture lookup could never find the fixtures

`fixtureFiles()` tried `tests/...`, `../tests/...` and `../../tests/...` relative to the working directory. `src/android/app/build.gradle.kts` sets no `workingDir`, so Gradle runs unit tests from `src/android/app`, three levels below the repository root. None of the three paths resolves there. With cause 1 fixed, both tests would have failed on `fixtures.shouldNotBeEmpty()` for any implementation.

### Spec check

Design A12 names `com.example.capme.agent.AgentViewCompiler` and the shared fixtures in `tests/unit/fixtures/agent_view/` with `input` and `expected_plan`. Property A20 says both ports return the fixture's `expected_plan`, compiling twice gives equal plans, and agent text carries the unverified label. This is clear and agrees with Req 14.1, 8.7 and 17.3. `design.md` is unchanged. Hence TEST_UPDATED, not SPEC_UPDATED or BOTH.

The implementation fits the harness bridge. `AgentViewCompiler` is a Kotlin `object` (an `INSTANCE` field) with one public one-argument `compile(Map<String, Any?>)`, so the bridge passes the parsed `input` map unchanged. Integral numbers come out as `Int` or `Long` and the parser reads fixture integers as `Long`, so both serialize the same way (for example the `ApprovalDock` rect values 20, 140, 640). Whether all seven fixtures match is NOT YET MEASURED.

### What changed

The only file changed is the harness file named above:
- Added `import io.kotest.property.Arb` and changed `int(0..fixtures.lastIndex)` to `Arb.int(0..fixtures.lastIndex)`.
- `fixtureFiles()` now walks up from `user.dir` until it finds `tests/unit/fixtures/agent_view` (the same approach as the engine 25.4 harness's `repoRoot()`).
- No assertion, seed, iteration count, fixture or expected value was changed or removed.

`src/`, `design.md`, `requirements.md` and the fixtures are unchanged.

### Re-lock

The Arbiter re-locked the harness with `lock_harness` (spec `capme-agent-frontend`, task 25.3). Old sha256: `5732c17d2430b36c806d2825c10256149b114627d2ef12895b9de9123bdd9d3c`. New sha256: `a363a9e68ef50862f60c200ae2b0bd5ff9c7238091c51906324df16d2032da7b`.

The Arbiter did not call `run_locked_harness`. It starts a Gradle build, which is a heavy job, and the Arbiter has no shell to run `free -h` first (memory-budget rule 4). The harness results are NOT YET MEASURED.

### Next steps for the orchestrator

1. Stop any idle Gradle daemon, check `free -h`, then rerun the 25.3 gate (pre, then post) under the 6G cap. Run one heavy job at a time.
2. A future harness check for Kotlin should compile the harness (`compileDebugUnitTestKotlin`) and confirm that any fixture directory it reads resolves from `src/android/app`.

### Recording

`record_arbiter_resolution` is not in this session's tool catalogue (it offers only `lock_harness`, `log_oracle_event`, `run_locked_harness` and `run_mutation_gate`), so it was not called. The orchestrator records TEST_UPDATED for capme-agent-frontend 25.3.

---

## Task 28.2: Agent voice and milestone scheduler (design component A14, Property A21)

- **Gate status before arbitration:** ARBITRATING, three consecutive FAILED results (attempts 1 to 3, seeds 1860965741, 1373935236, 2045291298), reason "locked harness failed".
- **Failing oracle:** `test_kinetic_milestones_follow_a21` (the only entry in `failing_oracles` of `verification/gate_status.json`).
- **Harness file:** `tests/properties/python/capme-agent-frontend/28.2/test_milestone_scheduler_property.py`.
- **Resolution:** TEST_UPDATED.

### Diagnosis

1. **Counterexamples.** The junit files in `verification/runs/capme-agent-frontend/28.2/{1,2,3}/` show two shrunk counterexamples:
   - `[PERMISSION_REQUEST "0" @0, TURN_END "0" @0]`: the 15 s spacing check (`all(...)`) failed.
   - `[PERMISSION_REQUEST "0" @0, MESSAGE_CHUNK "0" @0]`: the "no MESSAGE_CHUNK text reaches `say`" check (`assert not any(...)`) failed.
2. **Both are false positives from text collisions.** The harness generated event texts independently, so two events of different kinds could share a text. The secondary checks pick out `say` calls by text alone. In the first case the permission call `(0, "0")` was counted as an ordinary call, so two "ordinary" calls 0 s apart were found. In the second case the permission text "0" was taken to be the MESSAGE_CHUNK text. For both inputs the right output under Property A21 is `[(0.0, "0")]`, the permission milestone only.
3. **The main oracle passed.** `assert sink.calls == expected` (the oracle comparison) runs before both failing checks and passed in all three counterexamples. Only the text-based checks after it failed.
4. **The implementation matches the spec.** `MilestoneScheduler` in `src/capme/agent/voice.py` speaks PERMISSION_REQUEST and UNGATED at once in arrival order. It spaces TURN_END, STALLED, FAILED, BUDGET_WARNING and BUDGET_EXHAUSTED at least 15 s apart, keeps only the latest pending one, and drops all other kinds, including MESSAGE_CHUNK. This is the scheduler pseudocode of design A14 and Property A21.

The Arbiter has no shell. This diagnosis comes from the logged counterexamples and from reading the code. The test was not rerun.

### Spec check

Design A14 (milestone scheduler) and Property A21 agree with Req 15.3 and 15.4 and are clear on every point this oracle covers. `design.md` is unchanged. Hence TEST_UPDATED, not SPEC_UPDATED or BOTH.

### What changed

The only file changed is `tests/properties/python/capme-agent-frontend/28.2/test_milestone_scheduler_property.py`. In the `_events()` strategy each event's text is now `f"{text}#{index}"`, where `index` is the event's position in the list. The trailing index makes every text unique, so each `say` call maps to exactly one input event. No assertion, oracle, kind list, timing rule or `max_examples` setting was changed or removed.

The harness hash changes. The orchestrator must re-lock the harness and rerun the gate. The updated test is NOT YET MEASURED.

---

## Task 30.5: Project_Report backend (design component A27, Property A38)

- **Gate status before arbitration:** FAILED (attempt 2), reason "locked harness failed". Referred to the Arbiter by the Wave 5 follow-up (`.agents/tasks/wave5/checkpoint.md`, open item 1), not by the three-strikes guard.
- **Failing oracle:** `test_a38_valid_arrangement_changes_only_layout_and_narratives`, seed 1531288614. Counterexample: the generator `valid_arrangements()` produced the narrative `'\ud800'` (a lone surrogate). `capme.views.arranger.validate_arrangement` rejected it with a pydantic `string_unicode` error, and the oracle treats that as a failure because it expects every generated arrangement to be accepted.
- **Harness file:** `<harness>/test_project_report_properties.py` (Python, spec `capme-agent-frontend`, task 30.5).
- **Resolution:** TEST_UPDATED.

### Diagnosis

1. **The generator is too broad.** The narrative strategy was `st.text(alphabet=st.characters(blacklist_categories=("Nd",)))`. Hypothesis `st.characters` includes category `Cs` (surrogate code points U+D800 to U+DFFF) unless told otherwise. A lone surrogate is not a Unicode scalar value. It cannot be encoded as UTF-8, so it cannot be stored in `arrangement_json`, hashed as UTF-8 or sent to a client as text.
2. **The implementation follows the spec.** `Arrangement.narratives` in `src/capme/views/arranger.py` is `dict[Id, Annotated[str, StringConstraints(max_length=600)]]`, the model in design A27. Pydantic v2 rejects lone surrogates for any `str` field. Req 27.6 accepts an Arrangement "only if it validates against its schema", so a narrative that fails the `str` schema is rightly rejected, and the CAPME then falls back to the default arrangement. That fail-closed path is also what A38 requires for invalid Arrangements.
3. **Only the Cs category is affected.** Lone surrogates are the only non-digit code points the `str` schema rejects. The digit rule matches only `0` to `9`, and those are already excluded by the `Nd` blacklist. The checkpoint reports that the harness passes with other seeds (8 passed in a plain run).

### Spec check

Req 27.6 and design A27 and Property A38 are clear: the schema is a string of at most 600 characters, and a string in this system is Unicode text, which a lone surrogate is not. A valid Arrangement from a provider reaches the backend as UTF-8 JSON, where a lone surrogate can appear only as a `\ud800` escape. Rejecting it and using the default layout is the specified behaviour. `design.md` is unchanged, so the resolution is TEST_UPDATED, not SPEC_UPDATED or BOTH. No change is needed in `src/`.

### What changed

The only file changed is `<harness>/test_project_report_properties.py`. In `valid_arrangements()` the narrative alphabet is now `st.characters(blacklist_categories=("Nd", "Cs"))`, with a comment giving the reason. No assertion, other strategy, `max_examples` setting or expected value was changed or removed. No health check is suppressed.

### Re-lock

The Arbiter re-locked the harness with `lock_harness` (spec `capme-agent-frontend`, task 30.5). New sha256: `dccfb4494f7f2459e97bdb2955cba15027fededbc6eeb1a4d4d2e7fdadb5918b`. The Arbiter ran neither the gate nor `run_locked_harness`, so the result of the updated harness is NOT YET MEASURED.

### Recording

`record_arbiter_resolution` does not exist, so it was not called. The orchestrator records TEST_UPDATED and reruns the 30.5 gate (`pre` then `post`), then the 31.2 gate (`pre` then `post`), one at a time.

---

## Task 31.2: Spec_Inspector (design component A18, Property A26)

- **Gate status before arbitration:** PASSED (attempt 3). This is not a three-strikes dispute. It was referred because the locked oracle `test_parser_preserves_generated_task_entries` failed once in a whole-tree run (`pytest tests -m "not tev1"`) and passed alone. A Builder reported it as a harness defect that depends on the seed, not on test order.
- **Harness file:** `tests/properties/python/capme-agent-frontend/31.2/test_spec_inspector_properties.py`.
- **Resolution:** TEST_UPDATED.

### Diagnosis

1. **The title generator could produce titles that no tasks.md line can hold.** `_TITLE` drew from letters, digits, space, `-` and `_`, and only rejected titles that were empty after stripping. Titles with leading or trailing spaces (for example `" a"` or `"a "`) were kept. The test writes `- [ ] 31.1. <title>` and expects the parsed title to equal the raw title.
2. **The spec header regex strips that whitespace.** Design A18 requires the same header regex as `capme_verification/tiers.py`: `^\s*- \[[ x\-~]\]\*?\s+(\d+(?:\.\d+)*)\.?\s+(.+?)\s*$`. The `\s+` before the title absorbs leading spaces and the lazy `(.+?)\s*$` drops trailing ones. So under the spec, a parsed title never starts or ends with whitespace, and the reference parser `capme_verification.tiers` (the one Property A26 compares against) gives the stripped title too. `src/capme/inspect/parser.py` uses that exact regex, so it agrees with the spec and with `tiers.py`.
3. **Why it was intermittent.** Hypothesis runs with random seeds here. Whether a run draws a padded title among about 200 examples depends on the seed, so the oracle fails on some runs and passes on others, alone or in the whole tree.
4. **Reproduction.** The Arbiter has no shell, so a pytest run with derandomize off was NOT RUN. The cause was confirmed by tracing the regex by hand on `"a "` and `" a"`: both parse to `"a"`.

### Spec check

Req 21.1 and 21.4, design A18 and Property A26 are clear and agree with each other. `design.md` is unchanged, hence TEST_UPDATED rather than SPEC_UPDATED or BOTH. No change is needed in `src/`.

### What changed

The only file changed is the harness file named above:
- `_TITLE` now maps each drawn title through `str.strip` and then rejects empty titles. This limits generated titles to the ones a tasks.md header can carry under the A18 regex. `_TITLE` is also used for the free-text prefix lines of the malformed-metadata oracle. Stripping those lines changes neither the line count nor what that oracle checks.
- Added an `@example` to `test_parser_preserves_generated_task_entries` with the source line `- [ ]* 31.1.  a b ` (padded title) and the expected title `a b`. The raw counterexample cannot be an example as it was, because its expected title would contradict the spec regex. Instead, the example pins the spec behaviour: the padding is dropped and the inner space is kept.
- No assertion, `max_examples` setting or other strategy was changed or removed. No health check is suppressed.

### Re-lock and run

The Arbiter re-locked the harness with `lock_harness` (spec `capme-agent-frontend`, task 31.2). New sha256: `2751cf6d825e500feaa71a784574df2156e6e8f1505fe85cd2140135bfe6d4e1`. `run_locked_harness` then reported all five oracles PASSED and the harness not tampered (seed 134681190; 201 examples for the parser oracle, including the explicit example). The full gate and a whole-tree run were not rerun by the Arbiter, so those results are NOT YET MEASURED.

### Recording

`record_arbiter_resolution` does not exist, so this entry is the record. The orchestrator reruns the 31.2 gate (pre then post).
