---
name: bootstrap-on-a-new-project
description: How to register the capme-verification server on a new project, including the required environment variables and what happens when they are missing or equal. Use when setting up VERIFICATION_PROJECT_ID or the three model variables, or when the server refuses to start.
---

# Bootstrap on a new project

Source: requirements.md Req 24.32, 24.33, 24.35, 24.41.

## Prerequisite
The Python package `capme_verification` must be installed in the interpreter named in the Power's `mcp.json` (`.venv/bin/python -m capme_verification`). In the CAPME repo it lives in `src/capme_verification/`. TODO(verify): how Kiro resolves the relative command path for a Power. If it does not resolve, edit `mcp.json` to use an absolute path to your venv's Python.

## Environment variables (names only)
Set these in the environment Kiro starts from. Never write values into files or logs.

| Variable | Needed | Meaning |
|---|---|---|
| `VERIFICATION_PROJECT_ID` | **required** | Namespaces every log event and trace, so projects do not mix (Req 24.41) |
| `VERIFICATION_BUILDER_MODEL` | **required** | Declared model for the Builder and Vanilla_Baseline_Agent |
| `VERIFICATION_VERIFIER_MODEL` | **required** | Declared model for the Verifier_Compiler |
| `VERIFICATION_ARBITER_MODEL` | **required** | Declared model for the Arbiter_Agent |
| `VERIFICATION_LOG_PATH` | optional | Defaults to `verification/log/verification_log.jsonl` when unset |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST` | optional | If unset, `submit_langfuse_trace` returns null and the pipeline continues |

## Failure behaviour
- If `VERIFICATION_PROJECT_ID` is unset or empty, the server refuses to start and reports the missing variable (Req 24.33).
- If any of the three model variables is unset, or any two of the three are equal, the server refuses to start and says which condition failed (Req 24.35). Use three different models.
- The variables record the declared model only. Kiro does not tell the server which model actually ran, so make sure each Agent_Step uses the model you declared.

## Check
After setup, confirm the server starts and lists nine tools. If it does not start, read the error: it names the variable.
