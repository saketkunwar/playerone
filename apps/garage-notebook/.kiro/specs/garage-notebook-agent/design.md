# Garage Lab Notebook: a collaborative agent - Design

## Principles

1. **The model proposes, code decides.** Unchanged. The model plans a turn; every item in the plan passes a deterministic gate before it touches storage.
2. **Consent for anything that changes the project.** Read-only work (answering, critiquing, checking) is free. State changes come only from what the owner stated or from a proposal the owner accepted.
3. **Say what kind of statement it is.** Fact, decision, opinion, general knowledge, unverified. The label is data, not tone.
4. **Understanding is cheap to be wrong about; recording is not.** A misread question costs a sentence. A misread number costs a wrong record. So numbers are re-read by code from the owner's own words, as today.
5. **Rules are the floor.** If the model is off, slow or wrong, the notebook still records and says so.

## A turn

```
narration
  -> fast path (no model): a bare command ("next", "skip", "repeat", "yes", "option 2"), a pure number answer to an open question
  -> context: project brief + open proposal list + last 6 turns + the blueprint's current step   (built by code)
  -> ONE model call: TurnPlan (JSON)
  -> gate: every item verified against the owner's words and the project's facts
  -> commit: run/CSP as today (facts, notes) + proposals + plan edits + turn event, in one transaction
  -> reply: speak (<= 32 words) + show (blocks) + earcon + open proposals
```

A second model call happens only when the plan asks for long content the first call must not hold (a full blueprint draft): *plan call* then *draft call*.

### TurnPlan (what the model returns)

```json
{
  "heard": [{"clause": "a Hammerhead that is 6 inch long", "repair": null}],
  "intents": ["state", "ask_critique"],
  "records": [{"kind": "measurement", "variable": "head_length", "value": 6, "unit": "in", "quote": "Hammerhead that is 6 inch long"}],
  "answers": [{"question": "is this an appropriate size", "kind": "opinion", "text": "...", "options": [...], "cites": ["run:4:meas:0"]}],
  "plausibility": [{"cite": "run:4:meas:0", "verdict": "unusual", "typical": "1 to 2 in thick", "reason": "..."}],
  "proposals": [{"kind": "design_choice", "headline": "...", "reasons": ["..."], "options": [{"label": "...", "effect": {"set": {"head_thickness": {"value": 2, "unit": "in"}}}}], "recommended": 0}],
  "blueprint": {"op": "draft", "reason": "owner asked for step by step"},
  "clarify": null
}
```

`records` use the existing proposal items (quote, number re-read). `answers`, `plausibility` and `proposals` are new. Anything the schema does not allow, or any extra field, rejects the whole plan to the rules floor.

### The gate (`notebook/agent/verify.py`)

| Item | Checked by code |
|---|---|
| `heard` repair | Words only. A number in a repair equals the number in the original, or the repair is dropped. A repair that changes meaning ("hamel" to "hammer" is fine, "thin" to "thick" is not a repair) needs confirmation. |
| `records` | The existing verifier: quote verbatim, number re-read and equal, one number per quote, assertion not doubt, open-field rules. Plus the unit is one of the table's. |
| `answers` kind `fact` | Cites exist in this project; every number appears in a cite (as now). Otherwise downgraded to `unverified`. |
| `answers` kind `opinion` / `knowledge` | May cite nothing. Labelled. Cannot write anything. |
| `plausibility` | The cited span exists and is a measurement of this turn or an earlier one. Code recomputes the verdict from the profile's ranges when they exist; the model's verdict can only make it *stricter*, never override a range that says *implausible* to *ok*. |
| `proposals` | At most the autonomy level's cap. Not equal to a declined proposal whose facts are unchanged (matched by a stable key). Options at most three, each with a typed `effect` from a closed set (set a decision, set a value, add or edit a blueprint step, set autonomy). An effect never deletes. |
| `blueprint` | Only `draft` or `revise`; the content arrives through the draft call and becomes a proposal, never an applied change. |
| `clarify` | One question, and only when the plan has no records and no answer. |

A rejected item is logged with its reason on the turn event, as the verifier does now.

## Proposals

States: `open` -> `accepted` (with chosen option) | `declined` | `skipped` (-> `open` again on request or after the cooldown) | `superseded` (the facts changed) | `expired` (the project was archived). The vocabulary mirrors the engine's `ContinuityLedger` (`PINNED_UNRESOLVED`, `RESOLVED`, `DECLINED`, `SUPERSEDED`, defer reason `USER_PIN`) so the two read alike. We do not reuse the engine's ledger: it is bound to engine proposals, message ids and its own database.

Only the owner moves a proposal out of `open`, by voice or button, or by stating the decision themselves ("make the head 2 inches" accepts the matching proposal). Each move is a `proposal_decided` event with the actor (`owner`), the way (`voice`, `button`, `stated`) and the option.

*Stable key*: a hash of kind, subject and the ids of the facts it rests on. A declined key is not raised again until a cited fact changes. A skipped key waits three turns or one session, whichever is longer.

*Accepting* applies the option's `effect` in one transaction: a decision is recorded, a value becomes a normal span (cited to the owner's words "go with the second", and to the proposal), a blueprint step is added in a new version. High-impact effects (a blueprint revision that removes or reorders more than two steps) read back and need a second yes, using the engine's double-confirmation vocabulary.

## Plausibility

- **Units** (`notebook/agent/units.py`): a fixed table (mm, cm, m, in, ft, g, kg, oz, lb, ml, l, min, h, C, F, degrees, grit, count). Parse "6 inch", "12 inch in length", "100 feet". Convert to a canonical unit for comparison and keep the spoken unit for display. A bare number with no unit is compared against the profile's usual unit and marked *unit assumed*.
- **Ranges**: `Variable.typical` and `Variable.limits` (each `{min, max, unit}`) are optional on a profile. Open fields and undeclared names have none, so the model judges them, and the reply says "my judgement, not a rule".
- **Relations**: a small set of checks in code on recorded values of one project (a dimension of 0 or negative; one part larger than the whole by a stated factor; a count that is not whole).
- **Ladder**: `ok` silent; `unusual` mentioned once, in the reply; `implausible` challenged with a likely correction, value held as *unconfirmed*; `likely_mistake` (a ratio of about 12, 10, 100 or 1000 from the typical range hints a unit slip such as feet for inches) challenged with that correction first.
- **Confirmed or corrected**: "yes, 100 feet" confirms (the notebook then treats it as stated); "I meant 10 inches" records a correction span that supersedes the held value; neither is raised again.

Example (target behaviour):

> Owner: "I'm making a hammer 100 feet long."
> Agent (spoken): "100 feet is far beyond a hammer. They run about 12 to 20 inches. Did you mean 10 inches?"
> Screen: *Held as unconfirmed.* [Yes, 10 inches] [Keep 100 feet] [Skip]

## Blueprint

A JSON document per project, stored as versions:

```
Blueprint { version, goal, constraints{place, tools[], materials[]},
            design[{key, label, value, unit, status: decided|suggested, source: span id | proposal id}],
            steps[{id, title, detail, materials[], tools[], safety[], minutes, status}],
            questions[], decisions[{key, text, at, source}] }
```

- Edited only by accepted proposals and by the owner's own stated decisions. Each save is a `blueprint_saved` event with the document's SHA-256 and the previous version's hash. A diff between two versions is computed by code.
- `design[...].status = decided` only if the owner stated or accepted it. A value the agent suggested stays `suggested` and is drawn differently everywhere.
- Step `status` and progress change by voice or button and are events of their own (`step_status`), so a long walk-through does not create a version per step.
- The blueprint is not a CSP source. Steps and design rows carry the ids of the spans or proposals they came from.

## Guided build

A small state machine per project: `idle` -> `walking(step_id)` -> `idle`. Commands are fast-path rules: *next, back, repeat, skip, done, why, how, more detail, stop*. The spoken part is the step title plus the one thing to do, at most 32 words; the screen shows the full step. *why* and *how* are model questions with the step as context. Saying a measurement while walking records it as usual and attaches it to the step. Leaving the walk-through is always allowed.

## Project brief (`notebook/agent/context.py`)

Built by code, not by the model: goal (the latest accepted goal), place, decided design rows, blueprint version and current step, open proposals (headline and key only), the last six turns (owner's words and the agent's spoken part), the most recent value of each measurement. Capped at about 3,000 characters, newest first. Shown on the dashboard. This is what lets "this size" and "the hammer" resolve.

## Speaking and showing

`reply = {speak, show[], earcon, open_proposals[]}`. `show` blocks are typed: `heard`, `recorded`, `opinion`, `challenge`, `plan`, `step`, `question`, `notice`. The phone draws blocks; the dashboard draws the same blocks. `speak` is composed by code from the blocks (or by the model, then cut at a sentence boundary, never mid-word, which fixes the "so I making a and more" bug). Long text is never spoken in full unless asked ("read it").

## The engine's part

Each agent turn is still a validated CSP, which keeps the showcase:

- the headline is the spoken part (12 to 32 words, the engine's limit);
- recorded facts are `DIRECT_EXTRACTION` claims citing the owner's words;
- a plausibility challenge is a `CONFLICT_DETECTED` claim citing the value span, with the range in its statement, and plays `ALERT_CONFLICT`;
- an opinion is a `SPECULATIVE_EXTRAPOLATION` claim, which the engine treats as unverified (Belnap bottom), so it cannot move a verdict; it plays `TONE_SPECULATIVE`;
- an open proposal plays `PROMPT_HITL`, finishing a step `AGENT_DONE`;
- glossary entries explain terms the owner has not met.

The long text of a plan is not in the CSP (the headline limit), so the CSP carries claims and citations and the blueprint carries the text.

## Autonomy

| Level | Raises on its own | Cap per turn |
|---|---|---|
| quiet | implausible and likely-mistake values only | 1 |
| collaborative (default) | the above, unusual values, design concerns that the stated facts support, one next-step offer | 2 |
| proactive | the above, plus plan inconsistencies, missing information, stale open proposals | 3 |

Set by voice ("be quieter", "be more proactive") or in the app. A decline of a kind of suggestion ("stop suggesting wood") is stored as a rule the gate enforces.

## Tone

Plain, short, direct, no flattery, no hedging stack, no lecture. Say the correction first, the reason second, the option third. Say what it is going on: "from your notebook", "my suggestion", "general knowledge". When the owner overrides, accept it without comment. Examples are part of the evaluation set.

## Storage (migration 0005)

`turns (user_id, project_id, turn_id, request_id UNIQUE, narration, plan_json, verdicts_json, reply_json, model, tokens, latency_s, created_at)`; `proposals (user_id, project_id, proposal_id, key, kind, headline, body_json, status, chosen_option, raised_turn, decided_turn, decided_at, decided_how)`; `blueprint_versions (user_id, project_id, version, doc_json, sha256, prev_sha256, created_at, cause)`; `step_progress (user_id, project_id, step_id, status, at)`; `agent_settings (user_id, project_id, autonomy, rules_json)`. Held values are span values with `status: unconfirmed` in the span's metadata; stored runs are unchanged. Events added: `turn_planned`, `proposal_raised`, `proposal_decided`, `blueprint_saved`, `step_status`, `value_confirmed`. The migration backs up first and is tested on a copy of the live database.

## API

`POST /narrations` keeps working and returns a superset (`speak`, `show`, `open_proposals`, `earcon`, and the old fields). New: `GET /projects/{id}/brief`, `GET /projects/{id}/blueprint[?version=n]`, `GET /projects/{id}/blueprint/diff?a=&b=`, `GET /projects/{id}/proposals?status=`, `POST /proposals/{id}/decision {action: accept|decline|skip, option?}`, `POST /projects/{id}/steps/{step}/status`, `PATCH /projects/{id}/agent {autonomy}`. Decisions through the API need no token (same trust as narrations: the tailnet); the dashboard's use of them needs the admin session.

## Android visual design

Constraints: offline build, no new library. Use the platform's `Theme.Material.Light` / `DayNight` and **XML resources** (`res/values/colors.xml`, `themes.xml`, `dimens.xml`, `styles.xml`; `res/drawable/*.xml` shapes and vector icons; `res/mipmap-*` adaptive launcher icon in XML). Views stay built in code, styled from resources.

- **Palette** (light / dark): background `#F6F4EF` / `#14161A` (warm paper, not stark white); surface cards `#FFFFFF` / `#1E2127`; primary `#C8641B` (workshop orange) with on-primary white; secondary `#2F5D62` (slate teal) for the agent; success `#2E7D32`, warning `#B26A00`, danger `#B3261E`; text `#1D1B16` / `#ECE9E1`. Contrast at least 4.5:1 for text.
- **Type**: platform sans, sizes 12 (caption), 14 (body), 16 (card title), 20 (headline), 28 (project name); body line height 1.35; no all-caps buttons.
- **Shape and space**: 8 dp grid; cards 16 dp radius with 1 dp outline and no heavy shadow; 16 dp screen padding; buttons at least 48 dp high.
- **Header**: project name large with the kind of project as a chip, a small autonomy indicator, a settings menu (server address, autonomy, dark mode). The server address field moves into settings.
- **Conversation**: a scrolling list. Owner turns are right-aligned bubbles showing what was heard (with any repair underlined). Agent turns are cards with a coloured left edge by type (recorded: green, opinion: teal, challenge: amber, conflict: red, plan: orange). A *recorded* line lists values with units. Opinion and challenge cards carry **option buttons** and *Skip* / *Decline*. Held values show an "unconfirmed" tag.
- **Record button**: a large round button at the bottom centre. Idle: orange, mic icon. Listening: pulsing ring with a live level. Thinking: a slim progress bar and the words "Thinking" (the wait can reach 30 s). A text field opens from a keyboard icon, not always shown.
- **Blueprint screen**: the goal at the top, a progress bar (steps done of total), the current step as a large card with *Done / Next / Why / Skip*, the other steps as a compact list with status dots, decisions below, a *Suggested* tag on anything the owner has not accepted.
- **Timeline screen**: the existing engine-rendered view in the same theme, with the Back button as the first element in a proper top bar.
- **Motion**: 150 to 200 ms fades and slides only; none when the system asks for reduced motion.
- **Accessibility**: content descriptions on every control, TalkBack order follows the visual order, text scales with the system font size, nothing relies on colour alone (icons and words accompany it), earcons never the only signal.
- **Assets**: adaptive launcher icon (a hammer-and-notebook mark) as XML vectors; app label "Garage Notebook".

The existing source tests that keep the client thin (no logic words, no `user_id`) stay, and a new test checks that styles come from resources, not scattered literals.

## Dashboard (admin)

New pages under `/admin`: **Blueprint** (versions, diff, steps with statuses, decisions), **Proposals** (open / decided, with Accept / Skip / Decline forms, CSRF protected), **Brief** (what the agent believes now), **Turns** (the plan the model returned, each gate's verdict, tokens, latency), **Challenges** (plausibility). Same markup helpers, escaping and headers. The audit pages stay read-mostly; decisions are the one new write.

## Risks

- **Over-talking.** An agent that comments on everything is worse than a recorder. Caps, cooldowns, declines as rules, and a *quiet* mode answer this; the evaluation counts proposals per turn.
- **A confident wrong opinion.** Opinions are labelled and carry reasons and a way to skip. A wrong range in a profile is the owner's to edit; model-judged ranges say so.
- **Latency.** One call per turn, a visible thinking state, caps and a cache. A 20 s call has been measured; the target is not yet met or measured.
- **Injection.** The owner's words are data in a delimited block; the plan schema is closed; effects are typed; the gate, not the model, applies them.
- **Scope.** The plan is large. Tasks are ordered so each phase is usable alone.
- **Migration.** Backed up and rehearsed on a copy, as before.
