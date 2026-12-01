# Garage Lab Notebook

> In the CAPME repository this lives at `apps/garage-notebook/`. For a three-minute tour, read [JUDGES.md](JUDGES.md).

A voice-first lab notebook for experiments, built on the CAPME engine. You narrate a run ("Run 2: Swapped the 10k resistor for 4.7k, output voltage now reads 5.2."). The notebook records what changed and what was measured, flags contradictions, and answers "which change caused the improvement?" with run numbers and span ids.

It works for any kind of project, not only electronics. A **profile** holds the vocabulary and rules of one domain. Electronics, woodworking, joinery and a generic fallback ship with it, and you can define your own without writing code.

The point of the project is to show the engine working: spans carry exact evidence, the engine's Allen and Belnap logic finds contradictions, and its earcon rule picks the sound. See [docs/engine-usage.md](docs/engine-usage.md) for what is used and what is not.

## Parts

| Part | Where | What it does |
|---|---|---|
| Domain core | `notebook/` | parse, checkers, causal tracer, CSP builder, engine reasoning |
| Profiles | `notebook/profiles/` | the vocabulary and rules of each domain, as data |
| HTTP API | `notebook/server.py`, `service.py`, `storage.py` | stores runs in SQLite, serves the Android app |
| Audit web UI | `notebook/web/` | `/admin`: every run, span, engine verdict, refused narration and event |
| Event log | `notebook/eventlog.py` | tamper-evident hash chain of everything stored |
| Android app | `android/` | phone screen (voice in and out) and landscape timeline and diff |
| Command line | `app.py` | same service functions, plus profile and log tools |
| LLM fallback | `notebook/llm/` | an optional model proposes what the rules missed; deterministic code decides what is kept ([docs/llm.md](docs/llm.md)) |
| Evaluation | `notebook/eval/`, `app.py eval` | scores the parser against hand-written answer keys ([docs/llm-eval.md](docs/llm-eval.md)) |
| Recorded demos and site | `notebook/record.py`, `export_site.py`, `site/` | two recorded demos, a static replay site and a CAPME audit demo ([docs/demo-site.md](docs/demo-site.md)) |
| Docs | `docs/` | engine usage, adding a domain, the audit UI, the model fallback, the demo site, schema gaps |
| Specs | `.kiro/specs/garage-notebook*/` | requirements, design and task status |

## Run the server

```bash
NOTEBOOK_ADMIN_TOKEN=<at least 16 characters> PYTHONPATH=. .venv/bin/python app.py serve 127.0.0.1 8000
```

Runs go to `data/notebook.sqlite3`. Set `NOTEBOOK_DB_PATH` to use another file, and `NOTEBOOK_PROFILES_DIR` for your own profiles (default `data/profiles/`).

- The JSON API has **no login**. Keep it on a trusted network (a tailnet, a home LAN) and never on the public internet. For a phone, start it on your computer's LAN or Tailscale address.
- The audit pages and profile changes need the **admin token**, set with the environment variable `NOTEBOOK_ADMIN_TOKEN`. It is never written to a file. Without it those features are off and say so.

Load the demo runs: `curl -X POST "localhost:8000/demo/seed?profile=electronics"` (also `woodworking`, `generic`).

| Endpoint | Purpose |
|---|---|
| `POST /narrations` | add a run (`text`, `request_id`, `captured_at`, optional `profile`) |
| `POST /narrations/{run}/clarify` | answer "better than which run?" |
| `GET /runs`, `GET /runs/{run}` | timeline (with an engine view document) and one run |
| `GET /diff?a=2&b=3` | side-by-side values, a comparative matrix and a view document |
| `GET /causal` | which change caused the improvement |
| `GET /profiles`, `GET /profiles/{id}` | the domains the notebook understands |
| `PUT /profiles/{id}`, `POST /profiles/test` | save or try a domain (admin token) |
| `GET /ledger/verify` | check the event log |
| `POST /demo/seed` | load a profile's demo runs |
| `/admin/...` | the audit web UI (admin token) |

Every endpoint that reads or writes runs takes an optional `profile` (default `electronics`). Run numbers count separately for each profile. Interactive API docs are at `/docs`.

## Projects and questions

Each thing you build is a **project** with its own runs, numbered from 1 and checked only against themselves. Pick or start
one in the app. You can also ask questions ("which wood should I use", "what grit did I use last time"): notebook answers
cite your stored words, general advice is labelled as such. With `NOTEBOOK_LLM=on` the model also reads sentences the rules
miss. See [docs/projects.md](docs/projects.md) and [docs/llm.md](docs/llm.md).

## Domains

```bash
python app.py profile list
python app.py profile new baking
python app.py profile test baking "set the setting to 180, result is 5"
```

See [docs/profiles.md](docs/profiles.md) to define your own domain, with or without a browser.

Anything you say that is not a change or a measurement is kept as a note (goal, question, problem,
to do, idea, or plain note), so a project can start with "I want to make an Indian club". See
"Notes" in [docs/profiles.md](docs/profiles.md).

## The model fallback (optional, off by default)

With `NOTEBOOK_LLM=on` (or `--llm` on the command line) a model, Muse through the engine's provider, is asked about text the rules did not understand. It only proposes. An item is stored only if its quote is in your narration, its value is read again from the quote, and the profile allows it. With the model off, or unreachable, the notebook behaves exactly as before. See [docs/llm.md](docs/llm.md) and the measured results in [docs/llm-eval.md](docs/llm-eval.md).

```bash
python app.py eval                       # the rules alone, scored against the answer keys
python app.py eval --llm                 # adds the model and the gates (needs a Muse key, or NOTEBOOK_LLM_REPLAY=1)
python app.py profile draft joinery joinery_grain "I also want to record the grain of the wood" --llm
```

## Audit and investigate

Open `/admin` in a browser and log in with the admin token. See [docs/audit-ui.md](docs/audit-ui.md). From the command line:

```bash
python app.py ledger verify            # is the event log intact, does every run match it
```

## Build the Android app

Needs JDK 17, the Android SDK (platform 34) and Gradle 8.2:

```bash
cd android
JAVA_HOME=<jdk17> ANDROID_HOME=<sdk> gradle --offline :app:assembleDebug
```

The APK is `android/app/build/outputs/apk/debug/app-debug.apk`. In the app, set the server address (an emulator reaches your computer at `http://10.0.2.2:8000`) and choose the kind of project. The timeline screen has a Back button.

## Command line

```bash
python app.py demo [--profile woodworking]      # runs the demo and checks it against what it must produce
python app.py process "Run 10: Changed R1 to 3300 ohms, voltage reads 5.4V" [--profile generic]
python app.py batch notebook/demo_narrations.txt
python app.py causal notebook/demo_narrations.txt
python app.py demo joinery-mallet [--llm]       # the 24-run mallet demo, checked against its hand-written answer key
python app.py demo joinery-gada [--llm]         # the 20-run gada demo
python app.py demo joinery-mallet --record --llm  # record it into notebook/demos/recorded/
python app.py export-site [--build]             # the static replay site into site/dist (see docs/demo-site.md)
```

Run from the project folder. Nothing is stored except by `serve`.

## Checks

```bash
.venv/bin/pytest -q tests --ignore=tests/test_site_playwright.py
.venv/bin/pytest -q tests/test_site_playwright.py   # starts Chromium; run it on its own
.venv/bin/mypy notebook app.py            # strict, set in mypy.ini
node --test tests/js/*.test.mjs
python app.py demo --profile electronics   # and woodworking, generic
```

## What is checked on every run

1. **Two changes in one run**: the cause cannot be isolated.
2. **An ambiguous comparison** such as "it's better now": the app asks "better than which run?" and does not guess.
3. **A measurement that does not fit the change**, using the profile's fit rules against the previous run.
4. **A contradiction between runs**, found by the engine: a run says a part was at one value, but an earlier run left it at another.

Every CSP passes the engine's validator before it is stored, and each span carries the exact words it rests on.
