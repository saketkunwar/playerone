# verification/

Hardened SDD verification infrastructure for CAPME.

## Structure

```
verification/
  log/
    verification_log.jsonl        # append-only log; one JSON object per task × oracle event
    summary_report.md             # generated after all tasks complete (do not edit manually)
  harness/
    qualitative_oracles.py        # locked Allen / Rectangle Algebra oracle module (Stage 5.6 from blueprint)
    allen_consistency.py          # Stage 0 pre-code contradiction checker (Section 5.7)
    metamorphic_patterns.py       # six MR class templates (Section 4.3)
  scripts/
    verify_wave.sh                # pre-verification gatekeeper (Section 10.1)
    diff_mutate.py                # diff-scoped AST mutation gate (Section 10.2)
    log_event.py                  # CLI helper: append a verification event to verification_log.jsonl
    generate_report.py            # reads verification_log.jsonl, writes summary_report.md
  tier_registry.json              # blast-radius tier assignments for every tasks.md task ID
```

## How it works in the pipeline

Every spec task is tagged Tier 0 / 1 / 2 in `tier_registry.json`.

After each task is completed by the Builder agent:
1. `verify_wave.sh` runs the locked harness against the diff.
2. `diff_mutate.py` scores mutation kill rate (Tier 2 must reach ≥ 85%).
3. `log_event.py` appends a structured event to `verification_log.jsonl`.
4. The Arbiter wakes if the Builder fails 3 consecutive times.

At the end of all tasks, `generate_report.py` produces `summary_report.md`
— a full accounting of what the hardened pipeline caught, per oracle type,
per tier, per task.

## Log schema

See `log/verification_log.jsonl` for the schema comment header.
Each line is one event; events are appended, never mutated.
