---
inclusion: always
---

# Memory budget: do not run this machine out of RAM

kiro-cli was killed twice on 2026-11-10 when system RAM ran out (CPU memory, not GPU memory). Which process tipped it over was not confirmed: the kernel log could not be read. The machine has 15 GiB RAM, 4 GiB swap and 8 cores.

## Measured peak memory (2026-11-10, cgroup `memory.peak`)

| Job | Peak |
|---|---|
| Ollama with `tev1` loaded (system service; stays loaded 30 min after the last call) | about 6.5 GiB |
| Python tests without `tev1` and Playwright (1361 tests) | about 370 MiB |
| Desktop `vitest` | about 410 MiB |
| Playwright desk test (pytest and vite build; Chromium is a snap and may not be counted) | about 310 MiB |
| `tsc` | about 300 MiB |
| `eslint` | about 200 MiB |
| `mypy --strict` (warm cache) | about 90 MiB |
| One Kiro agent session (node and bun processes, from `ps`) | about 0.4 to 0.6 GiB |

NOT YET MEASURED: mutation runs (mutmut, StrykerJS). StrykerJS defaults to one worker per core, which multiplies the vitest figure.

Kotlin PIT (`:app:pitestDebug`, 2026-11-10): with 2 PIT threads the Gradle daemon was killed under a 6 GiB cap. With 1 thread (the runner's setting) a run finished under the cap. Peak NOT YET MEASURED.

Each test job is small. The risk is stacking them: `tev1` resident, several agent sessions, parallel test runs and the desktop apps at the same time.

## Rules

1. Run one heavy job at a time. Heavy means: pytest over a whole directory, the `tev1` tests, the Playwright test, `vitest`, a vite build, mutation runs, and the gate (`capme_step.py post` or `hook post`). Do not start heavy jobs as parallel tool calls, in the background, or with `&`.
2. Add no parallelism unless the user asks: no `pytest -n`, no extra vitest workers, StrykerJS `concurrency` at most 2, mutmut shards one at a time.
3. While a workflow is running, its agents run tests. The orchestrator runs at most one targeted test file, or waits.
4. Before a heavy job, run `free -h`. If `available` is below 4 GiB, do not start: unload `tev1` (rule 5) or wait, and tell the user.
5. Load `tev1` only for classifier tests, and run the `-m tev1` tests on their own. Afterwards unload it with `curl -s localhost:11434/api/generate -d '{"model":"tev1","keep_alive":0}'` and confirm with `curl -s localhost:11434/api/ps` (expect `"models":[]`). Before the `tev1` tests, stop the Gradle daemon (`./gradlew --stop` in `src/android`). An idle daemon from earlier Android builds keeps a 2 GiB heap. kiro-cli died on 2026-11-11 while the `tev1` tests ran: available RAM was 3.1 GiB, with `tev1` and a daemon both resident.
6. For a broad check, run these as three separate commands, in this order:
   - `pytest tests -m "not tev1" --ignore=tests/unit/python/test_desk_approval_playwright.py`
   - `pytest tests -m tev1 --ignore=tests/unit/python/test_desk_approval_playwright.py`, then unload `tev1`
   - `pytest tests/unit/python/test_desk_approval_playwright.py`
7. Cap heavy commands so that a runaway kills only itself, not kiro-cli: `systemd-run --user --scope -q -p MemoryMax=4G -p MemorySwapMax=0 <command>`. Verified: a capped process over its limit is killed with exit code 137 and the shell survives. Use 4G for test runs and 6G for mutation runs. On exit code 137, report it; raise the cap once at most. The cap does not cover Ollama, which runs as a system service.
8. Repeat runs (flakiness checks) one after another in a loop, never in parallel.
9. After a timeout or a cancelled command, look for processes you started: `pgrep -af "pytest|mutmut|stryker|vitest|vite|chromium|uvicorn"`. Stop only those. Also check `git worktree list` for stray gate worktrees.
10. Workflow briefs for agents that run tests must say: "one heavy job at a time, no parallel test runs, unload tev1 after classifier tests".
