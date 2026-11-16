# Shell-delete hard-stop fix: final report

Date: 2026-11-16. Nothing committed. `src/` and `tests/` not edited by this step.

## What changed
From `git status --short`, the shell-delete fix files are:
- `src/capme/agent/autonomy.py` (+390 lines, shell command analysis, per the Builder's notes)
- `src/capme/agent/permission.py` (+46 lines, earlier round)
- `tests/unit/python/test_shell_delete_hardstop_unit.py` (184 tests; 59 added in the last round)

Other modified files in the tree come from other wave 5 work and are not part of this fix (for example `projects.py`, `store.py`, `AppShell.tsx`, the verification state files). The Builder did not touch `AppShell.tsx`.

## Command forms covered
- Deleters: `rm`, `rm -r/-f`, `unlink`, `rmdir`, `shred`, `trash`, `trash-put`.
- Moves and finds: `mv` (including `-t`, `--target-directory=`, and a symlinked destination directory, now resolved with realpath), `find -delete`, `find -exec rm/mv`.
- Chaining and wrapping: `cd X && rm`, `;`, `&&`, `||`, `|`, `sh -c`, `eval`, `env`, `nohup`, `timeout`, `xargs`, `command`, `exec`, `time`, plus `nice`, `setsid`, `watch`, `busybox`, `stdbuf`, `ionice`, `chroot`, `flock`.
- Shell keywords (`{ } ! if then else elif fi for while until do done case esac select`) are skipped and the rest of the segment re-analysed.
- Bare shells (`sh`, `bash`, `-s`, no `-c`): see open points.

## Open points and the Builder's choices
- A bare shell asks only on a deleter word, a `<` or here-string redirect, or an unreadable, missing or over-64 KiB script. `echo hi | sh` and `bash good.sh` (readable, inside root) stay ALLOW. A readable script is read and judged as the command it contains.
- Unknown-wrapper fallback: a deleter word as a non-first word of an unrecognised command gives ASK. It skips harmless first words (`echo`, `grep`, `ls`, `cat`, `man`, `which`...), so `grep rm README.md` stays ALLOW.
- `git rm` and `git mv` now ASK through that fallback (the review listed them as out of scope).
- Out of scope, unchanged: `cp`, `ln`, `tee`, `rsync --delete`, `awk system()`, `sed -i`, `rsync --remove-source-files`, `install`, `git clean`.

## Policy_Profile generator result
Unchanged this round. An earlier round added the shell deny patterns for `rm`, `mv` and `unlink` on Critical_Scope paths and `../`.

## Review verdict
Source: `.agents/tasks/wave5/shell-delete-review.json` (written 08:29): **CHANGES_REQUESTED**, two findings:
1. `find <symlink>/ -delete` (trailing slash) is auto-allowed in YOLO/ROUTINE. GNU find follows the link and deletes outside the root. Fix asked: resolve start paths ending in `/`.
2. An expanded command word (`A=rm; $A file`, `${A:-rm} ...`, `$(echo rm) ...`) is auto-allowed. Fix asked: first word containing `$`, a backtick or `$(` gives ASK.

The Builder's notes list four different fixes (symlinked `mv`, compound keywords, bare shells, unknown wrappers). Those match an earlier review round. **The review JSON on disk (08:29) does not mention them, and the Builder's notes do not mention the two findings above.** I did not read `autonomy.py` or run probes (instructed not to edit src; not asked to re-probe). Whether the two findings above are fixed is **NOT YET MEASURED** here. Treat the verdict on disk as the latest and open unless a later review exists.

## Gate results
From the previous step: the 18.3 (attempt 2 to 3) and 18.6 (attempt 5 to 6) gates PASSED at 2026-11-16T04:25:51 and 04:26:01 UTC, with no failing oracles. 13.2 and 21.2 were not rerun (their harnesses import no changed module). 7.2 and 8.2 were not rerun, although `projects.py` and `store.py` are modified in the tree; if the shell-delete fix did not touch them, no rerun is needed.

## Final check results
Each run was alone, under `systemd-run` with MemoryMax=4G, with about 9.3 GiB available before. No exit 137. No tev1 tests.
- (a) `mypy --strict src/capme src/capme_verification`: **no issues in 177 source files**.
- (b) `pytest tests -m "not tev1" --ignore=...test_desk_approval_playwright.py`: **4 failed, 2148 passed, 2 skipped, 32 deselected** in 1259.84 s (20:59).
  Failures, all in `tests/unit/python/test_kiro_policy_facts.py` (marker `kiro`, live `kiro-cli acp`, uses credits; `-m "not tev1"` does not exclude it):
  - `test_generated_json_profile_is_listed_applied_and_allow_exclude_work`
  - `test_changed_profile_reread_on_reselect`
  - `test_effect_ask_rule`
  - `test_unanswered_permission_request_timeout`

  I reran the first one alone: it fails with `AssertionError: probe profiles were not deleted` (test_kiro_policy_facts.py:41). The probe output shows a leftover profile `capme-probe-0300c168d5c0-ask.json` in `~/.kiro/agents`, while the facts the test collected (allow, exclude, relative paths) look right. Likely cause: a leftover profile from an earlier killed run. This is a hypothesis, NOT YET MEASURED for the other three. I did not delete the leftover file. These failures are unrelated to the shell-delete code, which is a pure-Python decision function.
- (c) kiro-cli 3.3.0 is on PATH and runnable. `test_kiro_acp_facts.py::test_write_command_delete_and_fetch_each_ask_permission_and_a_reject_blocks_them -m kiro`: **1 passed** in 55 s. It checks that a delete is gated (kiro-cli 3.3.0 reports it as an `execute` with capability `shell`).
- The Playwright desk test and the tev1 tests were not run, as instructed.

## HARNESS DEFECT items
None found.

## Proposed replacement text for acp-spike.md Delete row open points
Not applicable: the fix is a behaviour change in the autonomy decision function, not a design change. The live test confirms the existing Delete row (kind `execute`, capability `shell` on 3.3.0).
