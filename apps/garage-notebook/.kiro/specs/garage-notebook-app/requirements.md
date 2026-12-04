# Garage Lab Notebook App - Requirements

## Purpose

The user-facing portal for the Garage Lab Notebook. It lets a person narrate experiments by voice and hear or see the result, using the existing `notebook` package and CAPME engine as the only source of logic.

## Status of this spec

The owner has made the open decisions (see "Decisions"). No OPEN items remain, except the narration length limit, which keeps its proposed value of 1000 characters unless the owner changes it.

## Users and context

- A hobbyist working in a garage, hands busy, usually on a phone (MOBILE_PORTRAIT_TOUCH).
- The same person later reviews runs on a desktop (DESKTOP_LANDSCAPE).

## Functional requirements

1. **Narrate a run.** The user speaks or types a narration. The app turns it into a CSP through `notebook.csp_builder.build_csp_from_narration`.
2. **Spoken confirmation.** After each run the app reads `spoken_projection.bluf_headline` aloud and plays the earcon from `epistemic_summary.earcon_cue`.
3. **Conflict handling.** For a conflicted run the app shows the audit claims. For an ambiguous comparison ("it's better now") it asks "better than which run?" and does not guess. The answer is recorded as a new narration for that run.
4. **Follow-up commands.** The app supports the grammar triggers already in the CSP: "compare to run N", "which change caused it", "rerun one variable".
5. **Causal answer.** "Which change caused it" calls `notebook.tracer.find_cause_of_improvement` and shows run numbers and span IDs.
6. **Run history.** Runs persist between sessions in SQLite under `data/`, following the engine's `memory/sqlite.py` approach.
7. **Timeline and diff (desktop).** A run timeline built from `visual_topology` and a side-by-side diff of two runs from `comparative_matrix`.
8. **Validation.** Every CSP passes the engine validator before it is shown or stored. A failure is shown to the user and the run is not stored.
9. **Offline demo.** The nine seeded runs load without a live LLM or network.

## Non-functional requirements

- No new data types or second schema. Use engine models only.
- No LLM decides what is true. Checkers stay deterministic.
- No secret values in files or logs. Configuration through env var names only.
- Input is untrusted text. Reject empty or oversized narrations (limit: OPEN, proposed 1000 characters).

## Prerequisites (known defects to fix first)

- "Replaced R1 with 1000 ohm resistor" and "Swapped R1 back to 4700 ohms" parse as no change.
- The tracer reports Run 4 as an improvement and can list runs with no recorded change.
- `app.py` skips the validator step and has a bare `except:`.
- The new "Changed R1 to VALUE" parser pattern has no unit test.
- `mypy --strict` on `notebook/` has not been run.

## Decisions

- OPEN-1 DECIDED: (a) Android client plus a Python server.
- OPEN-2 DECIDED: Offline support is not required now. The design must be ready to extend to offline later (for example, narrations queued locally on the client and a clean client/server boundary).
- OPEN-3 DECIDED: Single user, no login now. The design must be ready to add multiple users and authentication later (for example, a user identifier seam in storage and API, even if unused).
- OPEN-4 DECIDED: Keep `README.md` and `notebook/demo_narrations.txt`.

## Extension-readiness constraints

These constrain the design. They are not to be implemented now.

- **Client/server boundary.** All logic stays on the Python server. The Android client only captures input, calls the server API, and plays or shows results. The API is the only channel between them.
- **Offline later.** The client submits each narration as a self-contained request that the server can accept later than it was spoken. The design must not assume a live connection at the moment of speaking. No offline queue, local storage of runs, or sync is built now.
- **Multi-user later.** The storage schema and the API carry a user identifier on every run and request. The server fills it with a single fixed default value now. No login, token, or permission check is built now.
- **No rework.** Adding offline or multi-user later must not change the engine models or the CSP schema.

## Additional acceptance criteria

8. The Android client contains no CSP-building, validation, or checker logic.
9. Every stored run and every API request carries a user identifier set to the fixed default value.
10. Each narration request is self-contained, so the server can process it without the client being connected at the time of speaking.

## Acceptance criteria

1. A normal narration returns a spoken headline and a verified chime.
2. A two-change narration returns the conflict alert and a spoken flag naming both components.
3. "It's better now" returns the clarifying question and stores no improvement claim.
4. "Which change caused it" returns an answer citing run numbers and span IDs.
5. Closing and reopening the app keeps previous runs.
6. Every shown CSP passed the validator.
7. `pytest tests` passes and `mypy --strict notebook/` reports clean or lists remaining errors.
