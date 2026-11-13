"""Record the Wave 3 hardened false negatives through the Verification_MCP tool function.

Goes through ``pipeline.record_hardened_false_negative`` (the code behind the MCP tool
``record_hardened_false_negative``), never a raw write to the log. Safe to run twice: a repeat
is refused as DUPLICATE_DEFECT. The orchestrator defect (task 22.1, Tier 1, no gate) is not
recorded: it does not meet Req 24.7. Run from the repository root.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from capme_verification import pipeline
from capme_verification.config import load_settings

SPEC = "capme-agent-frontend"
TASK, TITLE = "19.2", "(b) Implement the Work_Verifier"
FIX = f"{SPEC}/19.4"
V = "verification/vanilla/capme-agent-frontend/19.2/test_work_verifier_vanilla.py::"

DEFECTS: list[tuple[str, str, str]] = [
    ("11.1", "Modified clean tracked file reported ADDED (snapshot listed only dirty files)",
     "test_git_diff_modifying_clean_tracked_file_is_modified"),
    ("11.1", "Deleted clean tracked file not reported",
     "test_git_diff_deleting_clean_tracked_file_is_reported"),
    ("11.1", "File committed during the turn missed (clean after the commit)",
     "test_git_diff_after_commit_still_reports_new_file"),
    ("11.5", "On timeout, output written before the kill was discarded (also violates 11.8)",
     "test_timeout_keeps_output_produced_before_kill"),
    ("11.8", "Memory-capped run killed by SIGKILL (-9) not reported OUT_OF_MEMORY",
     "test_capped_run_over_memory_is_out_of_memory"),
]


def main() -> int:
    env = {"VERIFICATION_BUILDER_MODEL": "builder", "VERIFICATION_VERIFIER_MODEL": "verifier",
           "VERIFICATION_ARBITER_MODEL": "arbiter", "VERIFICATION_PROJECT_ID": "capme", **os.environ}
    settings = load_settings(env)
    root = Path.cwd()
    status = 0
    for criterion, summary, test in DEFECTS:
        res = pipeline.record_hardened_false_negative(
            settings, root, spec=SPEC, task_id=TASK, task_title=TITLE,
            violated_criterion=criterion, defect_summary=summary, finder="vanilla",
            finder_ref=V + test, fixing_task_id=FIX)
        print(criterion, test, "->", res)
        status |= hasattr(res, "code") and res.code != "DUPLICATE_DEFECT"
    return status


if __name__ == "__main__":
    sys.exit(main())
