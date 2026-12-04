# Installing CAPME

Only the backend is required. The other parts are optional and can be added later.

| Part | Needs | Required? |
|---|---|---|
| Backend | Linux, Python 3.12, a TLS certificate and key | yes |
| Desktop_Client | Node.js and npm (Node 22 is what the repository uses) | to use the desk |
| Agent front end | `kiro-cli`, logged in | to run agent sessions |
| Presenter model | a Muse key or an Anthropic API key | for model-written turns |
| Jev_Classifier | an Ollama server, local or remote, serving `tev1` (about 6.5 GiB RAM where it runs) | for classification and the `tev1` tests |
| Android_App | JDK 17, Android SDK 36, a phone with Android 10 (API 29) or newer | to use the phone |
| Phone access | Tailscale on the backend machine and the phone | to reach the backend from the phone |

The repository was developed on a 15 GiB RAM machine. Run one heavy job at a time (see "Memory" below).

## 1. Python backend

From the repository root:

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e "src[dev]"
```

This installs the `capme` and `capme_verification` packages with FastAPI, uvicorn, pydantic, aiosqlite, httpx, the
Anthropic SDK and the MCP SDK. The `dev` extra adds pytest, Hypothesis, mypy, mutmut and Playwright.

## 2. Secrets

Secrets come from environment variables or from a secrets file of `KEY=VALUE` lines. Environment variables win over the
file. The file is `config/secrets.env` by default, or the path in `CAPME_SECRETS_FILE`. `config/secrets.env` is
git-ignored. The backend refuses to start if the file is tracked by git.

Make a token and keep it out of chats and shell history:

```bash
python3 -c "import secrets; print(secrets.token_hex(24))"     # 48 characters
```

Required:

| Variable | Meaning |
|---|---|
| `CAPME_BEARER_TOKEN` | the token every client sends; at least 32 characters |
| `CAPME_TLS_CERT`, `CAPME_TLS_KEY` | paths to the certificate and the unencrypted key; there is no plain-HTTP mode |

Optional:

| Variable | Meaning | Default |
|---|---|---|
| `CAPME_PORT` | HTTPS port | `8443` |
| `CAPME_BIND_ADDRESS` | address to listen on | the Tailscale IPv4 address, else `127.0.0.1` |
| `CAPME_ENV` | `dev`, `test` or `prod` | `dev` |
| `CAPME_LLM_PROVIDER` | `anthropic` or `muse` | `anthropic` |
| `CAPME_LLM_MODEL`, `CAPME_LLM_MAX_TOKENS` | model id and output budget | none, `4096` |
| `ANTHROPIC_API_KEY` | key for the Anthropic provider | unset |
| `MODEL_API_KEY` or `CAPME_MUSE_AUTH_FILE` | the Muse key, or an auth file readable only by you (mode 600) | `~/.config/muse/auth.json` |
| `CAPME_MUSE_BASE_URL` | Muse API address | `https://api.meta.ai` |
| `OLLAMA_HOST` | where the Jev_Classifier finds Ollama | `http://localhost:11434` |
| `CAPME_SESSION_IDLE_S` | idle time before a session is suspended, in seconds | `1800` |
| `CAPME_USER_TZ` | your time zone | system |
| `CAPME_STATIC_DIR` | the built Desktop_Client | `src/desktop/dist` |
| `CAPME_VOICE_ENABLED`, `CAPME_STT_KIND`, `CAPME_STT_MODEL`, `CAPME_TTS_VOICE` | voice settings | on, `local_whisper`, `distil-medium-en`, `af_heart` |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST` | tracing | unset |

With `CAPME_LLM_PROVIDER=muse` the backend also refuses to start when the Muse key is missing, cannot be parsed, or its
auth file can be read by group or others. In `dev` and `test`, any Jev provider other than Ollama, and any
`JEV_API_KEY`, are refused.

## 3. TLS certificate

The phone needs a certificate it trusts. With Tailscale and MagicDNS (the full phone setup, including enabling HTTPS
certificates and renewing them, is in [TAILSCALE.md](TAILSCALE.md)):

```bash
sudo tailscale cert <machine>.<tailnet>.ts.net      # writes <name>.crt and <name>.key in the current folder
sudo chown "$USER" <machine>.<tailnet>.ts.net.*
```

Keep them outside the repository, for example in `~/.config/capme/tls/`. Then set `CAPME_TLS_CERT` and `CAPME_TLS_KEY`
to their paths.

For a desktop-only trial on `127.0.0.1` a self-signed certificate works. The browser warns about it, and the phone will
not accept it:

```bash
mkdir -p ~/.config/capme/tls
openssl req -x509 -newkey rsa:2048 -nodes -days 365 -subj "/CN=localhost" \
  -keyout ~/.config/capme/tls/key.pem -out ~/.config/capme/tls/cert.pem
```

## 4. Behaviour settings (optional)

```bash
cp config/capme.example.toml config/capme.toml
```

It sets the agent (`kiro_bin`, idle and stall timeouts, presenter `always` or `on_demand`, presenter provider), the
Muse model, the daily budgets (Kiro credits, Muse tokens), and the resource limits. The limits include at most 2 agent
processes, 2G memory per agent and 4G per check run. Unknown keys and out-of-range values stop startup, and the error
names the key and the line.

## 5. Desktop_Client

```bash
cd src/desktop
npm ci
npm run build          # type-checks, then builds into src/desktop/dist
```

The backend serves `src/desktop/dist` at `/` when it holds an `index.html`.

## 6. Agent front end (optional)

Install `kiro-cli` and log in:

```bash
kiro-cli login
kiro-cli whoami
```

CAPME starts it as `kiro-cli acp --agent-engine v3`. If the binary has another name or path, set `[agent].kiro_bin`
in `config/capme.toml`.

## 7. Jev_Classifier, `tev1` (optional)

The Jev_Classifier calls a System One decision model through Ollama's API, at `POST {OLLAMA_HOST}/v1/systemone`.
`tev1` is the model CAPME is developed and tested with. You need an Ollama server that serves it, either locally or
on another machine.

**Local Ollama** (the default, `OLLAMA_HOST=http://localhost:11434`). Install Ollama from [ollama.com](https://ollama.com),
then start it and pull the model:

```bash
ollama serve                 # or: systemctl start ollama, if it was installed as a service
ollama pull tev1
curl -s localhost:11434/api/tags | grep -o '"tev1[^"]*"'     # check that it is listed
```

The default `tev1` needs about 6.5 GiB RAM while loaded. On a machine with less RAM, a smaller tag such as
`tev1:0.8b` loads in less memory. It must be available under the plain name `tev1` (`ollama cp tev1:0.8b tev1`).
With `tev1:0.8b`, 3 of the 32 `-m tev1` tests failed on the laptop
([docs/laptop-handoff.md](docs/laptop-handoff.md)).

**Ollama on another machine.** Set `OLLAMA_HOST` to that server's address. The address must be reachable from the
backend, for example over Tailscale. The Jev_Classifier sends no API key or `Authorization` header. A hosted
service that needs a key, such as Ollama's cloud, does not work through this client yet. In `dev` and `test`, the
backend refuses `JEV_PROVIDER` values other than `ollama`, and refuses any `JEV_API_KEY`.

**Another System One model.** The model name is fixed to `tev1` in the code (`DEFAULT_MODEL` in
`src/capme/jev/ollama.py`). `JEV_MODEL` is mentioned there for `prod`, but nothing reads it yet. To try another
System One model, serve it under the name `tev1`, for example with `ollama cp <model> tev1`. Its answers must follow
the same `/v1/systemone` format. The classifier results and test expectations were measured with `tev1` only.

Without a reachable `tev1`, classification calls return safe defaults with confidence 0.

When you are done with a local `tev1`, unload it to free its memory:

```bash
curl -s localhost:11434/api/generate -d '{"model":"tev1","keep_alive":0}'
curl -s localhost:11434/api/ps      # expect "models":[]
```

## 8. Android_App (optional)

Set the SDK path in `src/android/local.properties` (git-ignored):

```
sdk.dir=/path/to/android/sdk
```

Then build and install:

```bash
cd src/android
JAVA_HOME=<jdk17> ./gradlew :app:assembleDebug -PcapmeDefaultAddress=https://<machine>.<tailnet>.ts.net:8443
adb install -r -t app/build/outputs/apk/debug/app-debug.apk
```

`capmeDefaultAddress` is optional. It pre-fills the backend address in debug builds and must start with `https://`.
The bearer token is never a build input: you enter it in the app. The first build downloads about 1.4 GB into
Gradle's cache. Stop the Gradle daemon when you are done (`./gradlew --stop`), because an idle daemon keeps about 2 GiB.

## 9. Check the install

```bash
.venv/bin/python -m capme.doctor
```

The doctor checks:

- `kiro-cli`, its login and ACP
- the Muse key and the model API
- Ollama and `tev1`
- free memory and disk
- `systemd-run`
- the bind address, the token and TLS
- the project paths

It prints `PASS` or `FAIL` with a fix for each check, makes no model generation calls, and exits 1 if any check fails.
A failed check for an optional part you skipped is expected.

## Memory

Each test or build job is small. Running several at once is what exhausts RAM.

- Run one heavy job at a time: pytest over a folder, vitest, a vite build, Gradle, mutation runs, the `tev1` tests.
- Check `free -h` before a heavy job. Do not start one with less than 4 GiB available.
- Cap heavy commands so that a runaway kills only itself:

```bash
systemd-run --user --scope -q -p MemoryMax=4G -p MemorySwapMax=0 <command>
```

The measured figures are in `.kiro/steering/memory-budget.md`.
