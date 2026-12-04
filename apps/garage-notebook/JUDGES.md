# Garage Lab Notebook: a guide for judges

A voice notebook for a workshop, built on the CAPME engine. You talk to your phone while you work. The notebook keeps what you said
word for word, finds the numbers, answers your questions, and checks itself. A model may propose; deterministic code decides what is
kept. Everything is auditable.

This folder lives in the CAPME repository at `apps/garage-notebook/`. It uses the repository's own `src/capme` engine. Nothing in
`src/` was changed.

## See it without installing anything (3 minutes)

```bash
cd apps/garage-notebook
PYTHONPATH=. ../../.venv/bin/python app.py export-site --build     # once; needs node and npm for the CAPME page
python3 -m http.server -d ../../showcase/dist 8080                            # then open http://127.0.0.1:8080
```

Open **Phone and desktop, side by side** and press Play. The left side is the phone: what the app showed and said. The right side is
the notebook's audit of the same moment.

| Step | What to notice |
|---|---|
| 1 | The owner's own words: a statement and a question in one breath. The notebook stores the goal and answers the wood question, labelled "general advice, not from your notebook". |
| 2 | "Step by step guiding making the **hamel**": the recogniser's mistake. The notebook says "I took hamel as hammer" and gives a short plan. |
| 3 | Four sizes in inches. They are recorded with a metric figure beside them (6 in, 15.2 cm), "take" is read as "thick", and the notebook says the 5 inch handle is a mistake. Open the tab **This moment** to see what the model proposed and what the verifier kept or refused. |
| 4 | "What kind of **food**": heard for "wood". The notebook notices and says what it assumed. |
| 5 | A 100 inch handle. The notebook says so. |
| 6 to 10 | Sanding runs. The CAPME engine raises three conflict alerts (steps 8 to 10): an ambiguous comparison, a stated starting grit that contradicts the previous run, and a finer grit with a worse result. The earcon is named on the phone screen; no sound plays in the replay. |

Then open **Try to cheat the notebook**: one stored word is changed in a throwaway copy, and the event log no longer verifies. Then
open **The same session in CAPME's own audit page**: CAPME's desktop audit page (copied unchanged from `src/desktop/src/audit`) reading
this recording.

## What is real, what is recorded

- The session was recorded once against a live model through the real server (`app.py record-session hammer-nepal --llm`). The model's
  answers are saved, so the replay needs no network and gives the same event-log head hash every time (a test checks this).
- The first sentences are the owner's own words from the phone, speech mistakes included. The sanding numbers are illustrative
  placeholders, not measurements.
- No audio is recorded. The phone screens that change with each step are an HTML copy of the Android app's screens. Under them is one real screenshot of the app (version 0.4.0) on the owner's phone.

## Try it live

```bash
NOTEBOOK_ADMIN_TOKEN=<16 or more characters> NOTEBOOK_LLM=on PYTHONPATH=. ../../.venv/bin/python app.py serve 127.0.0.1 8000
```

`/admin` is the audit dashboard. The Android app (`android/`, version 0.4.0) talks to the same server. There is no login on the API:
use it only on a trusted network.

## What is not built (honestly)

- The agent does not yet offer opinions as proposals you can accept, skip or decline, and has no autonomy setting.
- A wild value ("100 inches") is challenged when you ask about it, but not when you only state it.
- A turn can take 20 to 30 seconds when it needs two model calls. The target was 10. Not met.
- The Android 0.4.0 dark theme is installed and its main screen was checked on the phone. The reply cards, the listening state and the "Read it" button have not been checked on the phone: NOT YET MEASURED on a device.
- How often the model proposes a correct speech repair is NOT YET MEASURED. Cost per turn is NOT YET MEASURED.
- The specs for what comes next are in `.kiro/specs/garage-notebook-agent/`.

## Checks

```bash
PYTHONPATH=. ../../.venv/bin/python -m pytest -q tests --ignore=tests/test_site_playwright.py
PYTHONPATH=. ../../.venv/bin/python -m pytest -q tests/test_site_playwright.py     # starts Chromium; run it alone
PYTHONPATH=. ../../.venv/bin/python -m mypy --strict notebook
node --test tests/js/*.test.mjs && (cd ../../showcase/garage/capme && npm test)
```
