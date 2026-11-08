---
name: read-the-showcase-report
description: How to generate and read the Showcase_Report that compares the hardened pipeline with a vanilla test suite. Use when asked to generate, interpret or quote summary_report.md, kill rates, bugs caught or the Limitations section.
---

# Read the Showcase_Report

Source: requirements.md Req 26.10 to 26.18.

## Generate
Call `generate_showcase_report(<Verification_Log path>)`. The default log is `verification/log/verification_log.jsonl`. The report is written to `verification/log/summary_report.md`. The file is generated, so do not edit it. Generating twice from the same inputs gives byte-identical output.

## What is in it
1. Executive summary and an aggregate table.
2. One table per Tier 2 task: `Metric | Vanilla SDD | Hardened Pipeline`, with rows for tests executed, PBT examples, line coverage, branch coverage, mutation kill rate, bugs caught, false negatives, false positives, execution time and cost.
3. Bugs caught, split by tier, `oracle_type`, `mr_class`, stage and requirement ID.
4. One section per caught bug, with a "Would vanilla have caught this?" column from `vanilla_shadow_missed`.
5. Every Arbiter dispute and its resolution. Waived tasks are listed.
6. A Limitations section.

## How to read it honestly
- `n/a` in a cost cell means neither Langfuse nor the log had a value. Do not fill it in.
- A null `vanilla_shadow_missed` means the question could not be answered, and the reason is in `notes`.
- Read the Limitations section first. It states the number of tasks compared, the model for each role, that the hardened arm combines a separate Verifier model with the Builder model while the vanilla arm uses the Builder model only, that token budgets were not enforced to be equal, and that results come from one project. Any quote of a result must keep these caveats.
- Never quote a number that is not in the report.
