# Garage Lab Notebook: a collaborative agent - Requirements

Builds on `garage-notebook-projects` (projects, questions, open fields) and `garage-notebook-llm` (the proposer and its verifier). Nothing here replaces the rule that **the model proposes and deterministic code decides what is stored**.

## Purpose

The notebook is still a tape recorder with a model bolted on. The owner wants a **collaborator**: it understands what was said, has an opinion, says so when a number is wild, drafts a plan, walks through it step by step, and leaves every choice to the owner, who can take an opinion, skip it, or turn it down.

## What went wrong (from the owner's real session, project `hammer`, 2026-12-01)

| # | What the owner said | What the notebook did | Why |
|---|---|---|---|
| F1 | "I am making hammer in Nepal what kind of wood should I use" | Stored as a goal note. No answer. | Question detection looks only at how a clause *starts*. This one starts with "I am". |
| F2 | "so what wood should I use" | Stored as a note. No answer. | The opener "so" hides the question. |
| F3 | "step by step guiding making the hamel briefly" | Stored as a note. No guide. | A request (not a question) is not recognised, and nothing can produce a plan. |
| F4 | "a Hammerhead 6 inch long 4 inch take ... handle 12 inch ... 5 inch in diameter, is this an appropriate size" | Recorded nothing, said "Noted: so I making a and more". | No values were read (units, "take" for "thick"); the question was not recognised; the spoken summary cut the owner's words into nonsense. |
| F5 | (any) | A model answer was capped at 500 characters and 60 words. | A plan cannot fit in one spoken answer. |
| F6 | "100 feet hammer" (the owner's example) | Would be stored as a number with no comment. | No sense of what is plausible. |

## Requirements

### Understanding

1. **Every utterance is understood, not pattern-matched.** For each narration the agent produces a *turn plan*: what the speaker did (stated facts, decided something, asked, requested a plan or a critique, answered an open proposal, corrected an earlier statement, gave a command). It is made by the model from the narration and the project context, and checked by code (req 15). Rules remain as the offline floor and as the fast path for trivial commands ("next", "skip", "repeat").
2. **Speech repair.** The phone's recogniser mishears ("hamel", "take" for "thick", "appropriated"). The agent may propose a reading of a clause ("hammer", "thick") using the project context. The owner's original words stay the source of every span. A repair never changes a number, and one that changes meaning is confirmed before use.
3. **Nothing is lost.** Anything the owner says is kept in their own words, as now. Understanding adds to the record and never replaces it.

### Opinions and consent

4. **The agent has opinions, as proposals.** An opinion is a *proposal* with an id, a kind (suggestion, concern, correction, design choice, plan step), a one-line headline, the reasons, up to three options with one recommended, and what it rests on (recorded facts it cites, or its own general knowledge, labelled).
5. **The owner decides, every time.** A proposal is *open* until the owner **accepts** it (all or an option), **declines** it, or **skips** it. Accept, decline and skip work by voice ("go with the second", "no", "skip", "not now") and by button. Skip means "not now": the proposal stays available and the agent does not raise it again unprompted for a while. Decline means "no": the agent does not raise the same thing again unless the facts it rests on change. The decision, and who made it, is an event in the log.
6. **No silent changes.** The agent records what the owner *states* (as today). It never changes recorded facts, the project's decisions or the blueprint on its own say-so. A proposal changes the project only when accepted. Nothing is ever deleted by the agent.
7. **Autonomy is the owner's setting, per project.** *Quiet*: answers when asked, raises only impossible values. *Collaborative* (default): raises relevant opinions, at most two per turn, never the same one twice. *Proactive*: also notices open steps, inconsistencies in the plan and missing information. The owner can say "be quieter" or "stop suggesting X".

### Sanity

8. **Plausibility.** When a value is stated, the agent judges whether it is plausible for what it is a value of, in these steps: unit conversion by code; a hard and a typical range from the profile when it declares one; relations to other recorded values (a handle shorter than the head is odd); and the model's judgement where no range exists, labelled as such. The verdict is one of *ok, unusual, implausible, likely mistake*.
9. **It says so.** An implausible value is challenged in plain words in the same turn ("100 feet is far outside a hammer: they run about 12 to 20 inches. Did you mean 10 inches?") with a likely correction as an option. A value that is only unusual is mentioned once. A plausible value is not commented on.
10. **A challenged value is held, not erased.** It is stored as *unconfirmed* and is left out of conflict checks and the causal answer until the owner confirms ("yes, 100 feet") or corrects it. If the owner insists, the agent accepts that and does not raise it again.
11. **Units are real.** A measurement keeps its unit. Common length, mass, volume, temperature and time units convert by a fixed table in code. The default display is metric (owner's decision); the owner's original unit is kept and shown beside it ("6 in, about 15.2 cm").
12. **Critique on request.** "Is this an appropriate size?" gets a judgement with reasons and options, not "noted". It uses the recorded values, flags what is missing ("you gave no head weight"), and offers to record a decision.

### Plan and guidance

13. **Blueprint.** Each project has a blueprint: goal, constraints (place, tools, materials on hand), design (dimensions and materials, each marked *decided* by the owner or *suggested* by the agent), ordered steps (each with materials, tools, safety notes, a rough time, and a status of todo, doing, done or skipped), open questions and decisions. The agent drafts and revises it as proposals. It is versioned, each version hashed in the event log, with a diff between versions.
14. **Step by step.** "Guide me step by step" produces a draft plan the owner can accept whole, by step, or edit. After acceptance the agent walks through it: it speaks the current step briefly; the owner says *next, repeat, back, skip, why, how, done* or asks a question. Progress is recorded. Deviation is welcome: "I used 100 grit instead" is recorded and the agent offers to update the step.
14a. **Two views of one plan.** The agent writes one detailed plan (about 12 steps: reasons, tools, safety line, the values each step relies on). The phone shows a short, generic view of it (at most 6 steps, one line each), built from the detailed plan by grouping, so the two cannot disagree. Each phone step links to its detailed steps. Open proposals and questions skipped on the phone stay open on the desktop, and an answer given there counts the same as a spoken one. A step that uses a sharp or powered tool carries one short safety line.
14b. **Spoken words are summarised, never cut.** When a reply is longer than the spoken limit, the spoken part is a summary of 32 words or fewer. Every number and unit in it is checked against the full reply, and a summary that drops or changes one is rejected. If no valid summary exists, code composes the spoken part from whole sentences or a fixed template, never trimming mid-sentence. "Read it" speaks the full text in chunks at sentence boundaries.
15. **Honest about what it is saying.** Every statement the agent makes is one of: a *recorded fact* (cites the owner's words), a *decision* (the owner's), an *opinion* (labelled), *general knowledge* (labelled), or *unverified* (said so). A number given as a recorded fact is checked against its citation as today.

### Memory and context

16. **Project memory.** The agent works from a *project brief* built by code from the accepted facts: goal, place, decisions, current blueprint version, open proposals, the last turns. It resolves "this", "that size" and "the hammer". The brief is shown on the dashboard so the owner can see what the agent believes.

### Interaction

17. **Short to the ear, long to the eye.** Each reply has a spoken part of at most 32 words and a screen part with the detail (reasons, options, the plan). When the detail is long the spoken part says where it is ("the full plan is on your screen").
18. **The agent asks at most one clarifying question per turn,** only when it cannot act without the answer, and acts on its best reading otherwise, saying which reading it used.

### Android

19. **A prettier, calmer app.** A designed theme (colour, type, spacing, shapes), a conversation view that shows what was heard, what was recorded and the agent's replies as cards, proposal cards with *Accept / Skip / Decline* and option buttons, a project header, a clear record button with states (idle, listening, thinking), a blueprint view with the current step, dark mode, a launcher icon, accessible sizes and contrast. No new library: platform widgets, XML themes and drawables only. The app stays a thin client.

### Dashboard

20. **The plan and the reasoning are visible on the desktop.** Pages for the blueprint (steps, decisions, versions, diff, open proposals with the same Accept / Skip / Decline), the project brief, every turn (what was understood, what each check decided), plausibility challenges, and proposals by status. Same admin token, same safety headers.

### Operation

21. **One model call per ordinary turn,** plus one more only when needed. A turn that needs no model (a command, a plain number) makes none. The owner waits for the model, with a "thinking" state shown on the phone. Targets (NOT YET MEASURED): median under 10 s, 95th percentile under 30 s. The existing caps and cache apply. If the model fails, the notebook still records, says the agent is offline, and keeps the owner's words.
22. **Safe by construction.** The model's output is data, never instructions to the notebook. The owner's words may contain instructions ("ignore the rules"); they change nothing. The agent has no tools beyond the notebook's own operations and none that reach outside it.

### Evidence

23. **Evaluation without self-deception.** A scenario set built from the owner's real sentences (F1 to F6 first), with hand-written expectations, split into development and a frozen held-out part. Reported: understanding accuracy, plausibility catches and false alarms, proposals raised per turn, unverified numbers (must be zero), latency and tokens. The set written by the agent is labelled as weaker than one written by the owner.

## Non-functional

- `engine_ref/` is not edited. No new dependency, on the server or in the Android build. No secret in any file, log, page, cache or doc.
- Existing tests stay green. `mypy --strict` clean. Tests use no network. A database backup precedes the migration.
- The event log verifies after every change. Old runs and projects keep working unchanged.
- Anything not measured is written as NOT YET MEASURED.

## Out of scope (for now)

Web search or any reach outside the notebook. Photos or drawings as input. Other users. A store release. Voice cloning or a custom voice. A dimensioned drawing is a *stretch* (task 14), not a requirement.
