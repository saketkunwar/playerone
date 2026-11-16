# Continuing CAPME on another machine (Wave 6)

Written 2026-11-16 on the desktop (`mutex`) at commit `a993974` plus this file. Give this whole file to the kiro-cli on the new machine.

## Prompt for the new kiro-cli

> Read `docs/laptop-handoff.md`, `AGENTS.md` and `.kiro/steering/` in `~/playerone`. Run the "Setup check" section and report every failing line, without fixing anything that needs sudo, secrets or a download over 1 GB. Then continue with Wave 6 of `.kiro/specs/capme-agent-frontend/tasks.md` (tasks 34 to 36), following "Working rules" below.

## State at handoff

- Engine spec (`capme-engine`): Waves 4 and 5 are ON HOLD by user decision. Do not start them.
- Agent-frontend spec (`capme-agent-frontend`): Waves 0 to 5 are done and ticked. Wave 6 is open:
  - 34.1 Desktop end-to-end (Playwright, fake ACP agent), Tier 1
  - 34.2 Android instrumentation on the USB phone, Tier 1 (needs the phone and the Android toolchain)
  - 34.3 Live kiro-cli and Muse run (tests marked `kiro` and `muse`; spends credits), Tier 1
  - 34.4 Security pass, Tier 1
  - 35 First real project (Evidence Desk on `pre-plans/`, then this repo), Tier 0; results to `docs/agent-frontend-first-project.md`
  - 36 Final checkpoint, Tier 0
- Full history and open items: `docs/kiro-workflow.md`, last sections "Agent-frontend Wave 4" and "Agent-frontend Wave 5".
- Open items carried into Wave 6: desk lands on Projects after "Open on desk"; run check and compact have no wire message (hidden); sessions are not resumed after a backend restart; Presenter `on_demand` and Presenter budget accounting not wired; phone-side approval, the `direct` backend and earcons on the phone are unverified; `export_session` does not redact secrets inside cited span text; `permission_requests` and `agent_actions` are never written in production.

## What travels through git and what does not

In git: all code, specs, steering (`.kiro/steering/`), the four CAPME agents (`.kiro/agents/`), the hooks (`.kiro/hooks/`), the Verification_MCP config (`.kiro/settings/mcp.json`), the Tier 2 recipe (`.kiro/workflows/`), spec slices, the verification state (`verification/gate_status.json`, `harness_hashes.json`, `tier_registry.json`, the log), the locked harnesses and every vanilla suite.

Not in git (set up by hand on the new machine):

| Item | Desktop location | How to get it on the laptop |
|---|---|---|
| Shell environment | `~/.bashrc` | Add the variables in "Environment" below |
| Muse (Meta Model API) credentials | `~/.config/muse/auth.json` (mode 0600) | Copy the file over a private channel (scp over Tailscale), then `chmod 600` |
| `tev1` classifier model | Ollama, `/usr/share/ollama/.ollama/models` (about 4.7 GB for `tev1`) | Install Ollama, then copy the model (see "tev1") |
| Android SDK, JDK 17, Gradle home | external drive `/run/media/saket/manta/android` | Plug in the drive, or install the same versions (see "Android") |
| gpg signing key | `~/.gnupg`, key `8691F3A7` | `gpg --export-secret-keys 8691F3A7` on the desktop, import on the laptop; commits are signed |
| kiro-cli login | kiro-cli 3.3.0 | Install kiro-cli and log in |
| Tailscale cert for the phone | made with `sudo tailscale cert <machine>.tailfe82f2.ts.net` | Make a new one for the laptop's MagicDNS name |
| `config/secrets.env`, `data/` | git-ignored, absent on the desktop too | Create when needed (see "Running the backend") |
| Kiro memories about this repo | Kiro memory store | May not follow you; the important ones are copied into "Lessons" below |

## Environment (`~/.bashrc`)

Names only. Copy the values from the desktop's `~/.bashrc` yourself; never paste them into files in the repo, chats or logs.

Needed for CAPME:

```bash
# Verification pipeline (values are model names, not secrets)
export VERIFICATION_PROJECT_ID=capme
export VERIFICATION_BUILDER_MODEL=claude-sonnet-5.5-medium
export VERIFICATION_VERIFIER_MODEL=gpt-5.6-luna
export VERIFICATION_ARBITER_MODEL=claude-opus

# Android toolchain (adjust ANDROID_ROOT if the drive mounts elsewhere)
export ANDROID_ROOT=/run/media/saket/manta/android
export JAVA_HOME=$ANDROID_ROOT/jdk-17.0.20.1+1
export ANDROID_HOME=$ANDROID_ROOT/sdk
export ANDROID_SDK_ROOT=$ANDROID_HOME
export GRADLE_USER_HOME=$ANDROID_ROOT/gradle-home
export PATH=$JAVA_HOME/bin:$ANDROID_ROOT/gradle-9.3.1/bin:$ANDROID_HOME/platform-tools:$PATH

# User binaries (node, kiro-cli, python3.12 links)
export PATH="$HOME/.local/bin:$PATH"
```

Other API keys in the desktop `~/.bashrc` that CAPME does not use (copy only if your other projects need them): `NASA_FIRMS_MAP_KEY`, `CLIMATIQ_API_KEY`, `COPERNICUS_CLIENT_ID`, `COPERNICUS_CLIENT_SECRET`.

CAPME's own runtime variables, set per run or in `config/secrets.env` (not in `~/.bashrc`): `CAPME_BEARER_TOKEN` (32+ chars), `CAPME_TLS_CERT`, `CAPME_TLS_KEY`, `CAPME_BIND_ADDRESS`, `CAPME_LLM_PROVIDER`, `CAPME_LLM_MODEL`, `CAPME_MUSE_AUTH_FILE`, `CAPME_MUSE_BASE_URL`, `CAPME_SECRETS_FILE`, `OLLAMA_HOST`. See `config/capme.example.toml`.

The desktop also has conda (`~/miniconda3/bin`) on PATH. Its `mypy` and `python3` are NOT the project's; always call `.venv/bin/python`, `.venv/bin/mypy`, `.venv/bin/pytest`.

## Tool versions (desktop)

| Tool | Version | Note |
|---|---|---|
| Python | 3.12.13 | `~/.local/bin/python3.12` links to Kiro Crew's bundled CPython; any 3.12 works |
| Node | v22.23.3 | `~/.local/bin/{node,npm,npx}` link to Kiro Crew's bundled Node, whose path changes on Crew updates. Install Node 22 properly on the laptop |
| kiro-cli | 3.3.0 | deletes arrive as shell `rm` in 3.3.0 (handled) |
| Ollama | 0.35.1 | system service |
| Tailscale | 1.104.1 | MagicDNS and HTTPS certificates enabled in the tailnet |
| Android | AGP 9.1.1, Kotlin 2.2.21, Gradle 9.3.1 (wrapper), JDK 17, SDK platforms 36 / 36.1, build-tools 36.0.0 | |

## Setup steps

```bash
cd ~ && git clone git@github.com:saketkunwar/playerone.git && cd playerone
python3.12 -m venv .venv && .venv/bin/pip install -e "src[dev]"
(cd src/desktop && npm ci)
```

Playwright is Python, in `.venv`, and uses the system Chromium (`chromium-browser`, via `executable_path` with `--no-sandbox`); no downloaded browsers. Install Chromium if the laptop has none.

### tev1

On the desktop: `ollama show tev1 --modelfile > tev1.Modelfile`, and copy the blob named in its `FROM` line (`/usr/share/ollama/.ollama/models/blobs/sha256-35f9...`). On the laptop: put the blob somewhere readable, edit `FROM` to that path, run `ollama create tev1 -f tev1.Modelfile`. Only the `-m tev1` tests and live classification need it. It takes about 6.5 GiB RAM while loaded.

### Android

`src/android/local.properties` (git-ignored) must say `sdk.dir=<your SDK path>`. Without the drive or the variables above, Gradle falls back to `~/.gradle` and downloads about 1.4 GB. Run `./gradlew` from `src/android`. Phone: Xiaomi 24090RA29G (Android 16), USB debugging on. MIUI blocks `adb input`, so a human taps. Install with `adb install -r -t <apk>`; MIUI refuses Gradle's own install.

## Setup check (run on the new machine)

```bash
cd ~/playerone
git log --oneline -1 && git status -sb | head -1
.venv/bin/python --version && node --version && kiro-cli --version
.venv/bin/mypy --strict src/capme src/capme_verification | tail -1
(cd src/desktop && npx tsc --noEmit -p . && npx vitest run | tail -3)
.venv/bin/python -m capme.inspect . | head -20          # Spec_Inspector
.venv/bin/python -m capme.doctor                        # bind/token FAIL is expected without config/secrets.env
ls -l ~/.config/muse/auth.json                          # must exist, mode 600
curl -s localhost:11434/api/tags | grep -o '"tev1[^"]*"'  # only if you need tev1
echo $JAVA_HOME $ANDROID_HOME && (cd src/android && ./gradlew :app:compileDebugKotlin -q)   # only for Android work
gpg --list-secret-keys 8691F3A7 >/dev/null && echo gpg ok
free -h && df -h ~
```

## Running the backend (phone or desk tests)

1. Run `sudo tailscale cert <laptop>.tailfe82f2.ts.net` in your own terminal and `chown` the files to you.
2. Make a fresh token (`python3 -c "import secrets;print(secrets.token_hex(24))"`) in a git-ignored file such as `config/secrets.env`, as `CAPME_BEARER_TOKEN=...`. Never paste it into a chat; if you do, make a new one.
3. `cd src/desktop && npx vite build` so the backend serves the desk. Start the backend with the cert, key, token and `CAPME_STATIC_DIR=src/desktop/dist`, bound to the Tailscale address.
4. Desk: `https://<laptop>.tailfe82f2.ts.net:8443/#token=<token>`. Phone: the same address on the connect screen. Use the hostname, not the IP; the certificate covers only the name.

## Working rules (from the steering files)

- Read `.kiro/steering/info-barrier.md` first. Builder writes only `src/` and `tests/unit/`; only the Verifier writes the locked harnesses (`<harness>/` below `tests/`); Vanilla writes only `verification/vanilla/<spec>/<task>/`.
- Never read `requirements.md`, `design.md` or `tasks.md` whole. Use `python3 scripts/spec_slice.py <task id> --spec capme-agent-frontend`.
- Memory: one heavy job at a time, `free -h` first (need 4 GiB available), cap heavy commands with `systemd-run --user --scope -q -p MemoryMax=4G -p MemorySwapMax=0`, never parallel test runs, unload `tev1` after classifier tests. The memory-budget numbers were measured on the 15 GiB desktop; re-check them if the laptop has less RAM.
- Broad check = three separate commands: `pytest tests -m "not tev1" --ignore=tests/unit/python/test_desk_approval_playwright.py` (about 20 min, includes live `kiro` tests), then `-m tev1`, then the Playwright desk test.
- Gates: `echo '{"config":{"task_id":"<id>","spec":"capme-agent-frontend"}}' | systemd-run ... python3 .kiro/workflows/scripts/capme_step.py pre`, then the same with `post`, nothing in between, never `post` after a failed `pre`.
- Anything not measured is written NOT YET MEASURED. No secret values anywhere.

## Lessons (copied from Kiro memory, in case memories do not follow)

- Mark the (a) locked-tests task `[-]` before a Verifier writes a harness, or the PreToolUse guard denies it. Never write the harness path literally in a tool call; the guard matches the text, even in docs.
- A Tier 2 gate PASS does not mean the task is done: compare the Builder's "not done" notes with the task text before ticking. Wave 5 had two such cases (logged as HARDENED_FALSE_NEGATIVE).
- Built UI must be mounted and driven against a live backend: the Wave 4 phone run found six bugs that every gate and unit test missed. For Android and desk work, test on the device or in a browser against a real backend, and have agents replay the app's exact wire frames with a probe client for the whole flow.
- Builders cannot write `.agents/` or `.kiro/`; they put notes in their final message, and reviewers re-run tests instead of requiring a notes file.
- `record_arbiter_resolution` does not exist; the Arbiter writes `DISPUTE_RESOLUTION.md` and re-locks with `lock_harness`. After an Arbiter, rerun the gate and run vanilla yourself. A task left ARBITRATING blocks every later gate `pre`.
- Hypothesis harness pitfalls: no `tmp_path` under `@given`; isolate git config (the user's global config signs commits); make generated ids unique; exclude surrogates (`Cs`) from text; strip generated titles.
- `test_kiro_policy_facts.py` fails if an interrupted run left `~/.kiro/agents/capme-probe-*.json`; move such files aside.
- kiro-cli as the agent backend: `kiro-cli acp --agent-engine v3` with no other flags; details in `.kiro/specs/capme-agent-frontend/acp-spike.md`.
- Commits: gpg signing works only while the passphrase cache is warm. If it times out, commit unsigned with `git -c commit.gpgsign=false commit` and re-sign in your own terminal (`git rebase --exec 'git commit --amend --no-edit -S' origin/main`). Never push unless asked.
- Work on one machine at a time and pull first. `verification/gate_status.json` and `harness_hashes.json` conflict otherwise, and a mismatched harness hash fails a gate as tampered.

## Laptop state (`pop-os`, set up 2026-11-16)

- 7.1 GiB RAM, 6 cores. The memory-budget numbers above are from the 15 GiB desktop.
- Python venv made with `uv` (the system has no `python3.12-venv`). Node 22.23.1. kiro-cli 3.3.0.
- Ollama 0.40.16 in `~/.local/ollama` (user space, not a service; start with `ollama serve`). The model is `tev1:0.8b`, copied to the name `tev1`. The 4B `tev1:latest` needs about 5.5 GiB and did not load here under a 5 GiB cap.
- Ollama 0.40 rejects `/api/generate` for decision models; `src/capme/jev/ollama.py` now lets the systemone probe do the load. With 0.8b, `-m tev1` gives 29 passed, 3 failed (direction checks: reask, `text_affect.reask`, `mutation_risk.cosmetic`). Run the `-m tev1` tests on the desktop with the 4B model.
- Android: JDK 17.0.21 and SDK 36 in `~/android`; Gradle home is the default `~/.gradle`. `:app:compileDebugKotlin` passes.
- Chromium: Playwright's Chrome for Testing, linked as `~/.local/bin/chromium`. The desk Playwright test passes.
- Secrets: `config/secrets.env` is NOT in `.gitignore`. The laptop keeps them in `~/.config/capme/secrets.env` (mode 600), and `~/.bashrc` sets `CAPME_SECRETS_FILE` to it. TLS cert and key go in `~/.config/capme/tls/` (needs `sudo tailscale cert` once).
