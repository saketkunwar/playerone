# Projects, sessions and questions

## Projects

A **project** is one thing you are building: an Indian club, a bookshelf, a lathe stand. It has a name and one
kind of project (a profile such as woodworking). Everything is counted and checked inside one project:

- Run numbers start at 1 in each project.
- A run is checked only against earlier runs of the same project. 120 grit on the club is never compared with 220 grit
  on the shelf.
- The timeline, compare and "which change caused it?" use one project.

On the phone, pick a project in the **Project** list, or tap **New project** and give it a name and a kind. Nothing is
sent until a project is chosen.

API: `GET /projects`, `POST /projects {name, profile}`, `PATCH /projects/{id} {name, archived}`. Narrations,
clarifications, `/runs`, `/diff`, `/causal` and `/demo/seed` accept `project`. A request with no project uses the
profile's default project, so older clients keep working.

A project's id is a slug of its name (`Indian club` is `indian-club`), made unique with `-2`, `-3`, and never equal to
a profile id. Archiving hides a project from the list; its runs stay.

### What the migration did

Version 4 of the database added a `projects` table and a `project_id` column on runs and clarifications. Each profile
that already had runs got a **default project** whose id equals the profile id and whose name is "<Profile> notebook"
(for example `woodworking`, "Woodworking notebook"). Existing run numbers, admin addresses
(`/admin/runs/woodworking/1`) and event subjects (`woodworking:1`) are unchanged, so the event log verifies as before.
The database was backed up first (`data/backups/notebook-before-projects.sqlite3`).

## Sessions

A **session** is a stretch of entries with no gap longer than three hours between one and the next. It is worked out
from the capture times when needed and never stored. Each run in `/runs` has a `session` number, and the Projects page
shows how many sessions each project has.

## Questions

A clause is a question when you end it with a question mark or start it like one ("why", "which wood", "how much",
"should I", "remind me"). This is decided by rules, not by the model.

- A narration that is only questions stores **no run**. The answer is logged as an event.
- A narration with statements and questions is recorded as a run, and the questions are answered too.
- With the model off or unreachable, the app says so and keeps your words as a note.

Each answer says what it is:

| Kind | Spoken as | What stands behind it |
|---|---|---|
| notebook | "From your notebook: ..." | Cites stored spans of this project. Every number in the answer appears in a cited span, in your question, or is the run number of a cited span. |
| advice | "General advice, not from your notebook: ..." | The model's general knowledge. It cites nothing, is never stored as a value and cannot change a run. |
| unverified | "I could not check this against your notebook: ..." | The model claimed the notebook but a citation was missing or a number was not in it. |

The Questions page in the audit UI lists every answer with its kind, citations, model and latency. The checks cannot
tell whether the model's advice is good. They only make sure it is labelled and cannot pose as a recorded fact.

## Open fields

A profile with `open_fields: true` (woodworking and generic) lets the model report a measured or described number
the profile does not list, such as "head width 3 inches". See [profiles.md](profiles.md).

## What was measured, and what was not

Measured on 2026-12-01 with the live model (`muse-spark-1.3-contributor`), 12 realistic woodworking sentences:
values recorded rose from 1 (rules only) to 5, and the one notebook question was answered with a citation.
That is 12 sentences written by the agent, not a result you should rely on. Call times in that run: median 5.1 s,
longest 20.1 s. A call with open fields on took about 19 s and used about 3,700 output tokens (hidden reasoning).
Cost in dollars: NOT YET MEASURED (no price is set). Run-to-run variation of the model: NOT YET MEASURED.
Behaviour on the phone: NOT YET MEASURED until you have tried it.
