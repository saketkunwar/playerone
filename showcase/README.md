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
  garage/          the garage notebook's replay-site sources (moved here from apps/garage-notebook/site)
  pages/           landing page, garage front page, the live "try to cheat" check, shared CSS
  dist/            the build output (git-ignored); upload this
```

## Build and check

```bash
.venv/bin/python scripts/showcase/build_showcase.py            # from the stored recordings
.venv/bin/python scripts/showcase/build_showcase.py --record   # re-record CAPME from ~/capme-run/data first
python3 -m http.server -d showcase/dist 8080                     # open http://127.0.0.1:8080
cd showcase/dist && npx vercel deploy --prod                     # you do this; nothing here logs in anywhere
```

The site is deployed only from `showcase/dist` with the CLI. The repository-root `vercel.json` turns off Vercel's Git deployments (`git.deploymentEnabled: false`): the Vercel project is connected to this GitHub repository, and a Git build has no `showcase/dist` (it is git-ignored), so every push used to replace the live site with an empty one that answers 404.

`--only capme|garage|site` rebuilds one part. The build ends with `scripts/showcase/scan_recording.py`, which fails if it
finds a credential pattern, the value of a secret from this machine, a Tailscale address or this machine's user name
anywhere in `dist`.

`record_capme.py` ends by running `scripts/showcase/redact.py` on the recording. It masks Tailscale addresses
(`100.xx.xxx.xx`, including an address split across two streamed chunks), the Linux user name and Tailscale login
names (`example`). Each placeholder has the length of the original, because source citations are byte offsets into
`sources/*.txt`. Hashes are not recomputed: they are those of the original records, and the page only displays them.
Private LAN addresses (192.168.x.x) and device names are kept.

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
