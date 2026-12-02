# Using CAPME

This guide assumes [INSTALL.md](INSTALL.md) is done. Run commands from the repository root unless a step says otherwise.

## Start the backend

```bash
.venv/bin/python -m capme.main
```

The backend reads its settings from the environment and `config/secrets.env`. It listens with HTTPS on port
`CAPME_PORT` (default 8443). The address is `CAPME_BIND_ADDRESS`, or else the machine's Tailscale address, or else
`127.0.0.1`.

If something is missing, the backend prints `startup refused: <condition>` and exits 1 before it listens. The
message names the condition, never a secret value. Examples are a short token, a missing certificate, a secrets file
tracked by git, or a missing Muse key while the Muse provider is selected.

Setting `CAPME_BIND_ADDRESS=0.0.0.0` exposes the backend on every network the machine is on. Prefer the default
(Tailscale or loopback).

Check the setup at any time:

```bash
.venv/bin/python -m capme.doctor        # PASS or FAIL per check, with a fix
```

The same report is at `GET /api/doctor`.

## The desk (Desktop_Client)

1. Build it once: `cd src/desktop && npm run build`.
2. Open `https://<bind address>:8443/` in a browser.
3. Enter the bearer token.

The page itself loads without the token. Every `/api` call and the `/ws` connection need it.

On the desk you can:

- **Create a Project.** A Project is a local folder of sources and code. You can edit, archive and unarchive it.
  Create and edit need a connected desk, so they are done from the page, not with a bare HTTP call.
- **Start an agent session** on a Project. Kiro (`kiro-cli acp`) does the work. You see each turn as it happens, as a
  CSP compiled for `DESKTOP_LANDSCAPE`.
- **Approve or refuse** a step that needs your permission. The autonomy policy, the daily budgets and the check runs
  (the Work_Verifier) decide what needs you.
- **Read reports and catch-ups.** Sessions produce reports. Unseen reports are listed per Project.
- **Audit.** Open any turn, check run, CSP or source. Export a session, or delete it.
- **Inspect a spec.** The Spec_Inspector reads a Project's `.kiro/specs/`.

A session suspends after `CAPME_SESSION_IDLE_S` of idle time (default 30 minutes) and resumes when you return.
At most `[limits].max_agent_processes` agents (default 2) run at once. A further session is refused, not queued. Up to
5 prompts can wait in a session's queue.

## The phone (Android_App)

1. Start the backend on its Tailscale address with a Tailscale certificate (see [INSTALL.md](INSTALL.md), section 3).
2. Install the app and open it.
3. Enter the backend address, `https://<machine>.<tailnet>.ts.net:8443`, and the bearer token.

The phone shows the same Projects (archived ones are hidden) and sessions as the desk. Turns are compiled for
`MOBILE_PORTRAIT_TOUCH`:

- In `MODE_2_GLANCEABLE` you get a headline and a few facts.
- In `MODE_1_KINETIC`, while you move, you get voice and earcons. Activity recognition can switch the mode.
- A manual mode override always wins.

With voice enabled (`CAPME_VOICE_ENABLED`, on by default), released turns are spoken on the newest phone connection,
and you can stop, pause and resume them. The voice runtime (Whisper, Kokoro, Pipecat) comes from the vendored
`transport/` stack. Its Python packages are not in `src/pyproject.toml`, so see `transport/README.md`.

## The HTTP and WebSocket API

Every call sends `Authorization: Bearer <token>`. A WebSocket client may send the token as the subprotocol
`capme.bearer.<token>` instead.

| Route | Purpose |
|---|---|
| `WS /ws?client_id=<uuid>&client_type=android\|desktop` | the Wire_Protocol: CSPs, turns, approvals, mode changes |
| `GET /api/status` | backend status |
| `GET /api/doctor` | the doctor's checks |
| `POST /api/projects`, `PATCH /api/projects/{id}` | create or edit a Project (needs the `X-Capme-Client-Id` of a connected desk) |
| `POST /api/projects/{id}/archive`, `/unarchive` | hide or restore a Project |
| `GET /api/projects/{id}/inspect` | the Spec_Inspector |
| `GET /api/projects/{id}/sources`, `/budgets`, `/metrics` | a Project's sources, budget use and metrics |
| `GET /api/projects/{id}/unseen`, `GET` and `POST /api/projects/{id}/reports` | reports |
| `GET /api/reports/{rid}`, `POST /api/reports/{rid}/seen` | read a report, mark it seen |
| `GET /api/agent/capabilities`, `GET /api/agent/models` | what the agent can do, and the Kiro models |
| `GET /api/agent/sessions/{sid}/views/{template_id}` | a view of a session |
| `GET /api/agent/sessions/{sid}/turns/{turn}`, `.../checks/{check_run_id}`, `.../audit` | the audit of a session |
| `POST /api/agent/sessions/{sid}/export`, `GET /api/agent/exports/{name}` | export a session |
| `DELETE /api/agent/sessions/{sid}` | delete a session |
| `GET /api/csp/{message_id}` | one CSP |
| `GET /api/sources/{source_id}/bytes` | the bytes of one source |

## Where your data lives

| What | Where |
|---|---|
| Sessions, Projects, turns (L3) | `data/capme_l3.db` |
| Searchable memory (L4, FTS5) | `data/capme_l4.db` |
| Project sources | `data/sources/<project>/` |
| Phone memory (L2) | `capme_l2.db` on the phone |

`data/` is git-ignored. Both databases use SQLite's write-ahead log, so back them up with
`sqlite3 data/capme_l3.db ".backup <file>"`, not `cp`.

## Run the tests

Run these one at a time. Each is a heavy job.

```bash
free -h        # need 4 GiB available

# Python, without the classifier and the browser test
systemd-run --user --scope -q -p MemoryMax=4G -p MemorySwapMax=0 \
  .venv/bin/pytest tests -m "not tev1" --ignore=tests/unit/python/test_desk_approval_playwright.py

# Python, the classifier tests (needs an Ollama server with tev1 at OLLAMA_HOST); stop any Gradle daemon first
.venv/bin/pytest tests -m tev1 --ignore=tests/unit/python/test_desk_approval_playwright.py
curl -s localhost:11434/api/generate -d '{"model":"tev1","keep_alive":0}'      # then unload tev1

# Python, the desk approval test in Chromium
.venv/bin/pytest tests/unit/python/test_desk_approval_playwright.py

# Types
.venv/bin/mypy --strict src/capme src/capme_verification

# Desktop
(cd src/desktop && npm run typecheck && npm run lint && npm test)

# Android (from src/android)
./gradlew :app:compileDebugKotlin
./gradlew :app:testDebugUnitTest
./gradlew --stop
```

The first command includes tests that start a real `kiro-cli`. On the development machine it took about 20 minutes.

## Verification tools

These are for working on CAPME itself with Kiro. They make no LLM calls.

| Command | What it does |
|---|---|
| `python3 scripts/spec_slice.py <task id>` | prints the parts of the spec a task cites (about 5 to 25 KB), instead of the whole 415 KB |
| `.venv/bin/python -m capme_verification` | the `capme-verification` MCP server over stdio (needs `VERIFICATION_PROJECT_ID` and the `VERIFICATION_*_MODEL` variables) |
| `.venv/bin/python -m capme_verification.hook pre\|post\|backfill` | the task hooks; `post` runs the gate and is a heavy job |
| `.venv/bin/python -m capme_verification.tiers sync` | regenerates `verification/tier_registry.json` from `tasks.md` |
| `.venv/bin/python -m capme_verification.report` | writes `verification/log/summary_report.md` from the verification log |

Mutation runs are heavy. Cap them at 6G, keep StrykerJS at a concurrency of 2 or less, and run mutmut shards one at a
time. The desktop has `npm run mutate` (StrykerJS). Android has `./gradlew :app:pitestDebug` (PIT).

## Troubleshooting

| Symptom | Fix |
|---|---|
| `startup refused: CAPME_BEARER_TOKEN is shorter than 32 characters` | make a longer token (INSTALL.md, section 2) |
| `startup refused: CAPME_TLS_CERT is not configured` | set `CAPME_TLS_CERT` and `CAPME_TLS_KEY`; there is no HTTP mode |
| `startup refused: secrets file is tracked by git` | `git rm --cached` the file, then make a new token |
| The phone cannot connect | the certificate must match the address; use the Tailscale name and wake Tailscale on the phone |
| The doctor fails `kiro-cli login` | run `kiro-cli login` |
| The doctor fails Ollama `tev1` | start Ollama (`ollama serve`) and run `ollama pull tev1`, or point `OLLAMA_HOST` at a server that has it (INSTALL.md, section 7) |
| A command dies with exit code 137 | its memory cap was hit; run it alone, raise the cap once at most |
| The machine is short of RAM | unload `tev1`, stop the Gradle daemon, and look for stray `pytest`, `vitest` or `chromium` processes |
