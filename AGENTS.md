# CAPME agent guide

Full guidance is in `.kiro/steering/`. Read `info-barrier.md` first. The spec is in `.kiro/specs/capme-engine/`.

## Five rules that matter most
1. `requirements.md` and "Design Amendment A" in `design.md` win over older design text.
2. Builder writes only `src/` and `tests/unit/` (plus `transport/` for `transport-layer` tasks). Never `tests/properties/`, `verification/` or `.kiro/`.
3. Only the Verifier_Compiler writes `tests/properties/`, and it reads only `requirements.md`, `design.md` and the task's zero-logic stubs.
4. Hooks and the `capme-verification` MCP server make no LLM calls. Verifier, Builder, Vanilla and Arbiter are separate Kiro Agent_Steps.
5. Never put secret values in files, logs or docs. Use environment variable names only.

## Save context
Never read `requirements.md`, `design.md` or `tasks.md` whole (about 415 KB together). For a task, run `python3 scripts/spec_slice.py <task id>` once. It prints only the cited requirements, the design component and the properties.

## Do not edit
`requirements.md`, `design.md`, `tasks.md`, `.kiro/hooks/verification-*.json`, `.kiro/settings/mcp.json`, the Tier_Registry and the Gate_Status_File, unless the task says so.

## Honesty
Anything not measured is written as NOT YET MEASURED. Agent permissions are not an operating-system sandbox.
