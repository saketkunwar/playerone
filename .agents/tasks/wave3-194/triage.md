# Task 19.4 Part 2 triage

Written by the Builder (capme-builder, step p2-triage-fix of wf_49690fc540674dd7), sent by message and saved by the orchestrator because the Builder may not write outside src/ and tests/unit/.

All 5 vanilla failures are REAL defects in src/capme/agent/work/. None is a misread of the spec. The 19.2 locked harness passed because it never exercised these paths (hardened-vs-vanilla cases for the write-up).

## 1. test_git_diff_modifying_clean_tracked_file_is_modified
- Verdict: real defect. Req 11.1 (snapshot = HEAD + dirty files; Work_Diff computed against it).
- Cause: git snapshot listed only dirty files, so a clean tracked file that changed was reported ADDED with a diff from /dev/null.
- Fix (diff.py): a path absent from the snapshot is baselined to its blob in the snapshot's HEAD (_head_content). Snapshot now lists tracked paths differing from HEAD (git diff --name-only HEAD) instead of ls-files --modified, which also covers staged-new files. Removed the old "DELETED but still exists -> MODIFIED" patch.
- Tests: test_modifying_clean_tracked_file_is_modified_with_head_diff, test_staged_new_file_unchanged_during_turn_is_not_reported, test_binary_clean_file_modified_is_reported_without_text_diff, test_project_root_below_the_git_toplevel_uses_root_relative_paths

## 2. test_git_diff_deleting_clean_tracked_file_is_reported
- Verdict: real defect. Req 11.1.
- Cause: a deleted tracked file had no identity on either side, so nothing was reported.
- Fix (diff.py): new Snapshot.deleted field (default empty) records tracked paths missing from the work tree; such a path counts as absent.
- Tests: test_deleting_clean_tracked_file_is_deleted, test_staged_deletion_is_reported, test_file_deleted_before_the_turn_is_not_reported_again

## 3. test_git_diff_after_commit_still_reports_new_file
- Verdict: real defect. Req 11.1 (HEAD is snapshotted so work across a commit is still measured).
- Cause: after a commit the new file is clean, so the dirty-only "after" listing missed it.
- Fix (diff.py): when HEAD changed, candidate paths also include git diff --name-only before.head after.head; each side falls back to the blob in its own HEAD.
- Tests: test_new_file_committed_during_turn_is_added, test_clean_file_modified_and_committed_in_turn, test_tracked_file_deleted_and_committed_in_turn, test_untracked_file_committed_unchanged_is_not_a_change

## 4. test_timeout_keeps_output_produced_before_kill
- Verdict: real defect. Req 11.5 (last 1 MiB of stdout/stderr stored for a Check_Run; no exception for TIMEOUT) and 11.8.
- Cause: wait_for(proc.communicate()) cancels communicate on timeout and discards buffered output.
- Fix (checks.py): run_check drains stdout/stderr into tail-trimmed buffers (_drain), waits with asyncio.wait(timeout), kills the process group on timeout, then gives readers up to 5 s to finish. Also bounds memory to about 2 MiB per stream.
- Tests: test_timeout_keeps_stdout_and_stderr_written_before_kill, test_output_tail_is_capped_at_one_mib

## 5. test_capped_run_over_memory_is_out_of_memory
- Verdict: real defect. Req 11.8.
- Cause: asyncio reports a SIGKILLed child as -9; code only checked 137 (the shell-wrapper form).
- Fix (checks.py): -9 and 137 give OUT_OF_MEMORY only when the run was under the memory cap (capped). Uncapped, they stay FAILED.
- Tests: test_sigkill_under_the_cap_is_out_of_memory, test_shell_reported_137_under_the_cap_is_out_of_memory, test_sigkill_without_the_cap_is_failed_not_out_of_memory, test_ordinary_failure_under_the_cap_stays_failed

## Files changed
src/capme/agent/work/diff.py, src/capme/agent/work/checks.py, tests/unit/python/test_work_verifier_defects_unit.py (new, 19 tests).

## Results (Builder-reported)
New file + existing test_work_verifier_impl_unit.py = 21 passed. Vanilla suite 107/107 (was 102/107), including the real systemd memory-cap OOM test. mypy --strict src/capme/agent/work clean. NOT YET MEASURED at this step: the 19.2 locked harness and the wider Python suite.

## Limitation
Under the cap, any SIGKILL (-9/137) is labelled OUT_OF_MEMORY, including kills not from the cgroup OOM killer; the scope is gone after exit, so memory.events cannot confirm.

Not touched: vanilla suite, locked harness, verification/, .kiro/. Nothing committed.
