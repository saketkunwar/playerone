---
inclusion: always
---

# Context budget: read the spec by section

The spec files are large: `design.md` about 256 KB, `requirements.md` about 115 KB, `tasks.md` about 44 KB. Never read one whole.

## First choice: the spec slicer (works in the IDE and in kiro-cli)
Run one shell command from the repository root:

```
python3 scripts/spec_slice.py <task id>        # for example 12.2
```

It prints, verbatim and in about 5 to 25 KB (median about 8.5 KB):
- the task block from `tasks.md` and its parent's header,
- the requirement sections the task cites, with only the cited acceptance criteria,
- the design component the task names (for example `(component 11)`),
- the correctness properties the task names (for example `Properties 15, 16, 17`).

Useful options: `--req 24.37` (add one criterion, or `--req 24` for the whole requirement), `--design 11`, `--property 15`, `--amendment` (add Design Amendment A), `--full-req` (whole requirement sections), `--out PATH` (write to a file).

- Run it once at the start of a task. Do not run it again for the same task.
- It costs no credits: it is a shell command, not an agent turn.
- It reads the spec files only and makes no LLM calls.
- Agents without a shell (the Verifier and the Arbiter) read a pre-made slice at `.kiro/spec-slices/<task id>.md` instead. Make it before starting their step: `python3 scripts/spec_slice.py <task id> --out .kiro/spec-slices/<task id>.md`.

## If the slice is not enough
1. The `_Requirements:_` line of a task lists numbers such as `12.1, 12.4`. For one more requirement, find the heading with a search for `^### Requirement 12:` in `requirements.md`, then read from that line to the next `### Requirement` heading, using a ranged read.
2. For `design.md`, search the headings (`^##`) for the component name, then read that one section. Component numbers in `design.md` are not requirement numbers (for example `### 11. Allen_Verifier` is component 11).
3. For a term, search the Glossary in `requirements.md`. Do not read the Glossary whole.
4. Do not read a section again if you already read it in this session.

## Other ways to keep context small
- Prefer search, then a ranged read (offset and limit), over a full read.
- Do not re-read a test file to see why it fails. Run it quietly (`pytest -x -q --tb=short`) and read only the failure output.
- Keep long command output short (for example `| tail -40`).
- Where `design.md` and `requirements.md` or "Design Amendment A" disagree, the latter two win.
- This rule is advisory. Nothing blocks a full read.

TODO(verify): this file is `always` on purpose. A `fileMatch` rule would load only after the spec file is touched, which may be after the first full read. Check how fileMatch behaves when a file is read through a tool.
TODO(verify): whether kiro-cli loads this steering file in every session. The steering page says CLI V3 supports all four inclusion modes. `AGENTS.md` is always read on all surfaces, so the key line is also there.
