# Garage Lab Notebook: a collaborative agent - Tasks

Status (2026-12-01): phase 1 is partly built. Done: task 1 (scenario set), the question, request and critique
detection for F1 to F4, spoken summaries that are never cut, units (parse, convert, metric display), the
"Read it" button, and Android 0.3.1. Not built: the turn plan (task 2), speech repair, plausibility (phase 3),
proposals and autonomy (phase 2), the blueprint and plan views (phase 4), the restyle (phase 5), evaluation
(phase 6). Each phase is usable on its own.

## Phase 1: understand everything, speak well

- [x] 1 **Scenario set first.** (38 dev cases and 10 frozen held-out cases in `notebook/eval/agent/`; the model-in-the-loop harness is not built.) Turn the owner's real sentences from the live database (F1 to F6) and about 40 more into `notebook/eval/agent/*.jsonl` with hand-written expectations (intent, records, whether a challenge is due, what must not be said). Freeze a held-out part (sha256). A fake-model harness replays them with no network. (req 23)
- [ ] 2 **Turn plan.** `notebook/agent/` package: `plan_schema.py`, `context.py` (project brief), `turn.py` (one call), `verify.py` (the gate), fast path rules. `POST /narrations` returns the superset reply. Migration 0005 `turns`. F1, F2, F3 and F4's question are understood. (req 1, 3, 16, 21, 22)
- [~] 3 **Speech repair and spoken summary.** (Spoken summary, number check, template, "Read it": done in `notebook/spoken.py`. Speech repair, e.g. "take" for "thick": NOT done.) Repair proposals with the number rule; `speak` is a model summary of at most 32 words with every number checked against the full text, else whole sentences or a template, never a cut; the "and more" truncation removed; "read it" speaks the full text in chunks. A test asserts no spoken reply ends mid-sentence or drops a number. (req 2, 14b, 17)
- [~] 4 **Units.** (`units.py`, unit kept on open-field measurements, metric shown beside it: done. Declared variables carrying units: NOT done.) `units.py` table and parser; measurements keep their unit; open fields and declared variables carry it; F4's dimensions are recorded as 6 in, 4 in, 12 in, 5 in. (req 11)

## Phase 2: opinions and consent

- [ ] 5 **Proposals.** Table, lifecycle, stable keys, cooldowns, declines as rules; voice and API decisions; events. "Skip" and "decline" behave as specified. (req 4, 5, 6)
- [ ] 6 **Autonomy.** Levels, caps per turn, "be quieter", per-kind rules. Evaluation counts proposals per turn. (req 7, 18)
- [ ] 7 **Critique on request.** "Is this an appropriate size" yields an opinion with reasons and options, flags missing facts, and accepting records a decision. F4 passes. (req 12)

## Phase 3: sanity

- [ ] 8 **Plausibility.** `Variable.typical` and `limits` in the profile model (hash-stable when absent); ranges for the built-in profiles; relation checks; the ladder; held values; confirm and correct. "100 feet hammer" is challenged with 10 inches offered. Measure catches and false alarms on the scenario set. (req 8, 9, 10)

## Phase 4: plan and guide

- [ ] 9 **Blueprint.** Detailed plan about 12 steps; phone view at most 6, derived by grouping (test: phone view never longer than 6; every phone step links to detailed steps). Safety line on sharp or powered steps. (req 14a)
- [ ] 9b **Blueprint (cont.).** Versions, hashes, diff, decided vs suggested, events; drafting through the second call; proposal-gated edits. (req 13)
- [ ] 10 **Guided build.** The state machine, fast-path commands, step progress events, measurements attached to steps. F3 passes. (req 14)
- [ ] 11 **Engine turn CSP.** Claims typed by derivation, earcons, headline limits. A test validates every agent CSP with the engine's validator. (req 15)

## Phase 5: screens

- [ ] 12 **Android 0.4.0.** Theme and resources, icon, header and settings, conversation view with typed cards, proposal buttons, record button states, blueprint screen, timeline restyle, dark mode, accessibility pass. Build with no warnings, install, screenshot every screen in light and dark, check contrast values. Phone behaviour is the owner's to try. (req 19)
- [ ] 13 **Dashboard pages.** Blueprint, Proposals, Brief, Turns, Challenges. XSS tests as for the other pages. (req 20)

## Phase 6: close

- [ ] 14 **Stretch: dimensioned sketch.** A deterministic SVG of the recorded dimensions (no model), on the Blueprint page and the phone. Skipped unless asked.
- [ ] 15 **Evaluate and document.** Run the held-out set once per prompt version; report as in req 23, with latency and tokens; write `docs/agent.md`, update README and `docs/projects.md`; full tests, `mypy --strict`, backup, migrate, restart live, check on the phone.

## Decisions (answered by the owner, 2026-12-01)

1. **Units:** metric by default, original unit kept and shown beside it.
2. **Autonomy:** collaborative, at most two opinions per turn.
3. **Plan length:** phone about 6 steps, generic; desktop (CSP) about 12 steps, detailed; one plan, two views.
4. **Safety:** yes, one short line on steps with sharp or powered tools.
5. **Own sentences as test data:** yes.
6. **Internet:** yes, later, with sources shown and labelled as not from the notebook. Not built in this round; no new dependencies (standard library only).
7. **Spoken words:** summarised, never cut.
8. **Review points:** palette, profile ranges and example wording accepted.

## Review points

- The palette and the "workshop orange" look (requirements, Android visual design).
- The ranges written into the built-in profiles (they are the agent's idea of "normal"; yours to edit).
- The wording of the challenge and opinion examples in the design.
