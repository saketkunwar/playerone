# Using the Garage Lab Notebook

This guide assumes the install in [INSTALL.md](INSTALL.md) is done. Run every command from `apps/garage-notebook/`
with `PYTHONPATH=.` set. Below, `py` stands for `../../.venv/bin/python`.

## How to talk to it

Say what you did and what you measured, one run at a time. The run number is optional.

```
Run 1: Sanded with 120 grit, smoothness is 4, took 25 minutes.
Run 2: Switched to 220 grit, smoothness now 7.
```

From those words the notebook records:

- **changes**: what you set (`grit = 220`);
- **measurements**: what you read (`smoothness = 7`);
- **notes**: anything else, kept word for word as a goal, question, problem, to do, idea or plain note
  ("I want to make a hammer for my garden");
- **questions**: answered, not stored as a run ("what grit did I use last time?").

Every stored value has a span id such as `run:2:meas:0` and cites the exact words it came from.

### Habits that give clean records

- **One change per run.** "Swapped R1 for 3300 ohms and changed C1" is recorded, but flagged: the cause of the result
  cannot be isolated.
- **Say a number, not "better".** "It's better now" makes the notebook ask "better than which run?". It does not guess.
- **Say the unit.** "6 inch long" is kept as 6 in and shown with 15.2 cm beside it.
- **Correct it in your own words.** If the recogniser mishears ("hamel"), the notebook may say "I took hamel as hammer".
  Your original words are never overwritten, and a repair never changes a number.

### What the notebook says back

Each reply has a spoken part of at most 32 words, a screen part with the detail, and an earcon (a short sound named
in the reply, such as `CHIME_VERIFIED` or a conflict alert). "Read it" speaks the full text.

Answers say what kind they are:

| Spoken as | Means |
|---|---|
| "From your notebook: ..." | cites your stored words; every number in it is in a cited span |
| "General advice, not from your notebook: ..." | the model's general knowledge; never stored |
| "I could not check this against your notebook: ..." | the model claimed a fact the code could not confirm |

## Projects

Each thing you build is a **project**: a name and a profile (woodworking, electronics, joinery, generic, or your own).
Runs are numbered from 1 in each project and checked only against that project's runs.

- On the phone: pick a project in the **Project** list, or **New project**. Nothing is sent until a project is chosen.
- In the API: `GET /projects`, `POST /projects {"name", "profile"}`, `PATCH /projects/{id} {"name", "archived"}`.
  Archiving hides a project; its runs stay.

More in [docs/projects.md](docs/projects.md).

## The phone app

1. Start the server on an address the phone can reach (see [INSTALL.md](INSTALL.md), section 3).
2. Open the app and set **Server address**, for example `http://192.168.1.20:8000`.
3. Choose or create a project.
4. Press the record button, speak, and wait. A turn that calls the model can take 20 to 30 seconds.
5. Rotate to landscape for the timeline and the side-by-side diff of two runs.

If the app cannot reach the server over Tailscale, open the Tailscale app once on the phone to wake it.

## The audit dashboard

Open `http://<host>:<port>/admin` and log in with `NOTEBOOK_ADMIN_TOKEN`. It shows every run, span, engine verdict,
refused narration, answered question, model call and event. It also lets you edit, test and approve profiles.
See [docs/audit-ui.md](docs/audit-ui.md).

## The command line

Nothing is stored by these commands except `serve` and `--record`.

```bash
py app.py process "Run 2: Switched to 220 grit, smoothness now 7." --profile woodworking
py app.py batch notebook/demo_narrations.txt           # a file of narrations
py app.py causal notebook/demo_narrations.txt          # which change caused the improvement?
py app.py api "Run 10: Changed R1 to 3300 ohms, voltage reads 5.4V"   # the JSON the API would return
py app.py interactive                                   # type narrations one by one
```

Add `--llm` to `process`, `batch` or `demo` to let the model read what the rules missed.
`NOTEBOOK_LLM_REPLAY=1` uses saved answers only, with no network.

### Demos

```bash
py app.py demo                         # electronics; also --profile woodworking or --profile generic
py app.py demo joinery-mallet          # 24 runs, checked against a hand-written answer key
py app.py demo joinery-gada            # 20 runs
NOTEBOOK_LLM_REPLAY=1 py app.py record-session hammer-nepal   # re-record the hammer session offline
```

Re-recording with `NOTEBOOK_LLM_REPLAY=1` must give the same event-log head hash. With `--llm` instead, it asks the
live model and replaces the saved answers.

With the server running, load demo runs into it: `curl -X POST "localhost:8000/demo/seed?profile=woodworking"`.

### Domains (profiles)

```bash
py app.py profile list
py app.py profile new baking                                   # starter file in data/profiles/baking.json
py app.py profile test woodworking "Sanded with 120 grit, smoothness is 4"
py app.py profile test baking "set the oven to 180, result is 5" --earlier "set the oven to 170, result is 4"
py app.py profile validate data/profiles/baking.json
py app.py profile draft joinery joinery_grain "I also want to record the grain of the wood" --llm
```

`profile test` shows which rules matched and what would be stored, and saves nothing. `profile draft` asks the model
for new variables and prints a draft; you approve it on `/admin/drafts`. See [docs/profiles.md](docs/profiles.md).

### Check the event log

```bash
py app.py ledger verify                                         # the live database
py app.py ledger verify notebook/demos/recorded/hammer-nepal.sqlite3
```

It reports the event count, the head hash, and whether every stored run matches its event. The API has the same check
at `GET /ledger/verify`.

### Evaluate the parser

```bash
py app.py eval                         # rules alone, joinery profile, dev, held-out and demo sets
py app.py eval --set dev --llm         # with the model and its gate
```

Every model run on the held-out set is logged in `notebook/eval/heldout_runs.jsonl`. Results so far are in
[docs/llm-eval.md](docs/llm-eval.md).

## The HTTP API

Interactive docs are at `/docs`. The JSON API has no login: use it only on a trusted network.

| Endpoint | Purpose |
|---|---|
| `POST /narrations` | add a narration (`text`, `request_id`, `captured_at`, optional `profile`, `project`) |
| `POST /narrations/{run}/clarify` | answer "better than which run?" |
| `GET /projects`, `POST /projects`, `PATCH /projects/{id}` | list, create, rename or archive projects |
| `GET /runs`, `GET /runs/{run}` | the timeline and one run |
| `GET /diff?a=2&b=3` | two runs side by side |
| `GET /causal` | which change caused the improvement |
| `GET /profiles`, `GET /profiles/{id}` | the domains the notebook understands |
| `PUT /profiles/{id}`, `POST /profiles/test` | save or try a profile (admin token) |
| `GET /ledger/verify` | check the event log |
| `POST /demo/seed` | load a profile's demo runs |

Endpoints that read or write runs take an optional `project` and `profile`. Without a project, the profile's default
project is used, so older clients keep working.

## The replay site

```bash
py app.py export-site --build
python3 -m http.server -d ../../showcase/dist 8080
```

Open `http://127.0.0.1:8080`:

- **Phone and desktop, side by side**: the recorded hammer session, step by step.
- **Try to cheat the notebook**: one stored word is changed and the event log stops verifying.
- **The same session in CAPME's own audit page**: CAPME's audit page reading the recording.

[JUDGES.md](JUDGES.md) walks through what to notice at each step.

## Day-to-day care

- Restart the server after code changes: `pkill -f "[a]pp.py serve"`, then start it again.
- Back up before anything risky: `sqlite3 data/notebook.sqlite3 ".backup <file>"`. A plain `cp` can lose recent data.
- Never commit `data/`, `.android-home/` or `.gradle-home/`.
