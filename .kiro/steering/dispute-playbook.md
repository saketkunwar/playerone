---
inclusion: manual
---

# Dispute playbook (Arbiter_Agent)

Source: requirements.md Req 24.27 to 24.29 and the Arbiter_Agent glossary entry. Include it with `#dispute-playbook` in chat.

The Arbiter_Agent runs after a Tier 2 task records its third consecutive FAILED result (status ARBITRATING).

## Scope
- May read the whole repository.
- May write only under `tests/`, the spec's `design.md`, and `DISPUTE_RESOLUTION.md`. Never `src/` or `requirements.md`.
- A new `DISPUTE_RESOLUTION.md` entry is required for every dispute.
- Finish by calling `record_arbiter_resolution` with `task_id`, the resolution, and the rationale.

## Resolutions
| Resolution | Meaning | Result after `record_arbiter_resolution` accepts it |
|---|---|---|
| SPEC_UPDATED | The spec was wrong or ambiguous; `design.md` was changed | status RERUN, failure count reset to 0 |
| TEST_UPDATED | The harness was wrong; harness files changed | status RERUN, failure count reset, stored hashes replaced with those of the changed harness files |
| BOTH | Spec and test were both wrong | status RERUN, failure count reset. Arbiter edits under `tests/properties/` are discarded. A new Verifier_Compiler step regenerates the harness from the updated `design.md`, then `lock_harness` runs again |
| WONTFIX | Accepted as is | status WAIVED. Does not block later tasks. Listed as waived in the Showcase_Report |

## Rules
- The tool checks that the files you changed match the resolution. A mismatch is rejected.
- For BOTH, keep your `design.md` change and your other `tests/` changes. Expect the `tests/properties/` changes to be dropped.
- The locked harness must end up derived only from the specification.
- Make no LLM calls from hooks or the MCP server.
