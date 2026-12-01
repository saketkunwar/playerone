# Garage Lab Notebook: projects, questions and the model reader - Design

## Why the project id replaces the profile id as the run scope

Runs, clarifications and event subjects are keyed by `(profile, run number)`. A project's default id equals its profile id, so every existing key, URL (`/admin/runs/<profile>/<n>`) and event subject (`<profile>:<n>`) is also a valid project key. New projects get a new id. This keeps old hashes valid and needs no rewrite of the log. The `profile_id` column stays and still names the real profile.

## Storage (migration `0004_projects.sql`)

- `projects (user_id, project_id, profile_id, name, created_at, archived, PRIMARY KEY (user_id, project_id))`.
- `runs` and `clarifications` are rebuilt (as migration 0002 did) with `project_id`, primary key `(user_id, project_id, run_number)`. Existing rows get `project_id = profile_id`. One project row per `(user, profile)` that has runs.
- `RunStore`: `project_id` is an optional argument everywhere; when absent it equals `profile_id`. `list_runs(profile_id=None)` still lists all. `get_run_event(scope, run)` reads subject `<scope>:<run>`. `_backfill_events` and `verify_connection` use the subject, not the profile, to pair a run with its event.
- Events added: `project_created`, `project_updated`, `question_answered`. A run event carries `project` only when it differs from the profile id.

## API (`server.py`)

- `ProjectId` pattern `^[a-z][a-z0-9_-]{0,59}$`. A project's id is a slug of its name, made unique with `-2`, `-3`.
- `resolve_project(request, project_id, profile_id)`: with a project, use it and its profile (404 if unknown or another user's); without, ensure and use the profile's default project.
- `POST /narrations` returns `project`, and for questions `answers`. A question-only narration returns 200 with `kind: "answer"` and no `run_number`.
- `GET /projects` lists projects with run count, conflict count, last activity and session count.

## Sessions

`sessions(runs)` in `service.py`: sort by `captured_at`, start a new session when the gap is over three hours. Returns a session number per run. Pure function, tested.

## Intent and answers

- `notebook/intent.py`: `split_questions(text, clauses)`. A clause is a question when it ends with `?` in the spoken words, or starts with a question opener ("why", "how do", "which", "should I", "what should", "remind me", "tell me", "can you"). Rules only. The model is not used to decide intent.
- `notebook/answer.py`: builds the facts (a numbered list of the project's own spans: the narration clause, variable, value, run) and asks the model for `{"kind": "notebook"|"advice", "answer": "...", "cites": ["run:3:meas:0", ...]}`.
  - Verifier (pure): `notebook` needs one or more cites that exist in this project; every number in the answer appears in the text or value of a cited span; the answer is at most 400 characters. A failure turns it into `unverified`, which is spoken with the advice label and is not counted as a notebook answer.
  - `advice` must cite nothing and is labelled. Neither kind writes a span.
  - Uses `Proposer.ask`, so it shares the cache, caps and timeout. A new prompt version string `answer-v1` keys its cache.
- Stored as a `question_answered` event: question text, kind, answer, cites, model, tokens, latency.

## Open fields

`Profile.open_fields: bool = False`. The prompt tells the model it may report a measured or described number that is not in the list, as kind `measurement`, naming it with lowercase words from the quote joined by underscores (`head_width`). `verify` accepts an undeclared variable only when `open_fields` is on, the kind is `measurement`, and: the quote is verbatim and an assertion, the number re-parses equal, no other number is in the quote, every word of the name appears in the quote (a word matches when the two share a stem of four letters, or are equal when shorter), the name is 2 to 40 characters of the id pattern and not only filler words ("value", "number", "thing"). The measurement uses the name as entity and predicate, as the generic profile already does for names built from the narration. `RunState` treats an undeclared measurement predicate as a measurement. At most 6 open fields are accepted per narration. Changes are never open: `check_multiple_changes` would flag a described dimension as a second change in the run.

## Android

`ApiClient`: `getProjects`, `createProject`, `project` on every call. `MainActivity`: a project spinner plus "New project" (dialog: name, kind). `Prefs`: `project_id`. A `kind: "answer"` response shows and speaks the answer with its label. Clarification state uses `isNull` (done). The kind-of-project spinner moves into the new-project dialog.

## Admin pages

Run links and compare/cause selectors use project ids. Dashboard counts by project. New pages `/admin/projects` and `/admin/questions`.

## Risks

- The table rebuild is the one irreversible step. Backup first, test the migration on a copy of the live database, then verify the chain.
- A project id that equals a profile id may confuse a user who names a project "woodworking". The slug function reserves profile ids: a name that slugs to a profile id gets `-2`.
- The model's answers cannot be checked beyond citations and numbers. Advice is labelled for that reason.
