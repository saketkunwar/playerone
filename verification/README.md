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

## Several specs (v2 state files)

The pipeline handles every `.kiro/specs/<spec>/tasks.md`. A task is `(spec, task_id)`.

- `tier_registry.json` v2: `{"version": 2, "specs": {"<spec>": {"tasks_md_sha256", "tasks"}}}`. Sync all specs with `python -m capme_verification.tiers sync`, one with `sync .kiro/specs/<spec>/tasks.md`.
- `gate_status.json` v2 and `harness_hashes.json` v2 are keyed `"<spec>/<task_id>"`.
- The first run after the change rewrites v1 files to v2 (`capme-engine/<id>`) and keeps the original as `<file>.v1.bak`. By hand: `python -m capme_verification.specs migrate`.
- Harness directories: engine tasks keep `tests/properties/<lang>/<task_id>/`. Other specs use `tests/properties/<lang>/<spec>/<task_id>/`. State, run logs, snapshot refs and `verification/vanilla/` follow the same rule.
- The hooks take the spec from the payload (`spec`, or the `.kiro/specs/<spec>/tasks.md` path). With neither, the spec is `capme-engine`.
- Slices: `python3 scripts/spec_slice.py <id> --spec <spec>`; files go to `.kiro/spec-slices/<spec>/<id>.md` (engine slices stay in `.kiro/spec-slices/`).
