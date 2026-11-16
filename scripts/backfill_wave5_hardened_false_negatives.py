"""Record the Wave 5 hardened false negatives through the Verification_MCP tool function.

Goes through ``pipeline.record_hardened_false_negative`` (the code behind the MCP tool
``record_hardened_false_negative``), never a raw write to the log. Safe to run twice: a repeat
is refused as DUPLICATE_DEFECT. Each case is a Tier 2 task whose gate PASSED while the task was
incomplete or wrong; all were found by the Wave 5 checkpoint (task 33) and fixed in the
follow-up run under the same task id. See docs/kiro-workflow.md, "Agent-frontend Wave 5".
Run from the repository root.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from capme_verification import pipeline
from capme_verification.config import load_settings

SPEC = "capme-agent-frontend"
REF = ".agents/tasks/wave5/checkpoint.md (task 33 checkpoint)"

# (task_id, task title, criterion, summary)
DEFECTS: list[tuple[str, str, str, str]] = [
    ("30.2", "(b) Implement hydration routes, export and verify", "17.2",
     "Hydration routes to render stored CSPs and Agent_Turns from stored data were not built"),
    ("30.2", "(b) Implement hydration routes, export and verify", "17.4",
     "Desktop audit navigation (ledger entry to CSP, claim, span, snapshot, Agent_Action) not built"),
    ("30.2", "(b) Implement hydration routes, export and verify", "17.5",
     "No CLI or REST route exported an Agent_Session from L3; only export_session(dict) used by tests"),
    ("30.2", "(b) Implement hydration routes, export and verify", "17.7",
     "Record deletion with removal of no-longer-cited snapshots not built"),
    ("31.2", "(b) Implement the Spec_Inspector", "21.6",
     "Spec_Inspector project-home panel on the desk not built (CLI only)"),
    ("31.2", "(b) Implement the Spec_Inspector", "21.3",
     "Verdict counted 91 ticked Tier 2 parent/(a)/(c) tasks as missing a gate entry although gates "
     "are keyed on the (b) task (arguable: matched the literal 21.3 wording)"),
]


def main() -> int:
    env = {"VERIFICATION_BUILDER_MODEL": "builder", "VERIFICATION_VERIFIER_MODEL": "verifier",
           "VERIFICATION_ARBITER_MODEL": "arbiter", "VERIFICATION_PROJECT_ID": "capme", **os.environ}
    settings = load_settings(env)
    root = Path.cwd()
    status = 0
    for task, title, criterion, summary in DEFECTS:
        res = pipeline.record_hardened_false_negative(
            settings, root, spec=SPEC, task_id=task, task_title=title,
            violated_criterion=criterion, defect_summary=summary, finder="later_task",
            finder_ref=REF, fixing_task_id=f"{SPEC}/{task}")
        print(task, criterion, "->", res)
        status |= hasattr(res, "code") and res.code != "DUPLICATE_DEFECT"
    return status


if __name__ == "__main__":
    sys.exit(main())
