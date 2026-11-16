# Shell-delete hard-stop review

## Evidence
- `tests/unit/python/test_shell_delete_hardstop_unit.py`: 184 passed (re-run, 4 GiB cap, 9.9 GiB available). Test classes for both kiro-cli shapes, hard-stop paths, path resolution and fail-safe are present. No tev1 tests run.
- Probe: ~120 bypass forms run through `build_action` + `decide` in YOLO and ROUTINE against a tmp world with a symlink `evil -> ../other`. Most forms (quotes, globs, `$VAR` operands, `sh -c`, subshell, backticks, xargs, `/bin/rm`, `command rm`, `\rm`, `..`, `cd X && rm`, heredocs, sudo, eval) were DENY or ASK. Two real bypasses remain.

## Blockers

1. `find <symlink-to-outside>/ -delete` is auto-allowed (YOLO). Probe: `find evil/ -delete` -> ALLOW (`evil` is a symlink to a directory outside the root). In autonomy.py the find path (`_find_effects`, ~line 435) does not resolve a start path that ends in `/` through the symlink. I confirmed with GNU find on this machine: `find evil/ -delete` traverses the link and deleted `other/v.txt` outside the project (it then failed only on the final rmdir). Consequence: a file delete outside the Project_Root with no prompt in YOLO and ROUTINE. Fix: for find start points (and any operand with a trailing slash) resolve the symlink target when the operand ends in `/`, and treat the resolved directory as the deleted/moved path. `find evil -delete` (no slash) only removes the link, so it is fine. Add tests for the slash form.

2. A command word produced by expansion is auto-allowed. Probe: `A=rm; $A <outside>/victim.txt`, `${A:-rm} <outside>/victim.txt`, `$(echo rm) <outside>/victim.txt` -> ALLOW in YOLO. I confirmed `A=rm; $A file` is a real delete in bash. Env-var expansion is on the brief's bypass list. The command name is not a literal, so the parser cannot tell it is a deleter, and the "unknown wrapper" fallback only looks for a literal deleter word. Fix: if the first word of a segment contains `$`, a backtick or `$(` (after assignments are stripped), mark the segment unsafe (ASK), unless a harmless-word check applies. Add tests.

## Out of scope (noted, not blocking)
`awk 'BEGIN{system("rm ...")}'`, `sed -i`, `rsync --remove-source-files`, `install`, `git clean` are ALLOW. They are other mutating or interpreter-based forms outside the brief. `awk system()` is the closest to a delete and worth a later look.

## Verdict
CHANGES_REQUESTED: two reachable auto-allow bypasses of the outside-root hard stop.
