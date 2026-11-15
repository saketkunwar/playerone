# Wave 4 final done-checks

Each heavy job ran alone, after `free -h` (available 9.7-10 GiB), under `systemd-run --user --scope` (4G; 6G for Gradle). No source files edited.

| # | Check | Result |
|---|---|---|
| 1 | `mypy --strict src/capme src/capme_verification` | PASS: no issues in 160 files |
| 2a | `tsc --noEmit -p src/desktop` | PASS |
| 2b | `eslint .` (src/desktop) | PASS, no output |
| 2c | `vitest run` | PASS: 30 files, 186 tests |
| 3 | `pytest tests/unit/python/test_wave4_wiring_playwright.py` | PASS: 1 passed |
| 4 | `pytest tests -m "not tev1" --ignore=...desk_approval_playwright.py` | PASS: 1917 passed, 2 skipped, 32 deselected, 19m22s |
| 5a | `df -h` | / 8.1G free (93%); manta 5.2G free (98%) |
| 5b | `./gradlew :app:compileDebugKotlin` | PASS (tasks up to date) |
| 5c | `./gradlew :app:testDebugUnitTest` | PASS. First run was UP-TO-DATE, so reran after `cleanTestDebugUnitTest`: 203 tests, 0 failures, 0 errors, 0 skipped |
| 5d | `./gradlew --stop` | daemon stopped |

Leftover processes (`pgrep` for pytest/mutmut/stryker/vitest/vite/chromium/uvicorn): none.
Not run: tev1 tests, test_desk_approval_playwright.py (excluded by instruction).
Notes: the pytest run printed an aiosqlite "Event loop is closed" thread warning (PytestUnhandledThreadExceptionWarning); it did not fail any test.
