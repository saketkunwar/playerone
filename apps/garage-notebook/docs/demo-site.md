# The recorded demos and the replay site

Four demos, one static site. Nothing on the site calls a model. The numbers in the demos are illustrative placeholders,
not measurements, and every page says so.

| Demo | What it is | Made from |
|---|---|---|
| Mallet | 24 runs: stock, shaping, a joint, glue-up, finish, test strikes. The notebook's own audit pages, one page per run | `notebook/demos/joinery-mallet.txt` |
| Gada | 20 runs: turning, drying, sanding, finish, balance, a wood test | `notebook/demos/joinery-gada.txt` |
| CAPME audit | The CAPME desktop audit page reading the mallet session: ledger, claims, spans and their bytes, check runs, and the approved profile change | the mallet recording |

## Make it

```bash
python app.py demo joinery-mallet --record --llm     # NOTEBOOK_LLM_REPLAY=1 to use only the saved model answers
python app.py demo joinery-gada   --record --llm
python app.py export-site --build                     # also builds the CAPME demo (needs node and npm)
```

A recording is one SQLite file in `notebook/demos/recorded/` made under a fixed clock and fixed ids from the saved model
answers, so recording again gives the same events and the same event-log head hash (a test checks this). Its event log
verifies. The mallet recording also holds the drafted `grain_type` profile and your approval of it.

`export-site` writes `showcase/dist/garage/` (repository root): each demo's dashboard, run list, one page per run (with the engine's verdict, the model's
proposals and the verifier's verdicts), compare pages, cause pages, events, profile and drafts, plus a landing page and
`vercel.json`. The pages are the audit UI's own page functions, rendered once, with every form removed and every link pointed
at a file. The only script is `replay.js`, which gives each run page a play button, speed and keys. Previous and next links
work without it.

## Audio

Each run has a line to read aloud, listed in `notebook/demos/recorded/<demo id>.audio.json`. Save your recording of run 3 of
the mallet as `showcase/garage/audio/joinery-mallet/03.mp3`, then run `export-site` again. A clip plays when its file exists and is skipped
when it does not, so some runs can have audio and others not. No audio exists yet.

## The CAPME demo

`showcase/garage/capme/` (repository root) is a small Vite and React project. It vendors three files of the CAPME desktop audit
(`AuditPage.tsx`, `api.ts`, `target.ts`) unchanged from the CAPME repository at the commit in `showcase/garage/capme/VENDORED.json`
(with the files' hashes; a test fails if one is edited). `notebook/export_capme.py` turns the mallet recording into the
responses the page's REST calls expect, and the page reads them from a file instead of a server. Export and delete are
refused. To copy the files again after CAPME changes: `python scripts/vendor_capme_audit.py`.

## Deploy (you do this; nothing here touches a hosting account)

The site is published together with the CAPME tour, from the repository root:

```bash
.venv/bin/python scripts/showcase/build_showcase.py     # runs export-site --build into showcase/dist/garage
cd showcase/dist
npx vercel deploy --prod
```

`showcase/dist` is static: no build command, no environment variables, no server code. The build merges this site's
headers (from `vercel_config`) into the root `vercel.json`, under `/garage/`. Check it first with any static server, for
example `python3 -m http.server -d showcase/dist 8080`, which does not send those headers; the tests in
`tests/test_site_playwright.py` serve this site with them.

## Checks

```bash
.venv/bin/pytest -q tests/test_record.py tests/test_export_site.py tests/test_export_capme.py
node --test tests/js/*.test.mjs
(cd ../../showcase/garage/capme && npm test && npx tsc --noEmit -p .)
.venv/bin/pytest -q tests/test_site_playwright.py    # starts Chromium; run it alone
```


## The stage and the hammer session

`hammer-nepal` is a session, not a list of runs. `notebook/demos/hammer-nepal.session.json` holds the sentences. `app.py record-session
hammer-nepal --llm` posts each one to the real server (as the phone does), keeps the database in
`notebook/demos/recorded/hammer-nepal.sqlite3` and every reply (what the phone showed and said) in `hammer-nepal.replies.json`. The
model's answers are saved in `notebook/demos/recorded/llm-cache/hammer-nepal/`, so `NOTEBOOK_LLM_REPLAY=1` records it again with the
same event-log head hash and no network.

`export-site` adds `hammer/stage.html`: a phone frame on the left, the audit pages of the same moment on the right in a frame, one
play button, speed and keys for both. The audit pages are the ones every demo has, without their own replay bar (the stage has its own
controls). A sentence that stored no run gets a page for its answer. `hammer/tamper.html` verifies the recording, then verifies a
throwaway copy with one narration edited and shows the failure. With `--build`, `capme/index.html?demo=hammer` is CAPME's audit page
over the same recording.

Only `hammer/` may be framed, and only by the site itself (see `vercel_config`). Every other page keeps `frame-ancestors 'none'`.
