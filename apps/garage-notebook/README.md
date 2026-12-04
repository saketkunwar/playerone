# Garage Lab Notebook

A voice-first lab notebook for the workshop, built on the CAPME engine (this repository's `src/capme`).

You talk to your phone while you work: "Run 2: swapped the 10k resistor for 4.7k, output now reads 5.2 volts."
The notebook keeps your exact words, records what changed and what was measured, flags contradictions between runs,
answers your questions, and answers "which change caused the improvement?" with run numbers and the words it rests on.

**A model may propose. Deterministic code decides what is stored.** Every stored value cites the words you said,
and every number is read again from those words by code. Model answers are labelled ("general advice, not from your
notebook") and are never stored as facts. Everything that is stored goes into a hash-chained event log that you can verify.

- New here? Read [INSTALL.md](INSTALL.md), then [USAGE.md](USAGE.md).
- Judging the demo? [JUDGES.md](JUDGES.md) is a three-minute tour that needs no phone.
- Working on the code (person or AI assistant)? Read [AGENTS.md](AGENTS.md) and [WORKING_HERE.md](WORKING_HERE.md).

## What it does

- **Projects and runs.** Each thing you build is a project with its own numbered runs, checked only against each other.
- **Any domain.** A *profile* holds the vocabulary and rules of one domain, as data. Electronics, woodworking, joinery
  and a generic fallback ship with it. You can write your own without code ([docs/profiles.md](docs/profiles.md)).
- **Nothing is lost.** Anything that is not a change or a measurement is kept as a note (goal, question, problem,
  to do, idea), so a project can start with "I want to make a hammer".
- **Checks on every run.** Two changes in one run (the cause cannot be isolated). An ambiguous comparison ("it's better
  now": the app asks "better than which run?"). A measurement that does not fit the change. A contradiction between
  runs, found by the engine's Allen and Belnap logic.
- **Questions and answers.** "What grit did I use last time?" gets an answer that cites your stored words.
  "Which wood should I use?" gets labelled general advice.
- **Units.** Measurements keep the unit you said, with a metric figure shown beside it ("6 in, 15.2 cm").
- **Short to the ear.** Spoken replies are summaries of at most 32 words. They end on whole sentences and every number
  in them is checked against the full reply. "Read it" speaks the full text.
- **Optional model fallback**, off by default. It reads the sentences the rules missed, repairs misheard words
  ("hamel" read as "hammer"), and answers questions. Each item passes a gate before it is kept ([docs/llm.md](docs/llm.md)).
- **Auditable.** `/admin` shows every run, span, engine verdict, refused narration and model call. `ledger verify`
  checks the event log.

## Parts

| Part | Where |
|---|---|
| Server and HTTP API (FastAPI, SQLite) | `notebook/server.py`, `service.py`, `storage.py`, `app.py` |
| Parser, notes, questions, units, speech | `notebook/parse.py`, `notes.py`, `intent.py`, `units.py`, `spoken.py`, `repair.py` |
| Model fallback and its gate | `notebook/llm/` (`verify.py` is the gate), `notebook/answer.py` |
| Engine reasoning and CSP | `notebook/reasoning.py`, `csp_builder.py`, `csp_validator.py` |
| Event log (hash chain) | `notebook/eventlog.py` |
| Profiles | `notebook/profiles/`, yours in `data/profiles/` |
| Audit dashboard | `notebook/web/` (served at `/admin`) |
| Android app (0.4.0, no third-party libraries) | `android/` |
| Recorded demos and the replay site | `notebook/demos/`, `notebook/record.py`, `export_site.py`, `showcase/garage/` (repository root) |
| Evaluation sets | `notebook/eval/` |
| Docs and specs | `docs/`, `.kiro/specs/garage-notebook-agent/` |

The specs are in this app's own `.kiro/specs/`, not the repository root's: the notebook was built as a separate Kiro workspace, and its six specs (`garage-notebook`, `-app`, `-llm`, `-profiles`, `-projects`, `-agent`) stay with the app. The coding agent was first steered only through CAPME (the showcase tour replays those sessions); most of the later work that extended it was done directly in kiro-cli.

## Quick start

From the repository root, once (details in [INSTALL.md](INSTALL.md)):

```bash
python3.12 -m venv .venv && .venv/bin/pip install -e "src[dev]"
```

Then, from this folder:

```bash
cd apps/garage-notebook
PYTHONPATH=. ../../.venv/bin/python app.py demo                 # run the electronics demo and check it
NOTEBOOK_ADMIN_TOKEN=<16 or more characters> PYTHONPATH=. ../../.venv/bin/python app.py serve 127.0.0.1 8000
curl -X POST "localhost:8000/demo/seed?profile=woodworking"     # load demo runs
```

Open `http://127.0.0.1:8000/admin` and log in with your token. Interactive API docs are at `/docs`.

## Safety

- The JSON API has **no login**. Run it on localhost or a trusted network (a home LAN, a tailnet), never on the public internet.
  `serve` prints a warning when you bind to any other address.
- The admin token and the model key are read from the environment and are never written to a file, log, page or cache.
- `data/` holds your narrations and is not committed. Neither is the Android debug key in `.android-home/`.

## What is not built yet

From [.kiro/specs/garage-notebook-agent/tasks.md](.kiro/specs/garage-notebook-agent/tasks.md):

- Opinions as proposals you can accept, skip or decline, and an autonomy setting.
- A plausibility challenge when you only *state* a wild value ("100 feet" for a hammer). Today it is challenged only when you ask about it.
- A single model call per turn. A turn that needs two calls takes 20 to 30 seconds; the target is 10.
- The blueprint, step-by-step guide and plan views.

Not yet measured: the Android reply cards, listening state and "Read it" button on a real phone; how often the
model proposes a correct speech repair; the cost per turn.

## Docs

| Doc | About |
|---|---|
| [docs/projects.md](docs/projects.md) | projects, notes, questions |
| [docs/profiles.md](docs/profiles.md) | define your own domain |
| [docs/llm.md](docs/llm.md), [docs/llm-eval.md](docs/llm-eval.md) | the model fallback and its measured results |
| [docs/audit-ui.md](docs/audit-ui.md) | the `/admin` dashboard |
| [docs/demo-site.md](docs/demo-site.md) | the recorded demos and replay site |
| [docs/engine-usage.md](docs/engine-usage.md), [docs/schema-gap.md](docs/schema-gap.md) | what the notebook uses of CAPME, and what it lacks |

## License

Apache License 2.0, the same as the rest of this repository. See [LICENSE](../../LICENSE).
