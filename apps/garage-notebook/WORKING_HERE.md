# Working from this folder

This folder (`apps/garage-notebook/`) is now the home of the project. The old sandbox copy is a backup and is no longer updated.

## What lives where

| Thing | Where | In git? |
|---|---|---|
| Server, parser, audit UI | `notebook/`, `app.py` | yes |
| Android app (version 0.4.0) | `android/` | yes (build output is not) |
| Recorded demos and the hammer session | `notebook/demos/recorded/` | yes |
| Replay site source | `site/` (`showcase/dist/garage/` (repository root) is rebuilt) | source yes, `dist/` no |
| Specs for what comes next | `.kiro/specs/garage-notebook-agent/` | yes |
| Your live database (the phone's projects) | `data/notebook.sqlite3` | **no** (it holds your narrations) |
| Saved model answers for live use | `data/llm-cache/` | no |
| Android debug signing key | `.android-home/debug.keystore` | **no, never commit it** |
| Gradle's offline cache | `.gradle-home/` | no |

Use the repository's venv: `../../.venv/bin/python`. The engine is the repository's `src/capme`.

## Already done for you

- The live server is running from this folder on `100.67.231.50:8000`, using `data/notebook.sqlite3`, a copy made with `sqlite3 .backup` at 16:44. The phone talks to it. Its event log verifies (21 events, 12 runs).
- Android 0.4.0 was built from this folder and installed over the old one on your phone (same signing key).
- The old sandbox server is stopped. Anything said on the phone now goes into this folder's database, not the sandbox's.

## Commands

```bash
cd apps/garage-notebook

# the server (the token is yours; it is never stored)
NOTEBOOK_ADMIN_TOKEN=<16+ characters> scripts/serve_live.sh 100.67.231.50 8000     # stop it with: pkill -f "[a]pp.py serve"
# the dashboard: http://100.67.231.50:8000/admin  (log in with the token)

# the phone app
scripts/build_android.sh            # build
scripts/build_android.sh install    # build and install on the phone adb lists

# the replay site (the stage, the tamper page, CAPME's audit page)
PYTHONPATH=. ../../.venv/bin/python app.py export-site --build
python3 -m http.server -d ../../showcase/dist 8080                                            # http://127.0.0.1:8080
```

## Checks to run in this folder

```bash
PYTHONPATH=. ../../.venv/bin/python -m pytest -q tests --ignore=tests/test_site_playwright.py   # 900-odd tests
PYTHONPATH=. ../../.venv/bin/python -m pytest -q tests/test_site_playwright.py                  # starts Chromium; run it alone
PYTHONPATH=. ../../.venv/bin/python -m mypy --strict notebook
node --test tests/js/*.test.mjs && (cd ../../showcase/garage/capme && npm test)
```

To record the hammer session again: `NOTEBOOK_LLM_REPLAY=1 PYTHONPATH=. ../../.venv/bin/python app.py record-session hammer-nepal`
(same event-log head hash, no network). With `--llm` instead it asks the live model and replaces the saved answers.

## Things to know

- **Do not commit** `data/`, `.android-home/` or `.gradle-home/`. They are ignored by this folder's `.gitignore`. The debug key must stay the same, or the phone refuses the update.
- The CAPME repository's own rules (`AGENTS.md`, `.kiro/steering`) apply to `src/`, `tests/properties/`, `verification/` and `.kiro/`. This folder touches none of them, and its tests live in `tests/` here.
- The branch `garage-notebook-demo` holds this folder's commits. `main` has none of it yet. To land it on `main`:
  `git checkout garage-notebook-demo -- apps/garage-notebook` then commit.
- The phone needs Tailscale awake. If it cannot reach the server, open the Tailscale app once.
- The admin token is not in any file here. If you forget it, set a new one when you start the server.
