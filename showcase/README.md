# Showcase: the static replay site

One folder to publish: `showcase/dist/`. It shows CAPME on recorded real sessions, and the Garage Lab Notebook that CAPME
helped build. Nothing in it calls a model, an agent or a server: every click is live on the recording, and new questions
cannot be asked.

```
showcase/
  capme/           the CAPME tour (Vite project; uses src/desktop/node_modules, no install of its own)
    index.html     the tour: chapters, phone, desk
    desk.html      the real CAPME desk (src/desktop, unchanged) on a recorded backend
    src/replay.ts  the recorded backend: answers the desk's REST calls and WebSocket from recording/
    src/chapters.ts  the words and ids of each chapter (edit freely; keep the ids)
    src/views.tsx  draws CAPME's compiler plan (src/desktop/src/compiler/plan.ts) for the phone and desk views
    public/recording/  made by scripts/showcase/record_capme.py (not hand-edited)
    public/audio/  optional voice clips, one per chapter (see NARRATION.md)
  garage/          the garage notebook's replay-site sources (moved here from apps/garage-notebook/site)
  pages/           landing page, garage front page, the live "try to cheat" check, shared CSS
  NARRATION.md     lines to record in your own voice
  dist/            the build output (git-ignored); upload this
```

## Build and check

```bash
.venv/bin/python scripts/showcase/build_showcase.py            # from the stored recordings
.venv/bin/python scripts/showcase/build_showcase.py --record   # re-record CAPME from ~/capme-run/data first
python3 -m http.server -d showcase/dist 8080                     # open http://127.0.0.1:8080
cd showcase/dist && npx vercel deploy --prod                     # you do this; nothing here logs in anywhere
```

`--only capme|garage|site` rebuilds one part. The build ends with `scripts/showcase/scan_recording.py`, which fails if it
finds a credential pattern or the value of a secret from this machine anywhere in `dist`. It also lists home-folder paths
and Tailscale addresses, which are not secrets but are visible to anyone who opens the site.

## How the CAPME recording is made

`record_capme.py` copies the live data folder read-only (`mode=ro`), deletes every project but GarageNote from the copy,
and starts a throwaway backend on it with no model, no agent and no classifier. It then asks the backend what the desk
would ask: the WebSocket (`agent.subscribe` for each session) and every GET for the project. The answers are stored as
files, one per request. In the browser, `replay.ts` replaces `fetch` and `WebSocket` so the unchanged desk reads those
files. Requests that would change something (a prompt, an approval, an edit) are refused with a note.

## What is real and what is drawn here

| On the page | Where it comes from |
|---|---|
| Sessions, prompts, turns, approvals, ledger, reports, audit pages ("The real desk app" tab) | the real desk code on the recorded answers of the real backend |
| Which components each view shows, the pruned graph, all texts ("Same CSP", phone) | CAPME's compiler, run in the browser on the recorded CSP; the Android app runs a Kotlin port with an identical plan |
| The look of the phone and the desk views | drawn for this page |
| Phone screenshots in chapters 4, 5 and 7 | real screenshots of the Android app |
| The spoken words in "Speak" | the CSP's spoken projection, read by the browser's own voice |
| The earcon tones | CAPME's own earcon synthesiser (`src/desktop/src/earcon/synth.ts`) |
| The garage "try to cheat" check | the notebook's `verify` ported to JavaScript, on the hammer recording's events and runs |
