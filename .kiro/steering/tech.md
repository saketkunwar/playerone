# Technology stack

Source: `.kiro/specs/capme-engine/design.md` (Technology Stack, Android package constraint, Pre_Fix_Snapshot detection).

| Area | Choice |
|---|---|
| Backend | Python 3.12, asyncio, FastAPI, uvicorn (with `websockets`) |
| Schemas | pydantic v2 models for CSP, Wire_Protocol, ledger, feedback |
| L1 memory | In-process dicts keyed by `session_id` (backend); Kotlin in-memory holders (phone) |
| L2 memory | Android Room (SQLite), `capme_l2.db` |
| L3 memory | SQLite WAL via `aiosqlite`, `data/capme_l3.db` |
| L4 memory | SQLite WAL with FTS5, `data/capme_l4.db` |
| LLM | `LLMProvider` protocol; `AnthropicProvider` on the `anthropic` SDK. Model from `CAPME_LLM_MODEL` |
| Jev_Classifier | `httpx.AsyncClient` to `{OLLAMA_HOST}/v1/systemone`, model `tev1` |
| Desktop_Client | TypeScript 5, React 18, Vite; Web Audio API; IndexedDB |
| Android_App | Kotlin 2, Jetpack Compose, OkHttp, Moshi, Room, Activity Recognition (Transition API), `AudioTrack` |
| Property testing | Hypothesis (Python), fast-check (TypeScript), Kotest property (Kotlin) |
| Verification server | `mcp` Python SDK (`FastMCP`), stdio transport, package `src/capme_verification/` |

## Type-check commands (design, Pre_Fix_Snapshot detection)
- Python: `mypy --strict src/capme src/capme_verification`
- TypeScript: `tsc --noEmit -p src/desktop`
- Kotlin: `./gradlew :app:compileDebugKotlin`

## Android package constraint
Vendored Kotlin sources are in package `com.example`. The Android_App uses namespace `com.example` (application id `ai.capme.android`). CAPME code goes under `com.example.capme.*`. The vendored directory is an extra source set, so it compiles unmodified.

## Setup
`python3.12 -m venv .venv && .venv/bin/pip install -e "src[dev]"` (design, Bootstrap order). Python packaging lives in `src/pyproject.toml`.

## Secrets
Environment variable names only. Never put values in code, logs or docs.
