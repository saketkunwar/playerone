# Wave 3 part 2: tasks 19 and 20, then handoff to part 3 (tasks 21, 22, 23)

Repo /home/saket/playerone, branch main, spec capme-agent-frontend. Keep under 50 counted nodes (aim ~25). Do NOT start Wave 4/5.

Part 1 outcomes (put in the preflight prompt): 18.1 done (kiro policy facts settled; the unanswered-permission timeout is only a lower bound of 650 s; changes staged, gpg commit failed, not bypassed). 18.2 to 18.6 gates PASSED and ticked. 18.4 vanilla suite exists. 18.7 NOT ticked: verification/vanilla/capme-agent-frontend/18.6/ does not exist (capme_step.py vanilla only returns a skip; the vanilla suite must be written by a separate vanilla agent step), so parent 18 is not ticked. Tier registry sync gave no change.

Steps:
1. preflight (wf-coder, low): gate_status.json has no ARBITRATING capme-agent-frontend task; `free -h` available >= 4 GiB; git status; spec slicer works.
2. For each Tier 2 (b) task, in order 19.2, 20.2: an include of /home/saket/playerone/.kiro/workflows/capme-tier2-feature.workflow.json with inputs task_id=<id>, spec=capme-agent-frontend, task_ref=capme-agent-frontend/<id>, language=python (confirmed: none of the tasks is TypeScript or Kotlin), component:
   - 19.2: "Work_Verifier A8; locked-tests task 19.1; Properties A13, A14; vanilla task 19.3; files agent/work/diff.py, agent/work/checks.py"
   - 20.2: "Ungated detection A7; locked-tests task 20.1; Properties A12, A32; vanilla task 20.3; file agent/ungated.py"
   After each include: a wf-coder deterministic-rerun step (if .kiro/workflow-output/capme-agent-frontend/<id>/gate.json status is not PASSED, run `capme_step.py pre` then `post` for the task, each under `systemd-run --user --scope -q -p MemoryMax=4G -p MemorySwapMax=0`, do not interrupt), then a wf-coder close step: check verification/vanilla/capme-agent-frontend/<id>/ exists and the suite ran; tick in tasks.md only the (a), (b), (c) subtasks and the parent (19 / 20) whose gates PASSED and whose vanilla dir exists; never edit requirements.md, design.md, hooks or mcp.json; run `python -m capme_verification.tiers sync` (from src/ with .venv/bin/python) and confirm only intended capme-agent-frontend entries changed and capme-engine is unchanged.
3. Final step: wf-planner handoff (like the one that produced this plan) that queues part 3 = tasks 21, 22, 23 (prompt saved at /home/saket/playerone/.kiro/workflow-output/wave3/part3.md), using update_workflow replace_remaining. If the handoff is rejected for the node cap, the orchestrator aborts and relaunches a fresh run for the remaining tasks.

Part 3 (queued by that handoff): see part3.md.

Briefs for every agent (include verbatim in every Builder/coder/planner prompt):
- "One heavy job at a time, no parallel test runs, unload tev1 after classifier tests."
- Barrier: Builder writes only src/ and tests/unit/ (never the locked-harness directory, verification/, .kiro/); Verifier only the locked-harness directory; Vanilla only verification/vanilla/.
- Secrets: environment variable names only, never values.
- Verifier harness defects (Hypothesis FailedHealthCheck, missing fixtures) are repaired by the orchestrator relaunching agent://capme-verifier-compiler or agent://capme-arbiter (modelId claude-opus-5.5); vanilla async tests need the asyncio marker; the vanilla agent must not be told to read gate_status.json.
- Never read requirements.md, design.md, tasks.md whole; use `python3 scripts/spec_slice.py --spec capme-agent-frontend <id>`.
