# Task 25 open decisions (subtasks 25.2 to 25.8; 25.1 skipped by user)

Sources read: spec slices 25.2 to 25.8; design.md D-4 (~l.683), Property 22 (~l.2866), fixtures note (~l.3159); requirements.md Req 6 to 9 (l.221-297); the TypeScript port (compiler, pruner, viewport, earcon); `src/capme_verification/harness/{runner,hashes}.py` (read, not changed). Nothing was run or built. Not read: the Kotlin side (`src/android/app/src/main` exists, not inspected) and the TS unit tests.

## Decision 1: who creates `tests/unit/fixtures/render/`

Facts
- The directory does not exist. D-4 says each fixture is `{csp, render_cell, viewport, expected_plan}`; the fixtures note (~l.3159) says `input` and `expected_plan`. The two disagree on the key names.
- Builder may write `tests/unit/` but an `expected_plan` derived from its own code (or from the TS port it is porting) is circular. Verifier may not write `tests/unit/`. Only the Arbiter has `tests/` write scope, and it is for disputes.
- The hash lock covers `tests/properties/<lang>/<task id>/` (hashes.py `task_dirs`), so files placed there are tamper-evident. Files in `tests/unit/` are not locked.
- The TS port does not produce D-4's plan: `compile(csp, mode, device, allowedSurfaces)` returns `{cell, mode, device, messageId, components}`, with no `rect`, `camera` or `pulseNodeId` (compile.ts). Fixtures cannot be generated from it without redefining the contract.

Options
- A. Builder (25.4) writes them. Rejected: circular.
- B. Verifier (25.3) writes them from Req 6 to 9 and D-4 only, at `tests/properties/android/25.3/fixtures/render/`. Locked and hashed, non-circular (the Verifier does not read `src/`). Deviates from the path in the design. The TS unit tests and the desktop harness read that path by relative path. Builder reads them (reading is allowed).
- C. Arbiter_Agent (Claude Opus, not the Builder model) writes them at the design path `tests/unit/fixtures/render/` from the spec, once, before 25.3/25.4. Matches the path. Not hash-locked, so Builder could edit them; mitigated only by review/diff.

Recommendation: B. Fixture contract: files `NN_<name>.json` with `{ "input": {csp, render_cell, viewport, settings}, "expected_plan": {...} }` (the Property 22 / fixtures-note shape wins over D-4's flat shape; D-4 names go inside `input`). `expected_plan` is hand-derived from the requirement text. Add a one-line pointer in tests/unit (a README by the Builder is fine) and let the Arbiter amend design l.3159 to the real path later. The Verifier must not run the TS port to produce expected values.

## Decision 2: Property 22 cross-port differential in one gate

Facts
- The runner runs one command per language directory (`vitest run <dir>/`, `./gradlew :app:testDebugUnitTest --tests capme.properties.<task>.*`). Telemetry is read per language. There is no cross-language step. Changing the runner needs a `verification-layer` task (info-barrier), so it is out of scope for task 25.
- `tsx`, `vite-node`, `esbuild` and Node v22 are in `src/desktop/node_modules/.bin`, so a JVM test can call the TS port from a child process. Availability of `node` inside the Gradle test environment was NOT verified.

Options
- A. Fixtures only: each port asserts output == `expected_plan` (the second half of Property 22). Agreement on fixtures follows by transitivity. Cheap, no cross-process call. Does not cover "all generated inputs".
- B. Kotest Property 22 test generates inputs, writes a JSON batch (e.g. 200 samples per call, not one process per sample) to a child `npx --no-install tsx <script>`, reads canonical JSON back, and compares with Kotlin output; plus the fixtures check from A. One gate, one Gradle run. Needs a thin TS entry that exposes the D-4 API (`compile(csp, cell, vp, settings)`, `prune`, `resolveCamera`, `placeTapTargets`, `activeSurfaces`, `statusColour`) and canonical JSON. That entry is Builder work in `src/desktop` (it is not a stub the Verifier can read). Missing `node`/`tsx` must fail, never skip.
- C. Add a TS harness at `tests/properties/desktop/25.3/` that writes outputs, and a Kotlin test that reads them. Needs run ordering the runner does not guarantee. Rejected.

Recommendation: B, with A as its first assertions. Run it as one heavy job (memory-budget rule 1). Keep the batch size so that it is one node start per property.

TS port versus spec (read from code; not run)
1. `compile` implements only GLANCEABLE_DESKTOP and DEEP_AUDIT_DESKTOP. The four other cells return an empty component list. KINETIC being empty is right (Req 6.5); GLANCEABLE_MOBILE and DEEP_AUDIT_MOBILE are not implemented in TS. Property 22 names `compile` for all cells, so on mobile cells TS cannot agree with a spec-derived `expected_plan` until the TS side is extended (this reaches `src/desktop`, i.e. beyond the Kotlin port).
2. Signature and plan shape differ from D-4 (see Decision 1). No `camera.dy`, `rect`, or top-level `pulseNodeId` (pulse is inside `PRUNED_FLOW`).
3. `statusLabel` returns "CONFLICT" when `has_unresolved_conflict`, otherwise the dominant derivation with spaces. Req 6 does not define the label text.
4. `buildKpiCards` orders entities anomalous first, then input order; metrics by lowest `priority_rank`. Req 6.7 says only "top 2". Req 6.6 "critical entity" is not defined in code or spec.
5. `derivationColour` returns hex strings; `statusColour` in D-4 returns "green" | "amber" | "red" | "grey". TS has no function with that name; Property 22 names `statusColour`.
6. Earcon specs (synth.ts) match Req 9.3 to 9.7 (durations 160/220/120/300/280 ms, 280/3 ms tones; ALERT_CONFLICT second pulse at 180 ms). No disagreement found there.
7. Pruner (K 3/4, 0.75 threshold, tie by id) and viewport (Thumb_Zone 0.05/0.95 W, 0.45/0.95 H, 64 min, bottom/top Δy signs, margin 8) match the criteria text I read. Not verified: the full pruner bridge selection (l.120-237) and `placeTapTargets` repositioning.

## Decision 3: spec ambiguities in Req 6 to 9 (choose a reading; add no new rule)

1. Req 7.6 says replace every simple path with "a single bridge edge", Req 7.7 selects one path per ordered pair. Reading: one bridge per ordered pair of kept nodes (7.7 governs). Matches TS and Property 20.
2. Req 6.6 dock band 0.75H-0.95H versus Thumb_Zone 0.45H-0.95H (8.7). Reading: both hold; the dock lies inside the Thumb_Zone and 64 dp controls are placed in the dock band.
3. Req 6.6 "critical entity" and 6.7 "top 2 entities": undefined. Reading: the entity with `is_anomalous` true, else the first entity (as TS does).
4. Req 6.7 "primary `source_title`": reading: first `provenance_ledger` entry (as TS).
5. Req 8.4/8.5/8.6 candidate translations and tie-break: the spec lists Δy for each occluding pair; Property 21 says "candidate set". Reading: the set is {0} plus every per-pair Δy; ties prefer smaller |dy|, then prefer larger dy (as TS). Fix this in the fixtures.
6. Req 8.1 "currently pulsed" node: reading: the primary node of the pruned graph (`primaryNodeId`).
7. Req 9.10 versus 9.12/9.13/9.14: reading: gating (mute, volume 0, DND, Deep Audit setting, `system_error`) is applied first, a discarded cue does not update the last-played cue for its `message_id`.
8. Req 9.9 "first sample within 5 ms" has no defined clock start on Android; reading: from entry of the cue handler to `AudioTrack.write` of the first sample, measured in 25.8.
9. Req 9.8 with PROMPT_HITL 93.3 ms tones: 3 x 93.3 = 279.9 ms, within ±1 ms of 280; use 280/3 ms as the TS port does.
10. Req 6.12 "only the Pin for Desk control" on visual cells: reading as TS does (Pin remains, approve removed).
11. Req 6.10 "node badges from node `epistemic_type`": TS compile does not emit node badges; reading: the Kotlin plan puts the colour on each node in `PRUNED_FLOW`/DAG props.

Recommendation: adopt the readings above and record them as a comment block in the fixture README so the Verifier and Builder share one reading.

## Chosen decisions
User answer: 1B, 2B, 3 adopt, plus TS-port gap option (i).

### Fixtures (1B)
The Verifier (25.3) writes the fixtures from Req 6-9 and D-4 only. It never runs or reads `src/` or the TS port. Location: its locked dir `tests/properties/android/25.3/fixtures/render/`. Shape: `{input:{csp,render_cell,viewport,settings}, expected_plan}`. The path deviation from design (`tests/unit/fixtures/render/`) is accepted; record it for a later design amendment. The plan's separate Builder "fixtures" step must NOT write any `expected_plan` or fixture JSON. At most it adds the README pointer and the 11 adopted readings in `tests/unit`, or it is dropped.

### Differential (2B)
The Kotest Property 22 test generates inputs and runs the TS port in one batched `npx --no-install tsx` child process per property. It compares canonical JSON and also checks both ports against the fixtures. A missing node/tsx must fail, never skip.

### TS-port gap (option i)
The Builder in 25.4 also extends the TypeScript port in `src/desktop`. It adds a thin D-4-shaped entry: `compile(csp, cell, viewport, settings)`, `prune`, `resolveCamera`, `placeTapTargets`, `activeSurfaces`, `statusColour`, plus canonical JSON. It implements the GLANCEABLE_MOBILE and DEEP_AUDIT_MOBILE cells and aligns the plan shape (`rect`, `camera`, `pulseNodeId`). The existing desktop React views must keep working. After touching `src/desktop`, re-run desktop vitest, tsc and eslint, and re-run through the `capme_step.py` adapter (pre then post) the gates of earlier desktop Tier 2 tasks whose locked harness imports the changed modules. Report which ones.

### Ambiguities (3)
Adopt all 11 readings in "Decision 3" above, and record them in the fixture README so the Verifier and Builder share them.
