# Review (pass 2): task 22.1 Step B wiring

Verdict: APPROVED. No blockers remain.

Evidence: I re-read the paths touched by the two pass-1 fixes and the current source. The builder's recorded test output was not available under .agents/ or .kiro/workflow-output/wave3 (only plan parts). I did not re-run suites. Test results are therefore NOT VERIFIED by me; I checked that the tests named below exist.

## Pass-1 findings: resolved
1. Request-id reuse after child restart. `PermissionBridge.forget_session` (permission.py:655-666) supersedes open entries without an answer and drops the session's `_done` and `_by_proposal` entries. `AgentGateway._stop_child` calls `orch.cancel_request(..., process_alive=False)` and then `orch.forget_session` (orchestrator.py:533), so a reused id is a new request. Test: `test_request_id_reused_by_a_new_child_after_suspend_resume_gets_a_new_proposal`.
2. ASK downgrade fail-open. `_ensure_policy` (kiro/backend.py:496-519) now raises AGENT_MODE_UNAVAILABLE when the mode is not advertised or `_apply_mode` fails, and sets `applied_policy = None` only after success, so the next turn retries. Tests in `test_kiro_policy_reapply_unit.py` (downgrade, unadvertised mode, set_mode failure retried).

## Other checks (unchanged from pass 1, still hold)
- Fail-closed policy, no auto-approve, Hard_Stop, proposal binding before execution, answer-once, cancel and crash paths: no new issue found.
- Req 25.1: autonomy fields sit behind the existing `require_desktop` Project patch route.
- Budget checks run in `prompt()` and `_prepare_turn` for every backend, Kiro and Direct included; usage is fed at turn end. Muse and Presenter are not in the gateway yet (Presenter is task 24), so no wiring is expected here.
- Locked harness: the diff does not edit 13.2, 18.3, 18.6, 19.2, 20.2 or 21.2. The `verification/` changes are gate and tier-sync artefacts from earlier steps, not from Step B code; I did not attribute each line.
