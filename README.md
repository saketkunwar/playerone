# CAPME

**Context-Adaptive Presentation & Modality Engine.** The language model does not write prose for you to trust. It emits
a schema-validated *Canonical Semantic Payload* (CSP). A deterministic *Presentation_Compiler* then projects that payload
onto how you are working right now (your *cognitive mode*) and the screen in front of you (your *device class*).

Truth-bearing content (derivations, provenance, conflicts between sources) is computed and checked by deterministic code
and calibrated classifiers. Presentation preferences can be learned from you. Truth-bearing content changes only
through calibration.

- See it without installing anything: the recorded replay site in [showcase/](showcase/README.md) (CAPME on real
  sessions, and the Garage Lab Notebook it helped build)
- Android apps (CAPME and the garage notebook, debug builds): [GitHub Releases](https://github.com/saketkunwar/playerone/releases/tag/v0.1.0-kiroween).
  They need their backend running and reachable from the phone.
- Install: [INSTALL.md](INSTALL.md)
- Use: [USAGE.md](USAGE.md)
- Phone access over Tailscale, for both apps: [TAILSCALE.md](TAILSCALE.md)
- Working on the code, person or AI assistant: [AGENTS.md](AGENTS.md) and `.kiro/steering/`

## What it does

- **One answer, three modes.**
  - `MODE_1_KINETIC`: you are moving and your hands are busy. You get voice and earcons.
  - `MODE_2_GLANCEABLE`: you get a headline and a few facts.
  - `MODE_3_DEEP_AUDIT`: you get every claim, its derivation and its sources.

  A manual mode override always wins over auto-detection.
- **Two device classes.** The Android_App (`MOBILE_PORTRAIT_TOUCH`) and the Desktop_Client (`DESKTOP_LANDSCAPE`) receive the
  same CSP, compiled differently.
- **Conflicts are preserved.** When sources disagree, CAPME says so with the evidence, instead of averaging the
  disagreement away. Only the epistemic layer may set or clear a conflict.
- **Agent front end.** You point CAPME at a project folder and run coding-agent sessions on it from the desk or the phone.
  Kiro (`kiro-cli acp`) does the work. CAPME presents what happened, asks for your approval where policy says so, and
  checks the work.
- **Voice.** The vendored Pipecat stack in `transport/` provides the voice path: Silero VAD, Whisper speech
  recognition and Kokoro speech synthesis over WebRTC.
- **Memory in four layers.**
  - L1: in-process memory.
  - L2: the phone's Room database.
  - L3: SQLite WAL on the backend.
  - L4: SQLite with FTS5 search.
- **Audit.** Every turn, check run, CSP and source can be opened and exported.

## Architecture

```
 Android_App (Kotlin, Compose)          Desktop_Client (React, Vite)
        \                                     /
         \---- WSS /ws (Wire_Protocol) ------/      HTTPS /api/...
                          |
               CAPME backend (Python 3.12, FastAPI, uvicorn, TLS only)
     CSP schemas . Presentation_Compiler . epistemic and conflict logic . memory L3/L4
     Agent_Gateway -> kiro-cli acp           LLM_Provider (Anthropic or Muse)
     Jev_Classifier -> Ollama `tev1`         audio transport (transport/)
```

| Path | What |
|---|---|
| `src/capme/` | the backend: `csp/`, `epistemic/`, `memory/`, `views/`, `agent/`, `audit/`, `bridge/`, `jev/`, `llm/`, `voice/`, `security/` |
| `src/desktop/` | the Desktop_Client, a Vite web app served by the backend |
| `src/android/` | the Android_App, a Gradle project (application id `ai.capme.android`) |
| `src/capme_verification/` | the Verification_MCP server, task hooks and mutation gate |
| `transport/` | the vendored audio transport (changed only by transport-layer tasks) |
| `tests/unit/` | unit tests written by the Builder (Python, desktop, Android) |
| `tests/` properties folder | the locked property-test harness, written only by the Verifier_Compiler |
| `verification/` | tier registry, gate status, verification log, vanilla baselines |
| `config/` | `capme.example.toml`; your `secrets.env` (git-ignored) |
| `data/` | SQLite databases and project sources (git-ignored) |
| `apps/garage-notebook/` | a demo app built on the engine ([its README](apps/garage-notebook/README.md)) |
| `.kiro/specs/capme-engine/` | the spec: `requirements.md`, `design.md`, `tasks.md` |
| `.kiro/specs/capme-agent-frontend/` | the agent front end spec |
| `apps/garage-notebook/.kiro/specs/` | the garage notebook's six specs |
| `docs/` | write-ups, measurements and decisions |

The garage notebook keeps its own `.kiro/` inside `apps/garage-notebook/`. It is a separate project, built in its own workspace: the coding agent was first steered only through CAPME (the showcase tour replays those sessions), and most of the later work that extended it was done directly in kiro-cli. Its specs stay with the app they describe. The root `.kiro/` holds CAPME's specs, steering, hooks and agents.

## How it was built: hardened verification

CAPME is built task by task from `tasks.md` with Kiro. Each task has a tier (0, 1 or 2), set only in `tasks.md`:

- Three model roles are kept apart:
  - The **Builder** (Claude Sonnet) writes `src/` and `tests/unit/`.
  - The **Verifier_Compiler** (GPT-5.6 Luna) writes a locked property-test harness. It works from the spec and
    zero-logic stubs only, never the implementation.
  - The **Arbiter** (Claude Opus) settles disputes.
- Tier 2 tasks must pass the locked harness and a **Mutation_Gate** with a kill rate of 0.85 or higher. The mutation
  tools are mutmut for Python, StrykerJS for TypeScript and PIT for Kotlin.
- A **Vanilla_Baseline_Agent** writes a conventional test suite for the same task. Comparing the two is a deliverable.
- Hooks and the `capme-verification` MCP server make no LLM calls.

These rules are enforced by hooks after the fact. Kiro agents run with your filesystem permissions and are not in an
operating-system sandbox. See [docs/kiro-tiers.md](docs/kiro-tiers.md), [docs/mutation-testing.md](docs/mutation-testing.md)
and `.kiro/steering/info-barrier.md`.

## Security in brief

- The backend serves **HTTPS only** and refuses to start without a certificate and key.
- Every API and WebSocket call needs a bearer token of at least 32 characters. The token is compared in constant time.
- Without an explicit bind address the backend listens on the machine's Tailscale address, or on `127.0.0.1`.
- Secrets come only from environment variables or the git-ignored `config/secrets.env`. The backend refuses to start if
  that file is tracked by git. Secret values are redacted from every log line.
- The Jev classifier is the `tev1` System One model served by Ollama, on this machine or another one set by `OLLAMA_HOST`.
  In development and test, any other Jev provider and any Jev API key are refused.

## Docs

| Doc | About |
|---|---|
| [TAILSCALE.md](TAILSCALE.md) | reaching both backends from the phone: certificates, addresses, troubleshooting |
| [docs/presentation/](docs/presentation/) | the decks and videos (`dec2.html` is the source of the 60 s verification video) |
| [docs/laptop-handoff.md](docs/laptop-handoff.md) | setting CAPME up on another machine, with what to copy |
| [docs/agent-frontend-first-project.md](docs/agent-frontend-first-project.md) | the first real project run through the agent front end, with measured numbers |
| [docs/kiro-workflow.md](docs/kiro-workflow.md) | how the Kiro workflow ran a task |
| [docs/kiro-tiers.md](docs/kiro-tiers.md) | verification tiers 0, 1 and 2 |
| [docs/mutation-testing.md](docs/mutation-testing.md) | the mutation gate and its results |
| [docs/kiro-slicer.md](docs/kiro-slicer.md) | `scripts/spec_slice.py`, reading the spec by section |
| [verification/README.md](verification/README.md) | the verification folder (parts of it are out of date) |

## License

Apache License 2.0. See [LICENSE](LICENSE).
