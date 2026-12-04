# Implementation Plan: Garage Lab Notebook (core)

Status checked 2026-11-27: 458 tests pass, `mypy --strict notebook` is clean (25 files), and `app.py demo` passes for the electronics, woodworking and generic profiles. The earlier list in this file (31 tests, 12 mypy errors, "NoneΩ" headlines, a `PYTHONPATH` failure) was out of date and is replaced.

### Phase 1: Domain Core

- [x] 1.1 Setup: Python package in `notebook/`, venv with Python 3.12, engine installed from `engine_ref`
- [x] 1.2 Parse and extract: narration to changes and measurements, mapped to ProvenanceSpans. Rules now come from the profile (see `garage-notebook-profiles`). Spoken number words are converted.
- [x] 1.3 Deterministic checkers: (a) measurement fit against the previous run, (b) two changes in one run, (c) ambiguous comparison
- [x] 1.4 Causal tracer: ranks improvements by gain, names a single cause only when the best run has the largest gain alone with one change, otherwise reports "not isolated". Runs the engine flagged as contradictory are set aside and named.
- [x] 1.5 Tracer picks a single cause or says it cannot (was open). Confidence is `0.9 / candidates`, documented as the notebook's own number.

### Phase 2: CSP Generation

- [x] 2.1 CSP builder: provenance_ledger, audit_claims, visual_topology, comparative_matrix, glossary, epistemic_summary, spoken_projection
- [x] 2.2 Validation: every CSP passes the engine validator, which splices each span's cited words
- [x] 2.3 Spoken headlines are correct for any profile and meet the engine's 12-word minimum (was open)

### Phase 3: Engine reasoning (the showcase)

- [x] 3.1 Stable entity keys, real valid intervals, spans cite the clause that said them
- [x] 3.2 Allen conflicts: the engine finds contradictions between runs (`enrich_conflicts`)
- [x] 3.3 Belnap values per node and the dominant derivation (`belnap.dominant`)
- [x] 3.4 Earcon from the engine's rule (`verified_cue`)
- [x] 3.5 Glance selection for the spoken follow-up (`glance_select`)
- [x] 3.6 Timeline and diff as engine view documents, checked by `validate_view_spec`
- [x] 3.7 Multi-run comparative matrix
- [ ] 3.8 Claim confidence from `derive`: NOT DONE. It needs a span-entailment classifier (Jev). See `docs/engine-usage.md`.

### Phase 4: Seeded Demo

- [x] 4.1 Seed narrations live in `notebook/demo_narrations.txt` (electronics) and `notebook/demos/` (others)
- [x] 4.2 The demo checks its own output per profile and exits 1 on a mismatch
- [x] 4.3 `python app.py demo` runs without `PYTHONPATH`. (`python notebook/demo.py` still needs it; use `python -m notebook.demo`.)

### Phase 5: Quality and Documentation

- [x] 5.1 pytest: 458 passed
- [x] 5.2 mypy --strict: clean
- [x] 5.3 Documentation: `docs/engine-usage.md`, `docs/schema-gap.md`, `docs/profiles.md`, `docs/audit-ui.md`
