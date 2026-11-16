# Wave 5 follow-up (capme-agent-frontend)

Branch `main`, nothing committed. Every heavy job ran alone under `systemd-run --user --scope -p MemoryMax=4G -p MemorySwapMax=0`, with `free -h` first (available 9.4 to 9.9 GiB each time). No exit 137. No tev1 tests; tev1 was not touched.

## Gates (`capme_step.py pre` then `post`, 2026-11-15 14:01 to 14:03 UTC)
| Task | Attempt | Verdict |
|---|---|---|
| 30.2 | 3 | PASSED |
| 30.5 | 4 | PASSED |
| 31.2 | 4 | PASSED |
| 8.2 | 5 | PASSED |
| 13.2 | 8 | PASSED |
| 18.3 | 2 | PASSED |
| 18.6 | 5 | PASSED |
| 7.2 | 7 | PASSED (extra; imports `capme.sources.store`) |
| 11.2 | 9 | PASSED (extra; imports `capme.agent.projects`) |

The extra gates were found by searching harness imports. A transitive import could still reach a changed module: NOT YET MEASURED. 30.5 passing may reflect the Arbiter's harness fix or a different random draw; it is not known which.

## Vanilla suites (one at a time)
30.2: 33 passed. 30.5: 54 passed. 31.2: 44 passed. No failures, so no new scope.

## Arbiter decision (30.5)
TEST_UPDATED. The generator `valid_arrangements()` produced lone surrogates (`'\ud800'`). Design A27 types a narrative as `str` and pydantic rejects lone surrogates, so `validate_arrangement` was right. The harness narrative strategy now excludes category `Cs`. The harness was re-locked (sha256 `dccfb4494f7f2459e97bdb2955cba15027fededbc6eeb1a4d4d2e7fdadb5918b`). Recorded in `DISPUTE_RESOLUTION.md`. `record_arbiter_resolution` does not exist, so it was not called. SRC_FIX_NEEDED: none.

## Static checks and tests (this step)
| Check | Result |
|---|---|
| `mypy --strict src/capme src/capme_verification` | pass, 177 files |
| `tsc --noEmit -p src/desktop` (via `src/desktop/node_modules/.bin/tsc`; `tsc` is not on PATH) | pass |
| `eslint .` in `src/desktop` | pass |
| `vitest run` in `src/desktop` | pass, 35 files, 207 tests |
| Playwright, one file per command: mermaid_desk, wave4_wiring (2 tests), wave5_doctor_metrics, wave5_inspector, wave5_report | all pass |
| `test_desk_approval_playwright.py` (last, alone) | pass |
| `pytest tests -m "not tev1" --ignore=...test_desk_approval_playwright.py` | 1968 passed, 2 skipped, 32 deselected, 19 min 37 s |

The earlier 3 failures are gone: the stale migrations assertion was fixed, the kiro-cli `delete` test accepts both shapes, and the 31.2 flaky test did not fail. The full run printed an aiosqlite "Event loop is closed" thread warning (PytestUnhandledThreadExceptionWarning); it did not fail a test, and its source was not diagnosed.

## Task 33 functional checks
(a) Doctor CLI: 10 PASS, 1 FAIL. FAIL is "Bind address and token": `CAPME_BEARER_TOKEN` is unset because `config/secrets.env` does not exist here. Expected. kiro-cli 3.3.0, ACP protocol 1, Ollama lists `tev1`, 9.5 GiB available. The Doctor created `data/capme_l3.db` again; I removed `data/` (it did not exist before the run).

(b) Export and verify. A session was seeded in a temp data dir (`/tmp/t33w5/d`) with the test helper from `test_audit_session_unit.py` (turn record, Work_Diff, CSP, citation, ledger entry). It was not driven through the fake-agent gateway this time; the gateway path was covered in the earlier checkpoint run. `python -m capme.audit export <sid> --data-dir ...` exit 0, wrote a directory and a zip. `verify` on the directory: `OK`, exit 0. `verify` on the zip: `OK`, exit 0. After appending a byte to `records/1.jsonl` in a copy: exit 1, `FAIL records/1.jsonl: hash differs from the manifest` and `FAIL records: hash chain differs from the manifest`. The REST route `POST /api/agent/sessions/{sid}/export` is covered by the Playwright test `test_audit_navigation_export_verify_and_delete`, not exercised separately here.

(c) Spec_Inspector on this repo: verdict NOT READY with one reason, "Tier_Registry is stale relative to tasks.md". "Gate entry is missing" reasons: 0 (was 91). Gate entries: 45 PASSED, 3 WAIVED. capme-agent-frontend: 110 done, 16 open at the time of the run (before the ticks below). This count is before the ticks, so it will change on the next run.

(d) Catch-up report (same temp L3): 2 records (turn, work_diff). Generated layout DEFAULT (no Arranger provider), reopen returned an identical row, marker None before. Unseen counts before: turn 1, work_diff 1. After `mark_report_seen` the marker moved to `window_end` and counts were empty. Reopen after marking was identical. The ARRANGED path in a browser is covered by `test_wave5_report_playwright.py` (pass).

## Cleanup
`git status` shows no `data/`, no changed files under `.agents/tasks/wave4-wiring/screens/`. Temp files are in `/tmp/t33w5`. Untracked `node_modules/` at the repo root was not created by me. `.gitignore` was already modified before this step.

## Open points
1. kiro-cli delete capability: version-dependent. 3.3.0 reports `kind: execute`, `capability: shell` (shell `rm`); earlier versions `kind: delete`, `fs_write`. `acp-spike.md` line 56 now records this with the open points. NOT YET VERIFIED: whether the model always uses shell `rm` on 3.3.0; NOT YET VERIFIED: whether the generated Policy_Profile denies a shell `rm` in a Critical_Scope (the `fs_write` deny does not match it). The `followup-tests` review was CHANGES_REQUESTED on exactly this; the text is now in `acp-spike.md`, so a re-review is needed to clear it.
2. HARNESS DEFECT, 31.2 `test_parser_preserves_generated_task_entries`: the `_TITLE` strategy allows leading/trailing whitespace that the parser strips; it fails with some Hypothesis seeds (for example `--hypothesis-seed=1`). The harness is locked and was not edited. It passed in every run in this step, so it can fail again in a later gate. Needs an Arbiter decision.
3. HARNESS DEFECT, 30.5 lone surrogates: resolved by the Arbiter (above).
4. Tier_Registry is stale: `python -m capme_verification.tiers sync` was not run. The Inspector verdict stays NOT READY until then.
5. Doctor creates `data/capme_l3.db` when `data/` is absent, and `data/` is not git-ignored.
6. Action to decision link: `permission_requests` and `agent_actions` are never written in production, so the audit link is derived from Work_Diff decisions and Turn_Record lines (30.2 note).
7. `export_session` redacts snapshot bytes but not span `text`; `verify` would flag a secret inside a cited span (pre-existing).
8. pytest-asyncio warns that `asyncio_default_fixture_loop_scope` is unset.
9. Task 33 is NOT ticked. Wave 5 gates are green, but the Tier_Registry sync, the re-review of the `acp-spike.md` change, and the user's sign-off are outstanding.

## tasks.md ticks
Ticked: 30.2, 30.5, 30.7, 30.8, 31.2, 32, and parents 30 and 31. 30.4 is `[x]`. No `[-]` remains. 33 is not ticked.
