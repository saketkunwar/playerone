# CAPME Evidence Desk: the midpoint application

Date: 2026-11-11
Status: definition, ready to build

## 1. What it is

Evidence Desk answers questions about a folder of documents. Every claim in an answer is checked against the text it cites. The user sees the answer in the form that fits their mode and device. It runs on desktop and on Android.

It has two parts:

- **Desk**: ask by text or voice, get a verified answer, approve or pin it.
- **Checkpoint Inspector**: a command and panel that reports what is built in this repo. It is the "check what has been built so far" part. It also works on any other repo that has a Kiro spec.

Both parts use only features already in the tree. The Android app is treated as built (tasks 23 to 26 done).

## 2. Why this app

| Need | How it is met |
|---|---|
| Shows what is built | The Inspector reads the spec and gate files and prints a status report. The Desk exercises each built feature end to end. |
| Useful alone | A user can audit any document folder with no CAPME knowledge. The Inspector works on any Kiro spec repo. |
| Needs no learning layers | Nothing here uses Wave 4 (tasks 27 to 31). |
| Counts Android as built | The phone is a full client: glance view, voice call, earcons, mode detection. |

## 3. Users and jobs

- **Reviewer at a desk**: wants to compare sources, spot conflicts, and approve a decision with proof.
- **Same person on the move**: wants the one-line verdict on a phone, by glance or by voice, hands busy.
- **Project owner**: wants to know what is done, what is open, and whether the checks pass.

## 4. Scope

### In (the minimum version)

**A. Ask and verify**
1. User asks a question by text (desktop) or voice (desktop or phone).
2. The pipeline reads the folder, builds a CSP, and checks every claim against its cited spans.
3. Each claim shows a Belnap value (true, false, both, neither) and its source span.
4. The compiler renders by mode: kinetic (short, voice-first), glanceable (pruned graph and headline), deep audit (full claims and provenance).

**B. Compare**
- "Compare X and Y" returns the comparative matrix: entities by attributes, each cell with its source.

**C. Conflicts**
- If two sources disagree on the same fact at different dates, the Allen and bi-temporal check flags it. The conflict shows in all three modes. Earcons mark it on the phone.

**D. Decide and pin**
- A proposed action (for example "mark vendor B as approved") goes through the Mutation_Risk_Gate.
- Actions in a critical scope need the Double_Confirmation_Dialogue, by voice or by tap.
- The result is written to the Continuity_Ledger and can be pinned on the desk.

**E. Phone and desk together**
- Phone and desk share one session over the Wire_Protocol. A question asked on the phone can be opened in deep audit on the desk. A pin made on the desk shows on the phone.
- Mode comes from the phone's own signals, with a manual override.

**F. Checkpoint Inspector**
- Command: `python -m capme.inspect` (to build), and a read-only panel in the Desktop_Client.
- Output, per wave and per task: done, open, optional, and tier.
- It also shows: gate status, Verification_Log tail, kill rate if present, tests found per area, and open optional items.
- It prints a verdict line: `READY`, `READY WITH GAPS`, or `NOT READY`, with the reason.
- It reads files only. It makes no LLM calls and changes nothing.

### Out (cut for the midpoint)

- Feedback routing, self-evolution, calibration questions, PKM sync (Wave 4).
- Vanilla baseline run and the Showcase_Report (Wave 5). The Inspector shows their status only.
- Multi-user sharing, cloud hosting, and file editing.

## 5. Built parts it uses

| Feature | Where it lives | Status |
|---|---|---|
| CSP model, validator, stream scanner | `src/capme/csp/` | Built |
| Claim derivation, Belnap check | `src/capme/epistemic/` | Built |
| Allen and bi-temporal conflicts | `src/capme/epistemic/` | Built |
| Mutation_Risk_Gate, double confirm | `src/capme/hitl/` | Built |
| Continuity_Ledger | `src/capme/ledger/` | Built |
| Memory tiers | `src/capme/memory/` | Built |
| Bridge, Wire_Protocol, security | `src/capme/bridge/`, `src/capme/security/` | Built |
| Jev classifier (tev1) | `src/capme/jev/` | Built |
| LLM provider, pipeline | `src/capme/llm/`, `src/capme/csp/pipeline.py` | Built |
| Voice resolver and audio | `src/capme/voice/`, `src/capme/audio/` | Built |
| Desktop_Client | `src/desktop/src/` | Built |
| Android app (assumed built) | `src/android/` | Built per this definition |

## 6. New work needed

Found in the code, not built yet:

1. **Folder source reader.** `src/capme/textslice.py` says source stores and history across turns are not wired. Today `NoSources` returns nothing, so every cited title is unknown. Build a `SourceReader` over a folder of text and markdown files. Without it, no claim can be checked.
2. **Turn history.** Keep the last turns per session, so follow-up questions work.
3. **Inspector.** The `capme.inspect` module and its panel. About one small module plus one endpoint.
4. **Demo corpus.** A small folder with a planted conflict and a critical-scope action, so the demo is repeatable.
5. **Phone to desk hand-off.** Check that "open on desk" works over the shared session. Not verified here.

## 7. Inspector report: contents

```
CAPME checkpoint  2026-11-11
Wave 0  done   (4/4 tasks)
Wave 1  done   (12/12)
Wave 2  done   (5/5)
Wave 3  done   (4/4; optional open: 25.1, 25.8)
Wave 4  skipped by scope
Wave 5  skipped by scope
Gate    last status: <from verification/gate_status.json>
Tests   python <n> files, desktop <n>, android <n>
Verdict READY WITH GAPS: 2 optional items open
```

The numbers come from `tasks.md`, `verification/gate_status.json`, `verification/tier_registry.json`, and the test folders. Nothing is hard-coded.

## 8. Acceptance checks

Each is a pass or fail.

1. A question about the demo folder returns an answer where every claim has a source span.
2. A claim that no source supports shows as `neither`, not as true.
3. The planted conflict is flagged in all three modes.
4. The comparison returns a matrix with a source in every cell.
5. The critical-scope action cannot finish without double confirmation.
6. A confirmed action appears in the ledger and can be pinned.
7. A phone question can be opened on the desk in deep audit.
8. The phone shows the glance view and plays the conflict earcon.
9. The Inspector runs with no network and no LLM, and makes no file changes.
10. The Inspector gives `NOT READY` when `tasks.md` has a failing gate in `gate_status.json`.

## 9. Demo script (about 5 minutes)

1. Run the Inspector. Show the wave table.
2. On the desk, ask a question. Show deep audit with spans.
3. On the phone, ask the same by voice. Show glance and the spoken short form.
4. Ask for a comparison. Show the matrix.
5. Show the conflict, with the earcon.
6. Propose the action. Confirm twice. Show the ledger entry and the pin on both devices.

## 10. Risks

- **No real test on a phone yet.** The Android instrumentation tests (25.8) are optional and open. Run the full path once on a device before the demo.
- **Source reader is new code.** It sits on the truth path, so it needs tests that fail first.
- **tev1 memory.** `tev1` peaks near 6.5 GiB. Run it with only the sessions you need.
- **Not run here.** I read the code and spec. I did not run the tests or the app.
