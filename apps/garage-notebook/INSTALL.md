# Installing the Garage Lab Notebook

The notebook has three parts. Only the server is required.

| Part | Needs | Required? |
|---|---|---|
| Server, command line, audit dashboard | Python 3.12 and the repository's venv | yes |
| Android app | JDK 17, Android SDK platform 34, Gradle 8.2, a phone or emulator (Android 8.0, API 26, or newer) | no |
| Replay site with CAPME's audit page | Node.js and npm (tested with Node 22) | no |

All commands below assume the repository is at `playerone/` and the notebook at `playerone/apps/garage-notebook/`.

## 1. Python and the engine

The notebook has no dependencies of its own. It uses the CAPME engine (`src/capme`) and the packages that come with it
(FastAPI, uvicorn, pydantic, httpx, python-multipart). From the repository root:

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e "src[dev]"
```

The `dev` extra adds pytest, mypy, Hypothesis and Playwright, which the notebook's tests use.
`apps/garage-notebook/requirements-dev.txt` lists the two test packages the notebook needs, if you install them separately.

Check it:

```bash
cd apps/garage-notebook
PYTHONPATH=. ../../.venv/bin/python app.py demo
```

It runs the electronics demo and checks it against what it must produce. Every command in this folder runs with
`PYTHONPATH=.` and the repository's Python, `../../.venv/bin/python`.

### Chromium for the browser test (optional)

`tests/test_site_playwright.py` drives the replay site in Chromium:

```bash
../../.venv/bin/python -m playwright install chromium
```

## 2. Configuration

Configuration is by environment variable only. Nothing secret is ever written to a file.

| Variable | Meaning | Default |
|---|---|---|
| `NOTEBOOK_ADMIN_TOKEN` | password for `/admin` and for saving profiles, at least 16 characters | unset: those features are off |
| `NOTEBOOK_DB_PATH` | the SQLite database | `data/notebook.sqlite3` |
| `NOTEBOOK_PROFILES_DIR` | your own profiles | `data/profiles/` |
| `NOTEBOOK_LLM` | `on` to use the model fallback | off |
| `NOTEBOOK_LLM_MODEL` | model id (else `CAPME_LLM_MODEL`) | `muse-spark-1.3-contributor` |
| `MODEL_API_KEY` | the model key (or the owner's auth file, mode 600) | unset |
| `NOTEBOOK_LLM_REPLAY` | `1`: use saved answers only, never the network | off |
| `NOTEBOOK_LLM_CACHE_DIR` | where saved answers live | `notebook/llm/cache` |
| `NOTEBOOK_LLM_TIMEOUT`, `NOTEBOOK_LLM_MAX_TOKENS` | seconds and output tokens per call | 20 and 4000 |
| `NOTEBOOK_LLM_MAX_CALLS_PER_RUN`, `NOTEBOOK_LLM_MAX_CALLS_PER_SESSION` | caps on live calls | 2 and 100 |
| `NOTEBOOK_LLM_PRICE_IN`, `NOTEBOOK_LLM_PRICE_OUT` | dollars per million tokens, to compute a cost | unset: no cost shown |

The model is optional. Without it the notebook records with its rules alone and says when it did not understand.
See [docs/llm.md](docs/llm.md) for what the model is allowed to do.

## 3. The server

```bash
cd apps/garage-notebook
NOTEBOOK_ADMIN_TOKEN=<16 or more characters> PYTHONPATH=. ../../.venv/bin/python app.py serve 127.0.0.1 8000
```

- `http://127.0.0.1:8000/admin`: the audit dashboard (log in with the token).
- `http://127.0.0.1:8000/docs`: the interactive API docs.

For live use with the model and a phone, `scripts/serve_live.sh <host> <port>` sets the model on, a 45 s timeout,
8000 output tokens, and keeps the database and saved answers in `data/`:

```bash
NOTEBOOK_ADMIN_TOKEN=<16 or more characters> scripts/serve_live.sh <your LAN or Tailscale address> 8000
```

The API has **no login**. Bind it only to localhost or a trusted network. To stop it: `pkill -f "[a]pp.py serve"`.
There is no hot reload, so restart it after changing code.

## 4. The Android app (optional)

Install JDK 17, the Android SDK with platform 34, and Gradle 8.2. Then:

```bash
cd apps/garage-notebook/android
JAVA_HOME=<jdk17> ANDROID_HOME=<sdk> gradle :app:assembleDebug
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

The first build needs the network to fill Gradle's cache. Later builds can add `--offline`.

`scripts/build_android.sh [install]` does the same offline, and keeps the Gradle cache in `.gradle-home/` and the
debug signing key in `.android-home/`. Its JDK, SDK and Gradle paths are written for the owner's machine: edit them
for yours. Keep the same debug key, or the phone refuses to update the installed app. Never commit it.

In the app, set the server address. An emulator reaches your computer at `http://10.0.2.2:8000` (the default).
A phone needs your computer's LAN or Tailscale address, and the server must be started on that address. The Tailscale
setup for both apps is in [TAILSCALE.md](../../TAILSCALE.md) at the repository root.
The app needs the microphone permission, which only you can grant on the phone.

## 5. The replay site (optional)

```bash
cd apps/garage-notebook
PYTHONPATH=. ../../.venv/bin/python app.py export-site --build    # --build also builds CAPME's audit page with npm
python3 -m http.server -d ../../showcase/dist 8080                           # open http://127.0.0.1:8080
```

No model and no network are needed. The site replays the committed recordings in `notebook/demos/recorded/`.

## 6. Check the install

Run these one at a time. Each is a heavy job on a small machine.

```bash
cd apps/garage-notebook
PYTHONPATH=. ../../.venv/bin/python -m pytest -q tests --ignore=tests/test_site_playwright.py
PYTHONPATH=. ../../.venv/bin/python -m mypy --strict notebook
node --test tests/js/*.test.mjs && (cd ../../showcase/garage/capme && npm test)
PYTHONPATH=. ../../.venv/bin/python -m pytest -q tests/test_site_playwright.py    # starts Chromium; run it alone
```

The tests use no network.

## Backups

The database uses SQLite's write-ahead log, so a plain `cp` can lose recent data. Back up with:

```bash
sqlite3 data/notebook.sqlite3 ".backup data/notebook-backup.sqlite3"
```

Back up before any migration, and rehearse the migration on a copy first.
