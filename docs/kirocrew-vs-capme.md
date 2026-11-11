# CAPME vs Kiro Crew: overlap, differences, and what to do

Date: 2026-11-11

## How this was produced, and its limits

Read for CAPME: `product.md` and `structure.md` steering, the requirement headings in `requirements.md`, `docs/decisions/0001-*.md`, `docs/kiro-writeup-draft.md`, the `src/capme/` tree.

Read for Kiro Crew: the public docs (kiro.dev/docs/crew, the Apps page), the GitHub README, `docs/architecture/overview.md`, and the local agent configs in `~/.kiro/agents/` and the file listing of `~/.kiro/crew/`.

NOT VERIFIED: I did not read Crew's source, did not run it, and did not build a Crew App. Every statement about Crew below comes from its documentation. Where a claim depends on how Crew behaves at runtime, it is marked.

Rough project state (counted by grep, not by the gate): about 8,900 lines under `src/capme/`, 57 Python test files, 37 commits, 24 task checkboxes ticked and 39 unticked in `tasks.md`.

---

## 1. What each one is

**CAPME** is a presentation engine. The LLM does not write prose. It emits a schema-validated Canonical Semantic Payload (CSP). A deterministic Presentation_Compiler turns each CSP into output that fits the user's cognitive mode (kinetic, glanceable, deep audit) and device (phone or desktop). Truth-bearing content (derivations, provenance, conflicts) is computed by deterministic code and calibrated classifiers, not by the LLM. It is a product with end users and a real-time voice path.

**Kiro Crew** is a persistent agent platform. A single Gateway process (asyncio, Python) sits in front of `kiro-cli` (the agent runtime, over ACP). It adds many concurrent sessions, memory across sessions, cron jobs, a Task Runner, lessons learned from corrections, a PreToolUse security gate, and surfaces: web dashboard, desktop app, CLI, and chat channels (Slack, Discord, Telegram and others). An App Kit lets third parties package agents, skills, MCP servers, cron jobs, dashboard pages and backend processes.

One line: CAPME decides how an answer is shown and what may be claimed as true. Crew decides who works on a task, when, with what memory, and under what permissions.

---

## 2. Where they overlap

| Area | CAPME | Kiro Crew | Real overlap? |
|---|---|---|---|
| Cross-session memory | L1 to L4 tiers (in-process, Room, SQLite WAL, SQLite FTS5), Req 20 | Memory store with FTS5 and in-process embeddings, daily history, lessons | Partial. Both use SQLite and FTS5. The purposes differ (see 3). |
| Learning from the user | Feedback routing, L1 to L5 self-evolution, calibration question budget (Req 17, 18, 19) | Lessons extracted from corrections, skills from repeated patterns | Partial. CAPME learns presentation preferences. Crew learns agent behaviour. |
| Hooks and gating | PreToolUse guard, PreTaskExec and PostTaskExec hooks, tamper check (Req 24) | PreToolUse gate, HookManager, two-level governance ceiling | Real, but CAPME's hooks serve its verification pipeline only. |
| Multi-agent roles | Verifier, Builder, Vanilla, Arbiter agents with a one-way information barrier | Subagents (`spawn_run`), per-job agents, TaskRunner steps | Real at the mechanism level. |
| Task decomposition | Kiro workflow recipe per Tier 2 task | TaskRunner: spec, decompose, execute, retry, replan, checkpoint | Real. Both were tried for the same job. |
| Kiro-native config | `.kiro/steering`, `.kiro/agents`, `.kiro/workflows`, `AGENTS.md` | Reads project steering and agent configs (per its steering page; not run here) | Shared base, so nothing is lost by choosing either. |
| Secrets and security | Req 23, no secrets in files | Audit log, token signing, security events, trust tiers | Generic overlap. Neither depends on the other. |
| Dashboard | Desktop_Client (React, Vite) | Dashboard (React, Vite) | Same stack, different content. |

The honest reading: the overlap is mostly in the infrastructure around the product (memory plumbing, agents, hooks, task running), plus the verification pipeline that you built to prove CAPME's correctness. It is not in what CAPME is for.

---

## 3. Where they differ (and why the overlap is shallower than it looks)

1. **Memory has a different job.**
   Crew memory exists to put useful context into an LLM prompt. CAPME's Continuity_Ledger and tiers hold truth-bearing records with provenance and bi-temporal conflict detection (Req 12, 14), and an Epistemic Firewall keeps preference learning from changing truth (Req 17). Crew's lessons are free-form and LLM-consolidated. They are not built to meet that guarantee.

2. **Learning is constrained in CAPME, open in Crew.**
   CAPME states "presentation preferences can be learned; truth-bearing content changes only through calibration." Crew's self-evolution is designed to change agent behaviour broadly.

3. **Determinism.**
   CAPME's core (Presentation_Compiler, Belnap aggregation, Allen interval logic, the Mutation_Risk_Gate) is deterministic code with property tests. Crew is an LLM orchestration layer. Its value is autonomy, not reproducibility.

4. **Real-time path.**
   CAPME has a voice and audio loop (Pipecat, Silero VAD, Whisper, Kokoro, SmallWebRTC), a WebSocket Wire_Protocol, earcons, thumb-zone layout, an Android app, and a classifier (Jev, `tev1` on Ollama) with latency budgets (Req 15.15). Crew is a chat-and-task system. Nothing in its docs covers any of these.

5. **Clients.**
   CAPME ships its own Android app (Kotlin, Compose) and a purpose-built desktop client. Crew's surfaces are generic chat surfaces.

6. **Unit of work.**
   Crew's unit is a session or a task run. CAPME's unit is one request turned into one CSP and one rendering.

7. **Verification methodology.**
   Hardened-versus-vanilla verification (Req 24 to 26) is a first-class deliverable of this project. Crew has no equivalent in its documentation.

8. **Runtime dependency.**
   Crew requires `kiro-cli` installed and signed in, and its Gateway on the host. CAPME's runtime needs only an LLM provider behind its own interface (Anthropic by default). Putting CAPME's request path behind Crew would add that dependency to every user turn. Whether it adds noticeable latency is NOT YET MEASURED.

9. **Maturity and ownership.**
   Crew is maintained by the Kiro team, has installers, auto-update, a signed release process and a documented security model. That is a large amount of infrastructure you would otherwise have to write. CAPME is yours, with 24 tasks done and 39 open.

---

## 4. Options

### A. Continue CAPME as it is
Pros: the product is distinct, the spec is coherent, a large part is already built, nothing in the core depends on a platform you do not control.
Cons: you keep maintaining infrastructure that Crew already has (cron, task running, multi-session memory) if you ever need it.

### B. Rebuild CAPME on top of Kiro Crew
What it would mean: CAPME becomes a Crew App (agents, skills, MCP server, a backend process behind `/apps/{name}/api/*`, a dashboard page).
Pros: free multi-surface access (Slack, Telegram and so on), memory, scheduling, installer and update path.
Cons:
- CAPME's differentiators do not map onto any Crew extension point I could find: the Presentation_Compiler, voice loop, Android app, Wire_Protocol and Epistemic Firewall would all live in the app's own backend. You would be porting, not reusing.
- Crew's memory and lessons would sit beside CAPME's tiers, not replace them, because they do not give CAPME's guarantees. You would end up with two memory systems.
- The real-time voice path would be mediated by a gateway built for chat.
- You would lose the Req 24 constraint that hooks make no LLM calls, because Crew's hook model is different (NOT VERIFIED beyond the docs).
- Much of the work already done would be redone. Time left is the constraint if this is for a deadline.

### C. Continue CAPME and use Crew around it (recommended)
Do not move the product. Use Crew where it is strong:
1. **As a development and operations layer.** Cron for the on-demand mutation report, heartbeats for the `tev1` and Ollama health, and notifications. This is the only part where your repo and Crew solve the same problem, and it does not touch the product.
2. **As an optional channel later.** A thin Crew App (a skill plus an MCP server that calls CAPME's REST API) would let CAPME be reached from Slack or Telegram. This is cheap, reversible, and does not change the core.
3. **As a comparison for the write-up.** The project already has a "Crew" section in `docs/kiro-experiments/surfaces-checklist.md` marked "nothing was run". This document can replace that gap.

---

## 5. Recommendation

Continue with CAPME. Do not rebuild it on Kiro Crew.

Reasons, in order of weight:
1. The overlap is in plumbing. CAPME's value (deterministic presentation, epistemic guarantees, a real-time voice path, native clients) has no counterpart in Crew, so building on Crew would not save the hard parts.
2. Crew's memory and learning are intentionally open-ended, which conflicts with CAPME's rule that truth-bearing content changes only through calibration.
3. Moving now would restart a project that is already well along, and would add a dependency on `kiro-cli` and a gateway to every user request.
4. Crew is still a good complement (option C), at low cost.

Conditions under which I would change this advice:
- If your real goal shifts from "a presentation engine" to "a personal agent that reaches the user on many channels", Crew is the better base and CAPME would be one app inside it.
- If a test shows the Crew App route can carry the voice and Wire_Protocol path with acceptable latency, option B becomes cheaper than I assumed. That test has not been done.
- If you must cut scope sharply, drop the generic infrastructure first (cron, task running, anything you would write only to match Crew), not the presentation core.

## 6. What to do next, if you accept option C

1. Keep `tasks.md` as the plan. No change to the spec.
2. Do not add any feature that only reproduces a Crew capability (scheduling, channel adapters, generic task running).
3. Optional, about an hour: install Crew, check whether it picks up this repo's `.kiro/steering` and `AGENTS.md`, and record the result in `docs/kiro-usage-log.md`. This answers the open item in the surfaces checklist and gives you real data instead of docs-only claims.
4. Optional, later: a minimal Crew App wrapping CAPME's REST API, only after the core tasks are done.

## 7. What I could not determine

- Whether Crew's Task Runner or hooks can enforce the Verifier-to-Builder information barrier as well as your current setup. Docs only.
- Memory and CPU cost of running the Crew Gateway next to Ollama with `tev1` on this 15 GiB machine. NOT YET MEASURED. Your `memory-budget` rule applies: `tev1` alone peaks near 6.5 GiB, and each Kiro session adds 0.4 to 0.6 GiB.
- Whether the project has a deadline or a judging format that rewards using Crew. I inferred a hackathon from `kiro-writeup-draft.md` ("Kiroween write-up"). If so, showing CAPME plus a small Crew integration may score better than either alone, but that is a judgement, not a measurement.
