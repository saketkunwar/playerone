# Review: 19.4 Work_Verifier fixes + `_with_known_call`

Verdict: APPROVED. No blockers. I read the code and the coders' recorded results; I did not re-run suites.

## Evidence used
- Spec slice 19.4 (Req 11.1-11.8). Triage `triage.md` (Builder-reported: 21 passed in the two Work_Verifier unit files, vanilla suite 107/107 incl. real systemd OOM test, `mypy --strict src/capme/agent/work` clean).
- `src/capme/agent/work/diff.py`, `checks.py`, `tests/unit/python/test_work_verifier_defects_unit.py`.
- `src/capme/agent/orchestrator.py` (`observe`, `handle_permission_request`, `_with_known_call`, `TurnGuard`, `end_turn`), `gateway._stop_child`, `tests/unit/python/test_orchestrator_known_call_unit.py`, docs/kiro-workflow.md W3C.3 (recorded: 39 passed across four files).

## (a) 19.4 Work_Verifier
- Clean tracked file modified: snapshot now lists paths differing from HEAD (`git diff --name-only HEAD`), and a path absent from a snapshot is baselined to its blob in that snapshot's HEAD (`_head_content`). A file dirty before and reverted to HEAD during the turn is correctly MODIFIED. Req 11.1 met.
- Deletions: `Snapshot.deleted` records tracked-but-missing paths; absent on both sides gives no change (tested: deleted before turn is not re-reported).
- Commit during the turn: when HEAD changes, `git diff before.head after.head` adds candidate paths and each side falls back to its own HEAD. Untracked-then-committed-unchanged yields equal identities, so no change. Root below the toplevel is handled with `--relative` and cwd-relative `ls-tree`. Tests cover each case.
- TIMEOUT output: `run_check` drains pipes into tail-trimmed buffers, waits with `asyncio.wait(timeout)`, kills the process group, and gives readers 5 s. Output written before the kill is kept (Req 11.5, 11.8). Tail is 1 MiB; buffers are bounded at about 2 MiB.
- -9 / 137: `OUT_OF_MEMORY` only when `capped` is true (`capped and code in _SIGKILL_CODES`). Uncapped stays FAILED. Tests: sigkill under a fake exec-ing `systemd-run` is OOM; the same uncapped is FAILED; ordinary exit 5 under the cap stays FAILED. Meaningful regression tests.
- Documented limitation (accepted, not a blocker): under the cap, any SIGKILL is labelled OUT_OF_MEMORY, even if not from the cgroup OOM killer.

## (b) `_with_known_call` (fail-closed review)
- Cache is `TurnGuard.tool_calls`, created per turn on the session's own runtime and set to None in `end_turn`/abandon. It is not shared across sessions, processes or turns, so no cross-session leakage.
- Missing guard, non-mapping tool call, non-string id, or an id with no earlier event: returns the request unchanged, so `build_action` gives OTHER at HIGH_CRITICAL (the same as the request alone). A cached entry for a different id is never used (keyed by exact id).
- Merge fills a field only when the request value `is None`, so request fields win (title, kind, rawInput, locations). Empty-but-present request values are kept as-is (still not lowered). Merge cannot make an action riskier-than-request-alone to be safer except by supplying the agent's own earlier description, which is the intended fix.
- Child stop: `_stop_child` ends in `forget_session`, which clears the bridge state; the guard cache itself is dropped when the turn ends (all turn-end paths, including crash and cancel, run `_end_guard`/`_abandon_guard`). A child restart cannot continue the same guard, so a reused toolCallId cannot pick up stale entries.
- Any exception in the merge path reaches the `except Exception` and answers `reject_once`.

## Non-blocking observations
- Tests for `_with_known_call` do not cover: a cached entry under a different id with a non-empty cache, a request-supplied `kind` winning over a cached one, or the cache being dropped at turn end. Behavior is correct by reading; adding these would harden the write-up.
- Triage says 19 new tests; the file has 17 named test functions. Count only, no behavior.
- Not measured in this review or recorded: the 19.2 locked harness and the wider Python suite after these changes (triage says NOT YET MEASURED). Not blocking for the diff, but the closing run should cover them.
- Highlight for the write-up (user request): all 5 vanilla defects were real and missed by the locked 19.2 harness; the real-Kiro test also exposed that FakeBackend pre-filled `kind`/`rawInput` and hid the OTHER/HIGH_CRITICAL permission bug.
