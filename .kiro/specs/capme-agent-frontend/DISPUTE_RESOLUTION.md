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
