---
name: arbitrate-a-dispute
description: How the Arbiter resolves a task that failed the verification gate three times in a row, and how to call record_arbiter_resolution. Use for ARBITRATING tasks, SPEC_UPDATED, TEST_UPDATED, BOTH or WONTFIX decisions, and DISPUTE_RESOLUTION.md.
---

# Arbitrate a dispute

Source: requirements.md Req 24.9, 24.27 to 24.29.

## When
A Tier 2 task has its third consecutive FAILED result. Its status becomes ARBITRATING and stays so until `record_arbiter_resolution` accepts a resolution.

## Who and with what
The Arbiter is a separate Agent_Step using the Arbiter model. It reads the whole repository. It writes only under `tests/`, the spec's `design.md`, and `DISPUTE_RESOLUTION.md`. It never writes `src/` or `requirements.md`.

## Steps
1. Read the failure history, the harness, the requirements and the Builder's implementation.
2. Decide: is the spec wrong, the test wrong, both, or is the failure accepted?
3. Make only the changes that match your decision. Add a new `DISPUTE_RESOLUTION.md` entry.
4. Call `record_arbiter_resolution(task_id, resolution, rationale)` as the final action.

## Resolutions
| Resolution | Next status | Notes |
|---|---|---|
| SPEC_UPDATED | RERUN | failure count reset to 0 |
| TEST_UPDATED | RERUN | failure count reset. The stored harness hashes are replaced by the hashes of the files the Arbiter changed |
| BOTH | RERUN | failure count reset. Arbiter edits under `tests/properties/` are discarded. A new Verifier_Compiler step regenerates the harness from the updated `design.md`, then `lock_harness` runs again |
| WONTFIX | WAIVED | does not block later tasks. Listed as waived in the Showcase_Report |

## If the tool rejects
The tool checks that the files you changed match the resolution. Fix the mismatch and call it again. Do not edit `src/` to make it pass.
