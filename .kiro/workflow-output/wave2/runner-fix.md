# Runner Kotlin filter fix (design V-6 exception, user-approved 2026-11-12)
```diff
diff --git a/src/capme_verification/harness/runner.py b/src/capme_verification/harness/runner.py
index 72be58d..f6b59ae 100644
--- a/src/capme_verification/harness/runner.py
+++ b/src/capme_verification/harness/runner.py
@@ -147,7 +147,7 @@ def command_for(
             "npx", "--no-install", "vitest", "run", flt,
             "--reporter=junit", f"--outputFile={junit}",
         ], wt / "src" / "desktop")
-    safe = task_id.replace(".", "_")
+    safe = task_id.rsplit("/", 1)[-1].replace(".", "_")
     return ([
         "./gradlew", ":app:testDebugUnitTest", "--tests", f"capme.properties.{safe}.*",
         f"-Pcapme.seed={seed}",
```

## Results
- New test tests/unit/python/test_runner_kotlin_filter_unit.py: 3 passed.
- test_multi_spec, test_multi_spec_replay, test_harness: 43 passed, 2 skipped. test_hook_post_worker, test_hook_server: 23 passed.
- mypy --strict src/capme src/capme_verification: clean (128 files).
- Engine Kotlin gate capme-engine/24.4 (adapter pre then post, 6G cap, gradle daemon stopped before and after): NEW attempt 6 PASSED. Log has 6 PASSED stage-3 entries for attempt 6, including the Kotlin "Property 33: mode.state never serializes phone telemetry" (so Kotlin tests resolved, not 'no tests').
