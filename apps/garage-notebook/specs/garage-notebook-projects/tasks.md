# Garage Lab Notebook: projects, questions and the model reader - Tasks

Status 2026-12-01: tasks 1 to 9 done except the phone walkthrough (the owner's).

- [x] 1 Migration `0004_projects.sql`, `RunStore` with `project_id`, project methods, events; `verify_connection` and backfill by subject. Tested on a copy of the live database, `ledger verify` clean, backup first (req 1, 2)
- [x] 2 Server: `project` on narration, clarify, runs, diff, causal, seed; `GET/POST/PATCH /projects`; sessions in the run summary (req 3, 5)
- [x] 3 Admin pages: project ids in links, compare, cause, dashboard; Projects page (req 10)
- [x] 4 `intent.py`: split questions, rules only (req 6)
- [x] 5 `answer.py`: facts, prompt, verifier, `question_answered` event; server and service wiring; Questions page (req 7, 10)
- [x] 6 Model reader on in the live server (`NOTEBOOK_LLM=on`, timeout 45 s, 8000 tokens, cache `data/llm-cache`). Measured 12 sentences live: values recorded 1 to 5 (the agent wrote the sentences); one notebook question answered with a citation; median call 5.1 s, longest 20 s. Findings: a call with open fields took about 19 s and 3,700 output tokens, and one hit the 4000 cap and was refused as cut off, so the live timeout and token cap were raised (req 8)
- [x] 7 Open fields (measurement only; descriptor words such as width and length may be in a name without being in the quote, which the live run showed was needed): profile flag, prompt, verifier, built-ins `woodworking` and `generic` (req 9)
- [x] 8 Android 0.3.0: project picker, New project dialog, answer display, a 120 s wait for the model (it was 15 s), null-safe reads (a JSON null had been read as the text "null"); built without warnings and installed. NOT YET MEASURED on the phone (req 4)
- [x] 9 Docs (`docs/projects.md`, profiles, llm, audit-ui, README); 779+ tests pass, `mypy --strict` clean, three demos pass; live server restarted on the migrated database (both existing runs intact, event chain verified); phone walkthrough is the owner's

## Review points for the owner

- The default project names ("Electronics notebook", "Woodworking notebook") for the existing runs.
- Whether the three-hour session gap suits how you work.
- The wording of the general-advice label.
