# Review: task 23.1 (Req 24.7, 24.8), spec capme-agent-frontend

Evidence read: coder-notes.md, full diff, new files (report/render.py, report/__main__.py, backfill script), tasks.md and gate_status.json entries. Suites not re-run; recorded results accepted (26 new tests passed, mypy --strict clean, 314 passed in the related files, 1 flaky unrelated test that passed on rerun and does not touch changed code).

## verification-layer flag (design V-6)
src/capme_verification/ changed: log/schema.py, pipeline.py, server.py, and the new report/ package. This is flagged for the user's review as the design requires. The changes are additive: a new event class and literal values, one new pipeline function, one new MCP tool, one new renderer. Existing events and tools are unchanged. No LLM or network import appears in pipeline.py, server.py or report/.

## Checks
- Log integrity: `git diff --numstat` shows 5 added, 0 removed on verification_log.jsonl (902 to 907 lines). The 5 lines were appended through `pipeline.record_hardened_false_negative`, which uses the existing VerificationLogWriter (redaction, lock, id index). The .ids file changes match the 5 new event ids. The backfill script calls the pipeline function, not a raw write. The log is not hand edited.
- Req 24.7 fields: spec, task_id, violated criterion, one-line summary (newline rejected), finder (vanilla, live_test, later_task) with ref, fixing task id are all present. The trigger is enforced: the tool refuses unless gate_status.json has the task PASSED. 19.2 is PASSED there.
- No duplicates: 5 events, distinct (task, criterion, finder_ref). A repeat returns DUPLICATE_DEFECT. Each finder_ref names a test that exists in the 19.2 vanilla test file (checked, 5 of 5).
- Req 24.8: each Tier 2 table gets a "hardened false negatives" row and each event gets a section. Output uses only log bytes (no clock, sorted order), written atomically. The coder compared two runs with cmp: identical. Old lines parse through `parse_event` unchanged; lines that fail validation are counted, not rewritten.
- Honesty: cells the log cannot supply are `n/a`; Limitations says the generator is PARTIAL and engine task 34 is not implemented. No invented numbers. Mutation run and full gate re-run are marked NOT YET MEASURED.
- Scope: git diff shows no changes to the locked harness directory, gate_status.json, .kiro/ hooks or mcp.json, requirements.md or design.md. summary_report.md is git-ignored and was generated, not edited.

## Orchestrator defect (the 6th): task_id decision
The decision not to record it is correct under Req 24.7. The faulty code is in orchestrator.py, which belongs to task 22.1 (Tier 1, no gate, absent from gate_status.json). The trigger needs a defect "after that task's Tier 2 gate is PASSED". Recording it under 18.6 would misstate where the defect was, and under 22.1 the tool correctly refuses. It is documented in docs/kiro-workflow.md (finder live_test).

Not a blocker, but the user must decide: the user asked in message 5 to stress this error in the report. With this decision the Showcase_Report has 5 hardened false negatives and does not mention the orchestrator one. Options are to amend Req 24.7 to cover Tier 1 tasks, or to name it as a limitation. This needs a user decision and a spec change, not a workaround in this task.

## Non-blocking observations (no action required)
- The duplicate check reads the log before the writer takes its lock, so two concurrent identical calls could both pass. The tool is invoked serially in the workflow; not a reachable failure here.
- Mutation testing of the new code is NOT YET MEASURED.

## Verdict
APPROVED. No blockers.
