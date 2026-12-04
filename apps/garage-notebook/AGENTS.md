# Garage Lab Notebook: guide for AI assistants working in this folder

Read this first, then `WORKING_HERE.md` (commands), `JUDGES.md` (what the demo shows) and `.kiro/specs/garage-notebook-agent/` (what is next).

## What this is
A voice-first lab notebook: Python FastAPI server (`notebook/`, `app.py`), an Android app (`android/`, version 0.4.0, no third-party libraries),
an audit dashboard (`/admin`) and a static replay site (`showcase/garage/` at the repository root). It is built on the CAPME engine, which is this repository's `src/capme`.
Domains are profiles (data, not code): electronics, woodworking, joinery, generic. A project has a profile; runs are numbered per project.

## Rules that must hold
1. **Never edit `src/`, `tests/properties/`, `verification/` or `.kiro/` of the CAPME repository.** Work only inside `apps/garage-notebook/`.
2. **The model proposes; deterministic code decides what is stored.** Every stored value cites the speaker's exact words. Model answers are
   labelled ("General advice, not from your notebook"), never stored as facts, and checked (cites exist, numbers appear in the cites).
3. **No new dependencies** on the server or in the Android app.
4. **No secrets** in files, logs, docs or caches. The admin token comes from `NOTEBOOK_ADMIN_TOKEN`. Never commit `data/`, `.android-home/`
   (the debug signing key) or `.gradle-home/`.
5. **Report anything unmeasured as NOT YET MEASURED.** Do not claim the phone behaves a way you have not seen on the phone.
6. **One heavy job at a time** (7 GiB RAM): Gradle, Chromium (Playwright) and model runs do not run together.
7. **Spoken text is a summary, never a cut.** At most 32 words, whole sentences, every number checked against the full text (`notebook/spoken.py`).
8. A repair of misheard words never changes a number, and the owner's original words are never overwritten (`notebook/repair.py`).

## Where things are
| Area | Files |
|---|---|
| What was said: rules, notes, questions | `notebook/parse.py`, `notes.py`, `intent.py` (questions, requests, critiques) |
| Model fallback and checks | `notebook/llm/` (`verify.py` is the gate), `answer.py` (answers), `repair.py`, `units.py`, `spoken.py` |
| Server and storage | `notebook/server.py`, `service.py`, `storage.py`, `eventlog.py` (hash chain), `migrations/` |
| Audit UI | `notebook/web/` |
| Recordings and replay | `notebook/record.py` (`record_session`), `export_site.py`, `export_stage.py`, `export_capme.py`, `showcase/garage/` (repository root) |
| Android | `android/app/src/main/java/com/garagelab/notebook/` (`Ui.kt` is the dark theme), `res/` |

## Commands
See `WORKING_HERE.md`. Short form, from this folder, with `PYTHONPATH=.` and `../../.venv/bin/python`:
`pytest -q tests --ignore=tests/test_site_playwright.py`, `mypy --strict notebook`, `scripts/build_android.sh install`, `scripts/serve_live.sh <host> <port>`.

## Gotchas learned the hard way
- The live server has no hot reload: restart it after code changes. Stop it with `pkill -f "[a]pp.py serve"` (the brackets stop the pattern matching your own command line).
- Back up the database with `sqlite3 data/notebook.sqlite3 ".backup <file>"`. A plain `cp` loses data in the write-ahead log. Rehearse a migration on a copy first.
- `adb` can install, launch and take screenshots, but cannot tap, type or grant permissions on this phone. Only the owner can operate the app.
- The phone's Tailscale sleeps. Wake it with `adb shell monkey -p com.tailscale.ipn -c android.intent.category.LAUNCHER 1`.
- Changing the model prompt text changes cache keys. `PROMPT_VERSION` ("v1") is tied to the recorded evaluation. The open-fields text has its own revision (`OPEN_FIELDS_REVISION`).
- The recordings in `notebook/demos/recorded/` are committed. Re-recording must give the same event-log head hash (tests check this).

## State of the work
Built: projects and sessions, questions, requests and critiques answered, units (metric shown beside what was said), speech repair (model-proposed and
owner-corrected), spoken summaries, the dark Android UI, the recorded hammer session, the phone-and-desktop stage, the tamper page, CAPME's audit page over the recordings.
Not built (see `.kiro/specs/garage-notebook-agent/tasks.md`): opinions as proposals (accept, skip, decline), autonomy setting, plausibility challenge on stated values,
single-call turn plan (latency is 20 to 30 s, target 10 s), blueprint and plan views, internet lookups (decided: yes, later, with sources shown).
Owner's decisions: metric by default; collaborative agent, at most two opinions per turn; phone shows about 6 plan steps, the desktop about 12; safety line on sharp or powered steps.
