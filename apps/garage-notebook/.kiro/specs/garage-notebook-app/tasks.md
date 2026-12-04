# Garage Lab Notebook App - Tasks

Status is from the last check run (2026-11-27). Items marked NOT YET MEASURED were not run.

## Phase 0: Owner decisions
- [x] OPEN-1 (Android client plus Python server), OPEN-2 (no offline now), OPEN-3 (single user now), OPEN-4 (keep `README.md` and `notebook/demo_narrations.txt`)
- [x] Dependencies: none added. FastAPI, uvicorn, httpx and aiosqlite come with the engine. The audit UI uses only the standard library.

## Phase 1: Fix the core first
- [x] All items done. See the core spec.

## Phase 2: Service
- [x] SQLite storage on the engine's `SqliteStore`, `user_id` on every row, parameterised queries
- [x] `POST /narrations`, idempotent by request id, input limits, self-contained body
- [x] `GET /runs`, `/runs/{run}`, `/diff`, `/causal`, `POST /narrations/{run}/clarify`, `POST /demo/seed`
- [x] Profile per request, run numbers per profile, migration of the existing database (backup taken first)
- [x] Refused narrations are stored and shown in the audit UI
- [x] Hash-chained event log with `ledger verify`
- [x] Endpoint tests (`tests/test_server.py`, `test_profiles_api.py`, `test_eventlog.py`)

## Phase 3: Client
- [x] Phone screen, landscape timeline and diff, speech in and out, earcons
- [x] Back button on the timeline screen, plus the system back gesture
- [x] Project-type picker, loaded from `GET /profiles`
- [x] Timeline and diff drawn from the server's view documents, with a text fallback
- [x] Debug APK 0.2.0 builds with no warnings
- [x] The client contains no CSP-building, validation or checker logic (`tests/test_android_client.py`), and the renderer and the server's templates are checked against each other
- [x] Build 0.1.0 on the phone: voice narration reached the server over Tailscale (reported by the user)
- [ ] Build 0.2.0 installed on the phone: NOT YET MEASURED (the phone was not connected to adb)
- [ ] Back button, project-type picker and view rendering on the phone: NOT YET MEASURED
- [ ] Voice input, spoken output and earcons with build 0.2.0: NOT YET MEASURED
- [ ] Landscape layout on the phone: NOT YET MEASURED

## Phase 4: Command line
- [x] `app.py` uses the service functions, `--profile`, `profile ...`, `ledger verify`, `demo`

## Phase 5: Audit web UI
- [x] `/admin` with token login, signed session, CSRF, strict headers, lockout
- [x] Dashboard, runs, run detail (spans, Allen, Belnap, claims, matrix, raw CSP, revalidate), compare, cause, refused, event log, profiles with editor and test panel
- [x] 43 tests for access, CSRF, untrusted text and the pages
- [ ] Viewed in a browser by a person: NOT YET MEASURED (checked by HTTP requests and tests)

## Phase 6: Acceptance
- [x] 1 to 6: covered by `tests/test_server.py` and `tests/test_service.py`
- [x] 7: `pytest` and `mypy --strict` pass
- [x] 8 and 9: `tests/test_android_client.py` and the `user_id` tests
- [x] 10: the request carries text, request id and capture time
