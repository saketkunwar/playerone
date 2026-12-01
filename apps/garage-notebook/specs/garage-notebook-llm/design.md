# Garage Lab Notebook: LLM-assisted parsing and recorded demos - Design

## Flow

```
narration -> rule parser -> (unparsed text) -> Muse proposal (cached) -> verifier -> build_entry
                                                        |                     |
                                                        +-- event log <-------+  (proposal, verdict, tokens, cost)
build_entry -> demo SQLite + hash-chained event log -> export-site (static pages) / AuditApi fixture
```

## Components

**Proposal schema (`notebook/llm/proposal.py`).** Pydantic model. An item is one of `change` (entity, variable, old, new), `measurement` (variable, value) or `choice` (entity, variable, old, new word). Each carries `quote` (a substring of the narration). Caps: items per run, quote length, total proposal size.

**Verifier (`notebook/llm/verify.py`).** Pure functions, no I/O. Checks the five conditions in requirement 2. Numbers use the rule parser's reader (`parse.py` word-number and unit handling), so there is one number grammar. Returns accepted items and, for each rejected item, a reason code.

**Gap finder.** Marks the character ranges of the narration the rule parser did not use (clauses with no change, measurement or note). Only those ranges go to the LLM, with the profile vocabulary.

**Provider wrapper (`notebook/llm/client.py`).** Wraps the engine's `MuseProvider` (`get_provider(settings)`). Timeout, one retry, calls-per-run and calls-per-session caps from an environment variable. Tokens and cost come from `Completion`. Cache key is model id, prompt version and a hash of the input. Cache files live under `notebook/llm/cache/` and are committed.

**Fallback in `build_entry`.** Off by default. When on, accepted items are turned into the same `Change`/`Measurement` values the rule parser produces, with the span id convention `run:N:kind:i`, so the validator, checkers, tracer and CSP builder see no difference. The event log marks which spans came from a proposal.

**Choice kind.** `Variable.kind` gains `choice` with `allowed` words. `Change` and `Measurement` values widen from float to float|str. Span `value` is already a string in the engine (schema gap 3), and `state.py` converts numbers with `_number`, so stored runs should need no migration. Task 2 checks `storage.py` for float columns first. If a migration is needed it backs up first.

**Eval (`notebook/eval/`).** `corpus/dev.jsonl` and `corpus/heldout.jsonl` hold narration, profile, earlier runs and the expected items. `heldout.sha256` is written when the set is frozen. `app.py eval [--llm]` reports the metrics in requirement 8 and returns non-zero on a gate failure.

**Demos.** `notebook/demos/joinery-mallet.txt` (24 runs) and `joinery-gada.txt` (20 runs). `EXPECTED` in `demo.py` is keyed by demo id, so two scenarios in one profile do not collide. Each demo id has its own SQLite file under `data/demos/`.

**Static export (`notebook/web/` plus `notebook/export_site.py`).** `pages.py` gains a site context (base path, read-only). With no context the output is byte-identical to today. The export renders the dashboard, runs, run detail with the engine validator's verdict, compare pairs, cause per metric, refused, event log and profile view under `/mallet` and `/gada`. It redacts `db_path`, drops forms and the header's logout, adds previous/next links, a phase list and the event-log head hash. `site/replay.js` steps the runs and plays `audio/<demo>/<run>.mp3` if it exists. `site/vercel.json` copies `SECURITY_HEADERS` with `script-src 'self'`.

**Demo 3 (`site/capme/`).** Vite, TS 5, React 18. A read-only `AuditApi` adapter over a fixture exported from the mallet database. Mapping:

| AuditApi | Source |
|---|---|
| `csp()`, `bytes()` | the stored CSP and its narration text |
| `index()` turns and ledger | one turn and one ledger entry per run |
| `checkRun()` | the engine validator's result for the run |
| Agent_Action and permission | the approved profile draft and its diff hash (Task 8) |
| `exportSession`, `deleteSession` | answered as not available in the replay |

`AuditPage.tsx`, `api.ts` and `target.ts` are vendored with the source commit recorded. A needed change to `AuditPage` is raised as a decision. A gap is shown on screen, not faked.

## Prompt rules

The prompt gives the narration gap text, the profile vocabulary (entities, variables, allowed choice words, units) and asks for JSON items with exact quotes. It never asks the model to decide conflicts or fit. The prompt has a version string. Changing it invalidates cached answers.

## Testing

- Fake provider for every path (success, timeout, error, bad JSON, cap hit).
- Hypothesis properties on the verifier: a fabricated quote, a changed number or an unknown entity is always rejected; an accepted item always yields a span the engine validator accepts.
- Snapshot test: LLM off output is byte-identical over every existing demo and fixture.
- Page snapshot tests: server pages unchanged; the export has no form, inline script or `/admin` link.
- vitest for `replay.js` stepping and the adapter; Playwright walks for the replay and for Demo 3.

## Risks

- The agent writes the held-out set and the demo narrations. That risks tuning to its own tests. Mitigation: freeze the held-out hash first, report dev and held-out separately, state the limit in the paper.
- The Muse developer model id and its behaviour are not yet known. NOT YET MEASURED until Task 5.
- Demo 3 depends on how well the notebook's data maps onto `AuditApi`. A gap is shown, not hidden.
