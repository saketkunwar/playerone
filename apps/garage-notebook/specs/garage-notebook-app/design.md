# Garage Lab Notebook App - Design

## Overview

The Garage Lab Notebook App is an Android client plus a Python server that expose the existing `notebook` package and CAPME engine to a hobbyist by voice.

## Architecture

An Android client talks to a Python server over an HTTP API (OPEN-1a). All notebook logic runs on the server. The API is the only channel between the two.

```
Android client                      Python server                  Existing code
speech in / text in      -->  POST /narrations         -->  notebook.csp_builder
speech out + earcon      <--  JSON response            <--  notebook.checker / tracer
timeline + diff view     <--  GET /runs, /diff         <--  engine validator, SQLite
```

The client only captures input, calls the API, plays output and draws views. It contains no CSP-building, validation or checker logic.

## Components and Interfaces

### Service endpoints

| Method and path | Purpose | Backed by |
|---|---|---|
| `POST /narrations` | Add a run from text | `build_csp_from_narration`, then validator, then store |
| `POST /narrations/{run}/clarify` | Answer "better than which run?" | new narration for that run |
| `GET /runs` | List runs | SQLite |
| `GET /runs/{run}` | One run's CSP | SQLite |
| `GET /diff?a=N&b=M` | Side-by-side run diff | `comparative_matrix`, `STATE_DIFF` topology |
| `GET /causal?metric=voltage_v` | Causal answer | `tracer.find_cause_of_improvement` |
| `POST /demo/seed` | Load the nine seeded runs | `data/` seed file |

Response body for a narration reuses the shape of `app.py`'s `api_export`: message id, earcon name, conflict flag, headline, voice options, audit claims, spans. It also carries `user_id`.

Every request and response carries a `user_id` field. For now the server sets it to the fixed value `DEFAULT_USER_ID` and ignores any value the client sends.

### Client screens

- **Phone (MOBILE_PORTRAIT_TOUCH):** one big record button, last headline shown as text, earcon plays, follow-up buttons for the three grammar triggers.
- **Desktop (DESKTOP_LANDSCAPE):** timeline of runs with conflict runs marked, and a two-run diff table.

## Data Models

- SQLite file under `data/`, following the engine's `memory/sqlite.py` approach. One row per run holding `user_id`, the run number and the CSP JSON.
- Run numbers are unique per `user_id`. Every query filters on `user_id`, which is `DEFAULT_USER_ID` for now.
- No new schema in the engine sense: the CSP is stored as the engine serialises it. `user_id` is a storage and API column only and is not added to the CSP.
- `README.md` and `notebook/demo_narrations.txt` are kept (OPEN-4). The seed endpoint and the end-to-end test read the demo narrations.

## Extension seams

These seams make offline and multi-user support possible later without changing engine models or the CSP schema. Neither feature is built now.

- **Thin client.** Logic stays on the server, so a later offline client only needs to defer calls, not reimplement the notebook.
- **Self-contained narration requests.** Each `POST /narrations` body holds everything the server needs: narration text, a client-generated request id, the capture time and `user_id`. The server does not depend on a live connection at the moment of speaking, and a repeated request id returns the stored result instead of creating a second run. A later offline queue can send these requests unchanged.
- **Default user id.** `user_id` is a column in storage and a field in the API from the start. Adding users later means replacing the fixed default with an authenticated identity at the API edge.

## Error handling

- Parse finds no change and no measurement: respond with a short spoken "I did not catch a change or a measurement" and store nothing.
- Narration is empty or longer than 1000 characters: reject with a clear message and store nothing.
- Validator fails: return the validator message, store nothing.
- Server unreachable (client): offline support is not required now (OPEN-2). The client shows a spoken and visible "can't reach the notebook server, try again" message and does not store the narration. The request format already allows a later offline queue (see Extension seams).

## Security

- Narration text is untrusted data. It is length-limited and never used in shell commands or SQL string building (parameterised queries only).
- Single user, no login (OPEN-3). The server binds to localhost by default. Reaching it from a phone requires the owner to choose the network path, for example the same trusted LAN. Without authentication, the server must not be exposed to the public internet.
- `user_id` is not a security control. Any later authentication must derive the identity on the server and must not trust a client-supplied value.
- No secret values in files or logs. Configuration uses env var names only.

## Testing Strategy

Property-based testing is not used. The app is an HTTP layer and storage over existing deterministic logic, so example-based unit and integration tests fit better; the Correctness Properties section is omitted.

- Unit tests for each endpoint using a test client and a temporary SQLite file.
- Parser regression tests for the defects listed in requirements.
- A test that every stored run and every response carries `user_id` equal to `DEFAULT_USER_ID`, and that a repeated request id does not create a second run.
- A check that the Android client code contains no CSP-building, validation or checker logic.
- An end-to-end test that runs the nine seeded runs and checks earcon and headline for runs 1, 7 and 8.
