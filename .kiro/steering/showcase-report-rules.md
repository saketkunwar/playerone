---
inclusion: auto
name: showcase-report-rules
description: Rules for the CAPME Showcase_Report, the generated verification report comparing hardened and vanilla results. Use when generating, reading, reviewing, or writing about the Showcase_Report, summary_report.md, vanilla versus hardened comparison, mutation kill rate tables, or its Limitations section.
---

# Showcase_Report rules

Source: requirements.md Req 26.11 to 26.18.

## Generation
- `generate_showcase_report` writes `verification/log/summary_report.md`. The file is generated and git-ignored. Do not edit it by hand.
- The report is built only from the Verification_Log and Langfuse cost data. If an Agent_Step has no Langfuse cost, use `token_cost_usd` from the log. If neither has a value, write `n/a` in the cost cell.
- Generating twice from the same inputs must produce byte-identical output (Req 26.18).

## Structure
1. An executive summary.
2. An aggregate table.
3. One table per Tier 2 task, with columns `Metric | Vanilla SDD | Hardened Pipeline` and rows: tests executed, PBT examples, line coverage, branch coverage, mutation kill rate, bugs caught, false negatives, false positives, execution time, cost.
4. A breakdown of bugs caught by tier, `oracle_type`, `mr_class`, stage and requirement ID.
5. One section per caught bug: shrunk counterexample, requirement mapping, stage, timing, and a "Would vanilla have caught this?" column derived from `vanilla_shadow_missed`.
6. Every Arbiter_Agent dispute with its resolution. WAIVED tasks are listed as waived.
7. A Limitations section.

## Limitations section must state
- The number of tasks compared.
- The declared model of each Model_Role.
- That the hardened arm combines a separate Verifier model with the Builder model, while the vanilla arm uses the Builder model only. The measured difference reflects both the method and model diversity.
- That token budgets were not enforced to be equal.
- That the results come from one project.

## Honesty
Never fill a cell with a number that is not in the log. Use `n/a` or null as the spec says.
