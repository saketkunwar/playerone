# Task 23.1 coder notes (nothing committed; 23.1 not ticked; tiers sync not run)

## Changes (verification-layer, design V-6: flag for review)
- `src/capme_verification/log/schema.py`: oracle_type and outcome value `HARDENED_FALSE_NEGATIVE`; `HardenedFalseNegativeEvent` (extra fields spec, violated_criterion, defect_summary (one line), finder vanilla|live_test|later_task, finder_ref, fixing_task_id; tier fixed to 2; task_id must belong to spec; task_id uses the existing ref form). Other events unchanged; the new fields are rejected on them.
- `src/capme_verification/pipeline.py` `record_hardened_false_negative` and MCP tool of the same name in `server.py`. Refuses unless gate_status.json has the task PASSED (GATE_NOT_PASSED), refuses a repeat of (task, criterion, finder_ref) (DUPLICATE_DEFECT), else appends through the existing writer (redaction, flock, id index).
- `src/capme_verification/report/` (new): `generate_showcase_report(log_path, out_path)`, `python -m capme_verification.report`. The engine generator (task 34) did not exist, so this is PARTIAL: per-Tier-2-task tables (bugs caught, false positives and the new "hardened false negatives" row filled from the log, other cells n/a), one section per event, Limitations. Task 34.2 must extend it, not replace the row/sections.
- `scripts/backfill_wave3_hardened_false_negatives.py`: calls the pipeline function (same code as the tool).
- Tests: `tests/unit/python/test_hardened_false_negative.py` (26: schema, tool, MCP registration, old-log compatibility, row/sections, determinism); `test_hook_server.py` tool-set assertion updated to include the new tool.

## Backfill
5 events appended to verification/log/verification_log.jsonl (902 -> 907 lines; git numstat 5 added, 0 removed). All task capme-agent-frontend/19.2, finder vanilla, fixed by capme-agent-frontend/19.4: 11.1 x3, 11.5 (summary also names 11.8), 11.8. Second script run: DUPLICATE_DEFECT, log still 5 HFN events. The ids file was updated by the writer.

## Orchestrator defect (6th): NOT recorded
Req 24.7 triggers on a defect in a task's code after THAT task's Tier 2 gate is PASSED. orchestrator.py is task 22.1 (Tier 1; no gate, absent from gate_status.json). The faulty code was the orchestrator building Agent_Action from the request alone; task 18.6's builder in permission.py (Tier 2, PASSED) was not the faulty code, so attributing it to 18.6 would misstate where the defect was. Recording it under 22.1 would put a Tier 1 task in a Tier 2 row, and the tool refuses it. It stays documented in docs/kiro-workflow.md (finder live_test). If the user wants it counted, the requirement needs a decision (e.g. allow Tier 1 tasks, or attribute to 18.6/18.7), not a workaround.

## Verification run
- `free -h` first: available 8.2 GiB (9.5 GiB later). All heavy runs under `systemd-run --user --scope -q -p MemoryMax=4G -p MemorySwapMax=0`, one at a time.
- `mypy --strict src/capme src/capme_verification`: no issues in 147 source files.
- New test file: 26 passed.
- All 19 test files that import capme_verification (from tests/unit/python, `-m "not tev1"`): 314 passed, 2 skipped, 1 failed: `test_mutation_report.py::test_budget_expiry_kills_the_whole_process_group` (process-group kill timing). Rerun alone: passed. Cause of the one-off failure NOT YET MEASURED; the test does not touch changed code. A first attempt with a broad `-k` selection over all of tests/unit/python timed out at 120 s and was not used.
- Report generated twice (`python -m capme_verification.report`), `cmp`: identical. The 19.2 table shows `hardened false negatives | n/a | 5`; 5 sections.
- Not touched: Gate_Status_File, locked harness, hooks, mcp.json, requirements.md, design.md. Full engine gate re-run: NOT YET MEASURED. Mutation run on the new code: NOT YET MEASURED.

## Files for the orchestrator to commit
src/capme_verification/{log/schema.py,pipeline.py,server.py,report/}, scripts/backfill_wave3_hardened_false_negatives.py, tests/unit/python/{test_hardened_false_negative.py,test_hook_server.py}, verification/log/verification_log.jsonl and .ids. summary_report.md is git-ignored.
