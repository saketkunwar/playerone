# Garage Lab Notebook: projects, questions and the model reader - Requirements

## Purpose

The notebook treated every sentence as a run in one list per kind of project. Two unrelated builds shared run numbers and conflict checks (120 grit on a mallet was compared with 220 grit on a bookshelf). Questions ("which wood should I use") were stored as runs and never answered. The rule parser recorded about one value in twelve realistic sentences. The owner wants to build different things, ask questions, and talk freely.

## Requirements

1. **Projects.** A project has an id, a name and one profile. Runs belong to a project. Run numbers count per project. The state a run is checked against (earlier values, fit rules, engine conflicts), the timeline, compare and cause all use one project's runs only.
2. **Nothing existing breaks.** Stored runs migrate without loss: each profile that has runs gets a default project whose id equals the profile id and whose name is "<Profile> notebook". Existing event subjects (`<profile>:<run>`) and hashes stay valid, so `ledger verify` passes after the migration. The database is backed up before the migration. A request with no project uses the profile's default project, so older clients and tests work.
3. **Project API.** `GET /projects`, `POST /projects` (name, profile), `PATCH /projects/{id}` (rename, archive). Narrations, clarifications, runs, diff and causal accept a project. Creating and changing a project are events in the hash chain.
4. **Android 0.3.0.** A project picker and a "New project" button (name, and kind of project). The selected project is remembered and its name is shown. The app stays a thin client: no parsing, no checks.
5. **Sessions.** A session is a run of entries with no gap longer than three hours. It is computed when needed, never stored. The run summary and the audit pages show it.
6. **Intent.** Each narration is split into clauses. A clause that asks something is a question, found by rules. A narration with only questions stores no run. A narration with both stores the run and answers the questions.
7. **Answers.** An answer is one of two kinds, and says which.
   - From the notebook: it cites stored spans of the same project. Every number in the answer appears in a cited span. An answer that fails this is not given as a notebook answer.
   - General advice: from the model alone, spoken with a label ("General advice, not from your notebook"), never stored as a value, and it cannot change a run.
   Each answer, its citations, model, tokens and latency are an event in the log. With the model off or unreachable, the app says so and keeps the question as a note.
8. **Model reader on.** The server uses the existing fallback (`NOTEBOOK_LLM=on`) and waits for the model before replying. Caps, timeout and cache stay as documented in `docs/llm.md`. If the model fails, the rules-only result stands.
9. **Open fields.** When a profile sets `open_fields`, the model may propose a **measurement** the profile does not declare (for example "head width", "handle length"). It is accepted only if the quote is verbatim, the number is re-read from the quote and equal, every word of the name appears in the quote, the clause is an assertion, and the quote states no other number. It becomes an ordinary measurement span. Changes stay with declared variables, because the notebook flags two different components changed in one run, and a described dimension is not a change. At most 6 open fields per narration. Default off. On in `woodworking` and `generic`.
10. **Audit pages.** The run list, run page, compare and cause pages use projects. A Projects page lists projects with run counts, conflicts and sessions. A Questions page lists answers with their kind and citations.
11. **Docs.** README, `docs/profiles.md` (open fields), `docs/llm.md`, a new `docs/projects.md`, `docs/audit-ui.md`.

## Non-functional

- `engine_ref/` is not edited. No new dependency. No secret in any file, log, page, cache or doc. The key is read by the engine's loader only.
- `mypy --strict` clean on `notebook`. Existing tests stay green. Tests use no network.
- Live model use is limited by the existing per-run and per-session caps. One heavy job at a time.
- Anything not measured is written as NOT YET MEASURED.

## Out of scope

Voice commands to switch projects (the owner chose the button). Multiple users. Answers built as full CSPs (the engine's 12 to 32 word headline limit cannot hold an answer). Store release, HTTPS, login.
