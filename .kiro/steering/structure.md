# Repository structure

Source: `.kiro/specs/capme-engine/design.md` (Repository layout, Package layout).

Most of this tree does not exist yet. `src/` and `tests/` are created by tasks 1.x in `tasks.md`. This file describes the target layout.

```
playerone/
├── src/
│   ├── capme/                backend (Python package)
│   ├── capme_verification/   Verification_MCP server
│   ├── desktop/              Desktop_Client (Vite project)
│   └── android/              Android_App (Gradle project)
├── transport/                vendored audio transport; changes only for the transport-layer task
├── tests/
│   ├── unit/{python,desktop,android}/     Builder-written unit tests
│   └── properties/{python,desktop,android}/   locked harness (Verifier_Compiler only)
├── verification/
│   ├── tier_registry.json, gate_status.json
│   ├── log/verification_log.jsonl, log/summary_report.md
│   └── vanilla/<task_id>/    Vanilla_Baseline_Agent output
├── config/                   capme.example.toml, secrets.env (git-ignored)
└── data/                     SQLite databases and sources (git-ignored)
```

## Entry points (design, Package layout)
- `python -m capme_verification` starts the MCP server over stdio.
- `python -m capme_verification.hook pre|post|backfill` runs the task hooks.
- `python -m capme_verification.tiers sync` regenerates the Tier_Registry from `tasks.md`.

## Specs
- `.kiro/specs/capme-engine/requirements.md`, `design.md`, `tasks.md`.
- `tasks.md` is the only place a tier is set.
- Where `design.md` conflicts with `requirements.md` or "Design Amendment A", the latter two win.

## Test locations
Vitest and Gradle read tests from `tests/unit/{desktop,android}` and `tests/properties/{desktop,android}` (design, Repository layout).

## Present in the repo today
`pre-plans/` (design notes, PDFs), `transport/` (vendored audio code), `verification/` (README and log dir), `.kiro/specs/`.
