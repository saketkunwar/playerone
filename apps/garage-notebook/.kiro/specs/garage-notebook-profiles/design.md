# Garage Lab Notebook: Profiles, Engine Reasoning and Audit UI - Design

## Flow

```
narration -> parse (profile) -> spans (stable keys, intervals, cited clause)
          -> domain checks (profile)           multiple changes, ambiguity, fit rules
          -> CSP (spans, claims, topology, matrix, spoken projection)
          -> engine: validate_csp -> enrich_conflicts (Allen) -> belnap.dominant -> verified_cue
          -> store run + event in one transaction
```

Details of which engine parts are used and why others are not: `docs/engine-usage.md`.

## Profiles

A profile is JSON checked by pydantic (`extra="forbid"`). It is not a CSP type. Patterns are regular expressions and are checked on load (length, nested quantifiers, repeated alternation, compile, required groups). Built-in profiles ship in code and are read-only. Yours live in `data/profiles/`. A profile has a version and a content hash, and each stored run records the hash it used. See `docs/profiles.md`.

## Spans and the engine

- `entity_key` is the part or variable ("R1", "voltage_v"), the same in every run.
- A parameter's interval is open until something changes it. A measurement lasts one millisecond.
- A later run carries a copy of each touched key's latest earlier span (`ctx:` id), closed at the new run's time, and a stated old value becomes a `prior` span. The engine then pairs them.
- Runs are placed strictly after each other in whole milliseconds.

## Storage

Migration 2 adds `profile_id` and `profile_hash` to runs and clarifications, changes the primary key to (user, profile, run), and adds `rejections`. Migration 3 adds the `events` hash chain. Runs stored earlier are backfilled into the log and marked.

## Audit UI

Plain Python HTML with escaping by construction (`notebook/web/markup.py`: a value is escaped unless it is `Markup`). Sessions are signed cookies derived from the token. CSRF values derive from the session. No scripts, strict headers. See `docs/audit-ui.md`.

## Android

The renderer draws the server's view documents using only generic shapes (metrics, timeline, table, graph). A test checks that every component in the server's templates is one the renderer draws, and that the data keys agree.

## Advisor seam

`notebook/advisor.py` defines `Advisor` and a `NullAdvisor`. Advice becomes an unverified claim. In Belnap's logic that value is the bottom, so it cannot change the verdict. `apply_advice` refuses advice that would remove a claim or clear a conflict.
