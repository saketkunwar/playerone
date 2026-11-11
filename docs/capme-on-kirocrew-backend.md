# CAPME as the presentation layer for Kiro Crew

Date: 2026-11-11
Audience: the CAPME author. Builds on `docs/kirocrew-vs-capme.md`; it does not repeat that study.

## 0. How this was produced, and its limits

Read for CAPME: `docs/kirocrew-vs-capme.md`, `pre-plans/Capme/CAPME-ARCH-SPEC-v1.1.md`, `pre-plans/Capme/capme-systemine.md` (first 200 lines), and these files under `src/capme/`: `rest.py`, `sessions.py`, `llm/provider.py`, `hitl/gate.py` (head), `deskhitl.py` (head), `ledger/ledger.py` (signatures), a directory listing of every package.

Read for Kiro Crew (v0.12.1, local install): `apps.md`, `mcp-apps.md`, `inbound-webhooks.md`, `cron-and-scheduling.md` (first 140 lines), `subagents.md` (first 120 lines), `memory-and-learning.md`, `agent-questions.md`, `session-ledger.md`, `work-ledger.md` (first 90 lines), `session-control.md` (first 100 lines), `crew-members.md` (Bots; whole file, added in revision 2), `work-ledger.md` lines 84 to 114 and 245 to 275 (acceptance kinds and verdicts), `steering-and-hooks.md` (headings and the hook events), `configuration.md` (greps), plus `kirocrew --help`, `kirocrew app --help`, `kirocrew chat --help`, `kirocrew run --help`, `kirocrew status`.

Tags used below:
- **VERIFIED (docs)**: stated in the local Crew docs listed above.
- **VERIFIED (cmd)**: seen in command output on this machine.
- **VERIFIED (code)**: seen in CAPME source.
- **NOT VERIFIED**: inferred, or not in anything I read. I did not run a Crew integration, did not read Crew source, and did not read the App Kit docs (they live in the Crew GitHub repo, not in the package).
- **NOT MEASURED**: a number nobody has taken yet.

Two facts about CAPME's current code matter for the plan:
- `src/capme/feedback/` and `src/capme/evolution/` contain only `__init__.py` (VERIFIED (code)). Feedback routing and the L1 to L5 learning layers are spec only. Every "learning" row below is a design statement, not a statement about running code.
- `rest.py` exposes only `GET /api/status` (VERIFIED (code)). Its docstring says ledger, calibration, policy and interaction endpoints belong to later tasks.

---

## 1. Goal and architecture

### 1.1 The framing

CAPME is the **presentation layer** in front of Kiro Crew as the **agent backend**.

- CAPME owns what the user sees and hears: the CSP schema, the deterministic Presentation_Compiler, the three cognitive modes, device cells, earcons, thumb-zone layout, and the Pin for Desk UI.
- Kiro Crew owns the long-running agent machinery: sessions, memory, scheduling, background workers, and tool approval for its own agents.

Same system as the earlier brief ("Crew as CAPME's backend runtime"), seen from the front.

The earlier study (`kirocrew-vs-capme.md`) recommended against rebuilding CAPME on Crew. That still holds. This doc does not move the product. It defines a thin seam so Crew can do the work that is not on the user's request path.

### 1.2 Picture

```
 Clients (Android, Desktop, voice)            <- presentation layer: CAPME
   |  WebSocket Wire_Protocol / REST
 CAPME backend (FastAPI)
   |-- CSP_Pipeline  --> LLMProvider (Anthropic today)      [hot path, stays]
   |-- Epistemic verifier, Belnap/Allen, Mutation_Risk_Gate [stays]
   |-- Continuity_Ledger, memory tiers L1-L4 (SQLite)       [stays: source of truth]
   |-- REST + MCP seam  <------------------------------+
                                                       |
 Kiro Crew gateway (127.0.0.1:5476)                    |    <- agent backend
   |-- cron (script jobs: zero LLM tokens) ------------+
   |-- agents + MCP tools (capme-mcp, stdio) ----------+
   |-- subagents / workers (spawn_run)
   |-- `capme` Bot (later): private memory, goals/KRs, check-ins, Dashboard tab (4A)
   |-- Crew memory, lessons (operator-side only)
   |-- dashboard, Slack/Telegram (notifications)
```

### 1.3 Stays in CAPME vs moves to Crew

| Stays in CAPME | Why |
|---|---|
| CSP schema and validation | The contract between model and compiler. |
| Presentation_Compiler, mode detector, earcons, Wire_Protocol | Deterministic, property-tested, latency-bound. |
| CSP generation call (`LLMProvider`) | Hot path. See 3 and 5. |
| Epistemic verifier, Belnap/Allen, derivation, conflicts | Truth-bearing. |
| Mutation_Risk_Gate (`hitl/gate.py`) | Pure function, no model call (Req 13.6). |
| Continuity_Ledger and memory tiers (data) | Provenance and bi-temporal records. |
| Affect estimator and raw signals | Must stay on device. |
| Voice loop (Pipecat, Whisper, Kokoro) | Real-time. |

| Can move to / be backed by Crew | Why |
|---|---|
| Scheduling (desk-review digest, health checks, mutation reports) | Crew cron already exists. |
| Background workers for slow offline batch work | `spawn_run` and the work ledger. |
| Operator-side memory and lessons | Crew's own agents remember the operator's working preferences. |
| Human approval for Crew-side agent actions, and notification delivery | Dashboard `ask_question`, Slack/Telegram channels. |
| Multi-session orchestration of dev and ops work | Conductor/worker sessions. |

---

## 2. Which CAPME parts are NOT just presentation

"Presentation layer" is a fair headline for the client side. It understates the backend. These parts look like they sit next to the UI, but they carry guarantees. They must stay in CAPME code, and Crew must not be able to change them.

| Part | Why it is more than presentation | Rule for the Crew seam |
|---|---|---|
| L5 truth gate (`audit_claims`, `EpistemicDerivation`, `provenance_ledger`, `overall_confidence`) | Calibration only (isotonic/Brier). Disconfirming evidence and `CONFLICT_DETECTED` must never be suppressed by learning (spec 5.5). | Crew gets read-only tools. No Crew tool writes to L5 or to calibration state. |
| Epistemic verifier (Jev-Core `Bool`/`Choice` over claim and span) | Assigns derivation type and span confidence. Strips invalid citations. | Runs inside CAPME before a CSP exists. Crew sees the verified CSP, never an unverified draft. |
| Deterministic safety gates (`Mutation_Risk_Gate`, `HIGH_CRITICAL` handling, `selectStance` guards) | Zero tolerance for probabilistic error. `route` takes no affect or mood input (VERIFIED (code), `hitl/gate.py` docstring). | Crew never decides approval of a CAPME state mutation. At most it relays the question. |
| On-device affect estimator | Spec 4.3: raw signals stay on the device and are not stored. | Only the derived `AffectEstimate` (4 floats plus confidence) may cross to the backend, and nothing from it goes into a Crew prompt unless you decide so (see 5). |
| Feedback Epistemic Firewall (`CORRECTNESS` never teaches stance, `PRESENTATION` never changes selection) | Cross-channel contamination guard (M-4). | Router stays in CAPME. Crew sees only staged candidates after routing. |
| Continuity_Ledger state machine (`PINNED_UNRESOLVED`, `SUPERSEDED`, transitions) | `TransitionRejected` and write-failure handling are correctness logic (VERIFIED (code), `ledger/ledger.py`). | Crew reads, and requests transitions through CAPME endpoints that apply the same rules. |

Rule of thumb: if a bug here could make the system claim something false, hide a conflict, or approve a mutation, it stays in CAPME.

---

## 3. Mapping table: CAPME subsystem to Crew feature

Verdict meanings: **good** = Crew can back it with low risk. **partial** = Crew helps around it, CAPME keeps the core. **keep** = stay in CAPME.

| CAPME subsystem | Crew feature that could back it | Verdict | Why |
|---|---|---|---|
| CSP generation (`csp/pipeline.py` via `LLMProvider`) | A Crew agent session as an `LLMProvider` implementation | **keep** (hot path), partial for Mode 3 desk | Docs show no synchronous request/response API for a session. Webhook turns are fire-and-forget; the answer goes to notifications (VERIFIED (docs), `inbound-webhooks.md`). `kirocrew chat -m` is a single non-interactive message (VERIFIED (cmd)), but its streaming and latency are NOT VERIFIED and NOT MEASURED. CAPME streams deltas through `stream_scanner`; a subprocess call would lose that. |
| Epistemic verifier | None | **keep** | Deterministic code plus calibrated classifier. A free-form LLM agent is the wrong tool. |
| Continuity_Ledger / Pin for Desk (store) | None for storage. Cron for the review prompt. | **keep** store, **good** for scheduling | Crew's session ledger is one session's own state, with no dashboard page (VERIFIED (docs), `session-ledger.md`). The work ledger is keyed by work item for conductor/worker flows. Neither has provenance or bi-temporal semantics. |
| Desk-review digest ("Three policy adjustments staged today") | Cron script job + `ctx.notify` | **good** | Spec 5.4 rule 7 wants an end-of-day desk prompt. Script crons bypass the LLM (VERIFIED (docs), `cron-and-scheduling.md`). |
| HITL gate | `ask_question` (dashboard), channels, PreToolUse hook | **keep** gate, partial for delivery | `ask_question` blocks up to a fixed 30 minutes and is dashboard-only (VERIFIED (docs), `agent-questions.md`). CAPME's approval timeout is 60 s (`APPROVAL_TIMEOUT_S`, VERIFIED (code)) and Mode 1 approvals are voice. Crew approvals govern Crew agents' tool calls, not CAPME state mutations. |
| Feedback router | None | **keep** | System-1 classifier, under 25 ms, on device or local. Not an agent job. |
| L1 stance bandit (fast online, ~10 ms) | None | **keep** | Latency and determinism. |
| L2 selection/salience (slow offline batch, SECE/TextGrad) | `spawn_run` workers + cron trigger | **good** (orchestration), **keep** (activation gate) | Long, parallel, LLM-heavy, replay-validated. Workers propose; CAPME's replay harness decides activation. Subagent default timeout is 3 hours (VERIFIED (docs), `subagents.md`). |
| L3 knowledge model consolidation | Cron trigger for a CAPME job | **partial** | The local, human-editable JSON graph with forgetting curves is CAPME data. Crew only schedules it. |
| L4 prompts/exemplars (periodic, versioned) | Worker generates candidates | **partial** | The counterfactual regression suite (conflict disclosure, word caps) is the gate and stays in CAPME. |
| L5 truth layer | None | **keep** | Never learns preferences. Never writable by an agent. |
| Memory tiers L1 to L4 | Crew memory (Memory V2 SQLite + embeddings) | **keep** | Different job: Crew memory feeds an LLM prompt; CAPME tiers hold truth-bearing records. Two stores, deliberately. Use Crew memory only for the operator's working context. |
| Affect estimator | None | **keep** | Privacy: raw signals stay on device. |
| Voice (Pipecat, Whisper, Kokoro, SmallWebRTC) | None | **keep** | Real-time loop. Crew is chat and task oriented. |
| Jev classifier health, mutation reports, nightly property tests | Cron command/script jobs | **good** | Already named as the safe use in the earlier study. |
| Dev work on CAPME itself (tasks.md items) | Workers + work ledger, `kirocrew run` | **good** (dev side) | Not runtime. Mentioned for completeness. |
| Operator's durable agent (private memory, narrative of decisions) | A CAPME **Bot** (section 4A) | **good** (narrative), **keep** (data) | Own memory store, standing thread (VERIFIED (docs), `crew-members.md`). Authoritative preference data stays in CAPME L2/L3. |
| Targets: Mode 1 headline words, expand-rate | Bot goals and key results | **good**, with a guard KR | Key results are numbers recorded by the Bot after you confirm them on a card (VERIFIED (docs)). CAPME computes the numbers. |
| "Three policy adjustments staged today" / weekly policy review | Bot check-ins (daily, weekly, monthly) and heartbeat | **good** (prompt and report), **keep** (the policy diff data) | Reports saved as artifacts with a notification (VERIFIED (docs)). Cadence is fixed to those types; heartbeat is 30 min at the fastest. |
| Policy Evolution Diff Drawer / Continuity Ledger operator view | Bot Dashboard tab | **partial** | A page the Bot publishes itself (VERIFIED (docs)). Interactivity and data access from that page are NOT VERIFIED. The real drawer stays in the Desktop_Client. |
| L2/L4 offline batch supervision | Bot dispatching workers (`session_create`), work ledger | **good** (orchestration), **keep** (gate) | Acceptance kinds include no "run this command" (VERIFIED (docs)). The regression suite must run as CI on a PR (`pr_checks`) or inside CAPME. |
| Channel access (Slack, Telegram) to CAPME | Crew channels + an agent calling `capme-mcp` | **partial** | Reaches the user, but output would be plain chat text, not CSP-compiled. Fine for desk review, wrong for Mode 1. |

---

## 4. Integration options

Facts that shape all options (VERIFIED (docs) unless noted):
- Gateway binds loopback by default, dashboard port 5476 (VERIFIED (cmd), `kirocrew --help`).
- `POST /api/hooks/agent` is the documented inbound call. It returns `{"status":"accepted"}` and delivers the answer to notifications. Limits: 256 KiB body, 6 concurrent turns, one running turn per `sessionKey`, HMAC signing required by default for new tokens, and the turn is unattended.
- Cron `script` jobs run a Python function with `ctx.message`, `ctx.call_tool(server, tool, args)` and `ctx.notify(...)`. No LLM tokens used.
- MCP servers are added through Customize > Connections > MCP Servers or `~/.kiro/settings/mcp.json`. The agent config is generated; do not hand-edit it.
- Apps run in the gateway process with Crew's privileges. A third-party app is refused until the user grants it trust. There is no sandbox around app code.

| | A. `capme-mcp` MCP server + cron script jobs | B. CAPME packaged as a Crew App | C. Crew session as CAPME's `LLMProvider` | D. Webhook callbacks (CAPME to Crew) |
|---|---|---|---|---|
| Direction | Crew calls CAPME | Crew hosts CAPME pieces | CAPME calls Crew | CAPME pings Crew |
| What it gives | Crew agents and crons read CAPME state through narrow tools | Install, enable, dashboard page, bundled agents/skills/crons | Crew runtime generates CSP | Event-triggered agent turns (e.g. "batch finished") |
| Hot path impact | None | None if only wrapping | Direct. Adds Crew to every turn. | None |
| Needs sync answer from Crew | No | No | **Yes. No documented API.** | No, by design |
| Effort | Small | Medium. App Kit fields NOT VERIFIED (docs not read) | Medium, risky | Small |
| Risk | Tool surface must be read-only | Runs with gateway privileges; trust grant; packaging lock-in | Latency, streaming loss, `kiro-cli` dependency on every turn | Result invisible to caller; 6-turn cap |
| Reversible | Yes | Mostly (disable, uninstall keeps data) | Yes, behind the existing Protocol | Yes |

### Recommendation (revised): MCP server + cron first (A), webhooks for triggers (D), then a CAPME Bot on top (section 4A). B later as packaging. Do not do C yet.

The Bot is not a fifth option next to A to D. It is a layer that needs A underneath: the Bot reads CAPME only through the `capme-mcp` tools, and its numbers come from them. Build A, prove it for a week, then add the Bot.

Reasons for A and D first:
1. A is the only option with a clean, documented, synchronous-enough path in both directions: `ctx.call_tool` from a cron, and MCP tools for an agent. It keeps the read-only boundary in your code.
2. A touches nothing on the request path, so Mode 1 latency and L5 determinism are unaffected.
3. D fills the one gap A has (CAPME pushing an event to Crew). Its fire-and-forget contract fits "tell the operator the batch finished". It does not fit "give me a result".
4. B is a packaging step over A. Its value is a dashboard page and one-click enable. Its cost is running CAPME code inside the gateway's trust boundary. Defer until A works.
5. C is blocked by a missing fact: no documented sync session API, and no measured latency. `LLMProvider` is a clean seam (`stream`, `complete_text`), so C can be tried later as a separate provider class without touching the pipeline.
6. The Bot comes after A because it adds judgment, memory and credit cost on top of data it can only get through A's read-only tools. Starting with a Bot and no tool boundary would push you toward pasting CAPME state into its chat, which breaks the L5 and privacy rules (4A.7).

Risks of the recommendation:
- Tool surface creep. Each `capme-mcp` tool is a new way for an LLM to touch CAPME state. Keep v1 read-only.
- Two memories. Operators may expect Crew's lessons to change CAPME behavior. They will not, by design.
- Credentials. CAPME uses a bearer token (`CAPME_BEARER_TOKEN`, VERIFIED (code)). The MCP server needs it; store it in Crew's secrets vault rather than in `mcp.json` (vault exists per `configuration.md`/`secrets-vault.md`; how an MCP env var references it is NOT VERIFIED).
- Gateway availability. If Crew is down, desk digests stop. CAPME must work with Crew off.

---

## 4A. A CAPME Bot: the operator's durable agent

A Kiro Crew **Bot** (older docs: mate, crewmate) is a named assistant you keep: a name, a workspace, its own memory store, an agent template and a default model, with one standing thread (VERIFIED (docs), `crew-members.md`). This section covers how a Bot named `capme` could serve CAPME. It sits on top of option A. It is not on any user request path.

### 4A.1 What a Bot is, from the docs

| Fact | Status |
|---|---|
| Creating a Bot allocates its own memory store. The store cannot be repointed or shared with another Bot (`--memory-store` refuses). | VERIFIED (docs) |
| One durable, pinned thread per Bot. Same thread after restart. Kept out of the Sessions list. | VERIFIED (docs) |
| Side panel has a **Dashboard** tab ("the page the Bot publishes itself") and a **Files** tab (its workspace). | VERIFIED (docs) |
| Profile card tabs: Profile, Schedules, Sessions, Goals. Notes open read-only from Profile. | VERIFIED (docs) |
| Goals, key results (milestones), check-ins and heartbeat exist, each needing your confirmation on a card. | VERIFIED (docs) |
| The goal record is stored where nothing the Bot runs can read or change it. The Bot changes goals and key results only through a card you press. | VERIFIED (docs) |
| `update_self` lets a Bot rename itself, change its description and its face. Not tools, not memory, not template. | VERIFIED (docs) |
| New Bots start as the built-in worker template `kirocrew`. Other templates are refused at creation. Tools, MCP servers and skills are added in its editor or by a card the Bot raises (the card flow is a preview, off by default). | VERIFIED (docs) |
| A Bot hands longer work to a **worker**: a session opened with `session_create`, running on the Bot's memory and workspace. | VERIFIED (docs) |
| A Bot can be routed to by `select_crew` / `route_crew` triggers, or by name with `spawn_run(crew="<name>")`. | VERIFIED (docs) |
| A cron can be bound to a Bot. | Partly VERIFIED (docs): `cron-and-scheduling.md` mentions "a cron bound to a Bot" only in a refusal rule. Setup steps NOT VERIFIED. |
| Slack/Telegram access to a Bot thread. | NOT VERIFIED. The Slack doc I searched names templates (`!ta`), not Bots. |

### 4A.2 A `capme` Bot with private memory and goals

Role: the operator's durable agent for running CAPME. It remembers the operator's decisions and reasons, and it watches a few numbers.

What its memory should hold, and what it should not:

| Put in Bot memory (narrative, pointers) | Keep in CAPME (authoritative data) |
|---|---|
| "Operator rejected 3 to 4 nodes on mobile Mode 2 on 11-12, reason: wanted fewer." | Policy entries, `pinned_by_user` rules, bandit state (L1/L2). |
| Stated-vs-revealed notes in words ("says terse, expands 8 of 10"), with the CAPME policy version id. | The divergence ratio and the event log that produced it. |
| Where `M_know` was last reviewed, what the operator corrected. | `M_know` itself: the local human-editable JSON graph with forgetting curves. |
| Why a Policy Evolution Diff entry was reverted. | The diff entries and the `[Revert]` action. |

Why this split: Bot memory is LLM-consolidated and injected into prompts (VERIFIED (docs), `memory-and-learning.md`). The spec wants `M_know` and policy to be inspectable, editable and deterministic. Two copies of the data would drift. Pointers and reasons are safe to duplicate; values are not.

Goals and key results (VERIFIED (docs) for the mechanism: the Bot proposes key results on one card, you confirm, the Bot records readings as a number or a note up to 120 characters):

| Key result | Reading comes from | Note |
|---|---|---|
| Share of Mode 1 turns with headline over 28 words: 0 percent | A `metrics_summary` tool on `capme-mcp` (new, read-only) | The 12 to 32 word corridor and the 15 s cap are CAPME invariants (spec 2.2, 5.5). They are enforced in code, not "reached" by the Bot. The KR watches that enforcement holds. |
| Expand-rate on glanceable diagrams: trend down | Same tool | Pair it with the guard KR below. Without it, the easy way to lower expand-rate is to hide content. |
| Guard KR: conflict disclosure rate stays at 100 percent | Same tool | Spec 2.4 and L5: conflicts are never suppressed. This KR must never be traded against the others. |
| Staged policy changes reviewed within 24 h | Ledger/policy tool | Operator-behavior metric. |

A Bot working toward these goals cannot change policy. It can only propose, through the same path as a human: CAPME validates (L2 replay, L4 regression), the operator approves, CAPME applies.

### 4A.3 Check-ins as the desk review

The Bot's check-ins map to spec 5.4 rule 7 (desk queueing):

| Spec item | Bot feature | Status |
|---|---|---|
| "Three policy adjustments staged today. Keep them?" (end of day) | **Daily Goal Reminder**: the Bot takes fresh readings, then carries on. Shows in chat when it needs a decision. | Daily check-in VERIFIED (docs). Whether the chat message can carry the exact question text, and whether your answer can be relayed to CAPME, depends on tools you give it. |
| Weekly policy review | **Weekly report** on a weekday you pick. Saved as an artifact under `Crewmates/<name>/Reports`, with a notification. | VERIFIED (docs) |
| Monthly review, and "your goals no longer fit" | **Monthly review**. May put a card in chat proposing new goals or key results. Nothing changes until you press it. | VERIFIED (docs) |
| Between check-ins: look for what can move forward | **Heartbeat**: wakes every 30, 60, 120 or 240 minutes, works quietly, uses credits per wake, skipped while the chat is busy. | VERIFIED (docs) |

All check-ins are off by default, need a goal first, share one time of day, and are turned on only by you. They do not appear on the Schedule page (VERIFIED (docs)). The Bot asks for them through a card (`set_check_ins`).

Spec constraint: calibration questions are blocked while Arousal above 0.55, Frustration above 0.40 or Urgency above 0.60 (spec 5.4 rule 7). Crew knows none of that. The check-in fires on the clock, not on the operator's state. So the Bot's prompt should be a desk-side summary only. Any in-the-moment question stays in CAPME, where the budget (2 per day) and the affect gate live. Make the Bot read the staged list from CAPME and never ask a calibration question itself.

### 4A.4 Bot Dashboard tab as a home for the Policy Evolution Diff and ledger view

The Bot can publish a page in its Dashboard tab (VERIFIED (docs)). It can offer to build one around its goal with a card (`offer_dashboard_page`, VERIFIED (tool description): the user says yes, the Bot is woken to write it).

Use it as a **read-only ops view**:
- Staged and applied policy changes with reason and version id.
- Unresolved Continuity_Ledger pins.
- The four KR readings.

Not verified, and decisive for how far you take it:
- What the page can render (static HTML only, or scripts) and whether it can call a local HTTP endpoint. NOT VERIFIED.
- Whether a button on that page can send a command (`[Revert]`, approve) back. NOT VERIFIED.

Safe pattern until known: the Bot or a cron writes a snapshot (no token in the page), and every action stays in CAPME's own Desktop_Client. Do not embed `CAPME_BEARER_TOKEN` in a published page. The real Policy Evolution Diff Drawer with 1-click `[Revert]` (spec 5.4 rule 5) must remain in CAPME. The Bot page is a second window, not the control.

### 4A.5 Bot delegating L2/L4 batch work to workers

Flow (VERIFIED (docs) for each Crew piece; the CAPME side does not exist yet because `evolution/` is empty):

1. Cron or the Bot's check-in starts a batch. CAPME exports a replay set and candidate schema (CAPME code).
2. The Bot opens workers with `session_create`. Workers run on the Bot's memory and workspace with the worker toolset plus what you added. A worker reports with `work_report` and reads its item with `work_brief` (these two tools exist in this very worker session; observed).
3. Workers write candidate salience weights (L2) or candidate prompts and exemplars (L4) as files in the workspace.
4. CAPME validates. Crew does not.

About the work ledger as the L4 regression gate. Read this carefully, because it limits the idea:

- The ledger records items with an acceptance condition set before dispatch. Five kinds exist: `pr_checks`, `pr_merged`, `edition_check`, `file`, `human_approval` (VERIFIED (docs)).
- There is **no** "run this command" kind. The docs say "the tests pass" is expressed as `pr_checks` on the PR that carries the work, so CI's verdict is the one that counts (VERIFIED (docs)). A `file` condition only proves a path exists, not that tests passed.
- A worker's `done` never closes an item. The conductor evaluates the condition and records `pass`, `fail`, `pending` or `refused` (VERIFIED (docs)).
- Whether a Bot's own thread acts as the conductor of a board, or only a `kirocrew-conductor` chat does, is NOT VERIFIED. The docs describe the conductor as a separate agent (Crew Mode).

So the usable design: each L4 candidate is a pull request in the CAPME repo that changes the versioned prompt files. CI runs the counterfactual regression suite (conflict disclosure, word caps). The ledger item's acceptance is `pr_checks` (plus `human_approval` for the operator). That makes CI, not the Bot, the L4 gate. It fits the spec's "blocked by counterfactual regression suite". It also gives a reviewable history for free. Cost: L4 changes become PR-shaped (slow, periodic). That matches the spec's "periodic and versioned".

L2 salience changes need "validated against historical replay before activation". That replay runs inside CAPME. The Bot only reads the result.

### 4A.6 One Bot per operator, or per context

CAPME serves one operator by design (spec 5.4). Recommendation: **one `capme` Bot per operator**.

- CAPME contexts (`MODE_1_KINETIC:RUNNING`, `MODE_2...:DESK`) are policy keys inside CAPME data. They are not reasons to split memory.
- Add a second Bot only for separation of duties. Example: `capme-dev` for building CAPME (tasks, specs) and `capme-ops` for running it. That keeps dev chatter out of the operator's preference narrative. Each Bot costs a session's memory (your earlier figure: 0.4 to 0.6 GiB per Kiro session, NOT re-measured) and credits per heartbeat.

Difference from plain MCP + cron:

| | MCP server + cron script (A) | `capme` Bot (4A) |
|---|---|---|
| LLM use | None (script crons use no tokens) | Every wake, check-in and reply uses the model and credits |
| Judgment | None. Fixed code. | Summarizes, explains, proposes |
| Memory | None | Private store, narrative across weeks |
| Goals and reporting | You build them | Built in: goals, key results, weekly and monthly reports |
| Who confirms changes | Nobody (read-only) | You, on cards, for goals, check-ins, tools |
| Failure mode | Fails loud and simple | Can say something plausible and wrong |
| Determinism | High | Low |

Rule: if a task is "fetch, format, notify", use cron. If it needs "explain why, remember last month, propose a change", use the Bot.

### 4A.7 Limits (hard rules)

1. **No L5 in Bot memory.** The Bot must never store or tune truth claims: `audit_claims`, derivations, provenance, `overall_confidence`, calibration state. Bot memory is LLM-extracted and prompt-injected (VERIFIED (docs)), which is the opposite of "calibration only". Controls: (a) `capme-mcp` exposes no tool that returns claim text or writes L5; (b) a test fails if one is added; (c) the Bot's rules state it (a rule is an instruction, not enforcement, so (a) and (b) are the real controls). Can a Bot thread be set Incognito or Temporary so it writes no memory? Modes exist per session (VERIFIED (docs)); applying them to a Bot's standing thread is NOT VERIFIED.
2. **No raw affect signals.** Never expose them via MCP, never put them in the Bot's thread or workspace. Even `AffectEstimate` values should be aggregated (daily mean) before the Bot sees them. A Bot's thread goes to a model provider (terms NOT VERIFIED), and its memory persists on disk.
3. **Not for Mode 1 live voice.** Heartbeat minimum is 30 minutes. The Bot's thread is an LLM chat with no documented real-time interface. No latency figure is measured. Mode 1 stays on CAPME's own path.
4. **Bot cannot approve CAPME mutations.** Approval is the Mutation_Risk_Gate plus the operator. The Bot may relay a digest only.
5. **No self-expanding tool access.** Tools reach the Bot only through cards you press. Refuse any card that adds a write tool for CAPME state.
6. **Credits and memory.** Heartbeat and check-ins each spend credits (VERIFIED (docs)). Leave heartbeat off until a goal needs it.
7. **Lock-in.** Memory store, goals and reports live in Crew. Keep the authoritative copies in CAPME so deleting the Bot loses nothing true. Deleting a Bot keeps its workspace, memory and chats (VERIFIED (docs)).

---

## 5. Extra power vs what is lost or risky

### Gained
| Capability | Source in Crew | Use in CAPME |
|---|---|---|
| Persistent operator memory | Memory V2, lessons, daily history | Operator-side agents remember how you run CAPME. Not user-facing truth. |
| Cron desk-review digests | Cron script jobs, `ctx.notify` | End-of-day "staged adjustments, keep them?" sent to dashboard/Slack. |
| Background workers for L2/L4 offline batch | `spawn_run`, up to 3 h per task, memory-guarded admission | Parallel salience and prompt-candidate runs against replay data. |
| Multi-session orchestration | Conductor + work ledger | Track a batch with `file` acceptance (an output path exists). Dev-side use is clearer. |
| Approvals for operator actions | `ask_question`, channels, `agent.approval_mode` | "Activate this L2 policy version?" before CAPME applies it. |
| Hooks | PreToolUse gate (the only event that can decide) | Block an agent from calling a CAPME write tool outside an approved window. Fires where Crew consults it; not a guarantee (VERIFIED (docs), `steering-and-hooks.md`). |
| Ops surface for free | Dashboard, notifications, audit | Less infrastructure to write. |
| Durable `capme` Bot with private memory (4A.2) | Bot memory store, standing thread | Remembers why the operator accepted or reverted each policy change, across weeks. |
| Goals and key results with readings (4A.2) | Bot Goals tab, `key_result_progress` | Tracks Mode 1 word-cap compliance, expand-rate and a conflict-disclosure guard without new dashboard code. |
| Weekly and monthly policy reports (4A.3) | Bot check-ins, saved as artifacts | Printable review of staged and applied changes. |
| Desk-review prompt on a clock (4A.3) | Daily check-in, optional heartbeat | "Three policy adjustments staged today" without a CAPME scheduler. |
| Bot dashboard tab as an ops view (4A.4) | Bot Dashboard tab | Read-only view of policy diffs and pins. Interactivity NOT VERIFIED. |
| Bot-led offline batch with PR-based L4 gate (4A.5) | Workers, work ledger `pr_checks` | CI runs the regression suite; the ledger records pass or fail. |

### Lost or risky
| Concern | Detail | Mitigation |
|---|---|---|
| Mode 1 latency (under 15 s speech cap; model call budget well below that) | No Crew number exists. Session spin-up, ACP hop and gateway queue are NOT MEASURED. | Keep CSP generation on `LLMProvider`. Measure before any option-C trial. |
| L5 determinism | An LLM agent with write tools could alter calibration or suppress a conflict. | No write tools to L5. Calibration code runs in CAPME on verified outcomes only. Add a test that asserts the MCP tool list has no L5 writer. |
| L5 must not learn preferences | Crew lessons are free-form, LLM-extracted (VERIFIED (docs)). | Keep Crew memory out of the CSP prompt path. Run any Crew session that touches CAPME data in Temporary mode (reads and writes no memory, VERIFIED (docs)). |
| Privacy | Raw affect signals stay on device. Anything in a Crew prompt goes to the model provider through the agent backend (terms NOT VERIFIED). | Never expose raw signals through `capme-mcp`. Expose `AffectEstimate` aggregates at most, or nothing. Redact with `security/redact.py` before any outbound text. |
| Resource budget | Crew gateway RSS is 1424 MiB now (VERIFIED (cmd)). Subagents are admitted only if 2 GB stays free (VERIFIED (docs)). Your own study cites `tev1` near 6.5 GiB on a 15 GiB box. Combined fit is NOT MEASURED. | Run offline batches when `tev1` is idle. Use `resource_status` before wide spawns. |
| Lock-in | Cron script path, MCP config, app packaging are Crew-specific. | Keep all logic in CAPME functions. The seam holds only thin adapters. |
| Trust boundary | App code runs with gateway privileges. | Prefer A (separate stdio process) over B until you need the dashboard page. |
| Unattended turns | Webhook turns have no approver. | Webhook payloads trigger read-only agent prompts only. |

---

## 6. Step-by-step plan

### Phase 0: no-code measurements (about 1 hour)
- Start the gateway. Run `kirocrew doctor`. Record the result in `docs/kiro-usage-log.md`.
- Time `kirocrew chat -m "reply with ok"` ten times. This gives the first real latency number (NOT MEASURED today). It does not settle option C, because streaming is not covered.
- Record Crew RSS and `tev1` RSS side by side.

### Phase 1: first spike, smallest end-to-end slice
Goal: a daily desk-review digest. Crew cron reads CAPME's unresolved pins and notifies the operator. No agent, no LLM, no write path.

Files and interfaces to create (nothing is created by this doc):

| File | Purpose |
|---|---|
| `src/capme/rest.py` (extend) | `GET /api/ledger/pins?status=PINNED_UNRESOLVED` returning `LedgerEntry.to_wire()` rows. Backed by `ContinuityLedger.unresolved_for_hydration()` (VERIFIED (code), exists). Bearer-protected by the existing middleware. |
| `integrations/kirocrew/capme_mcp.py` | stdio MCP server, one read-only tool `ledger_pending_pins`. Calls the REST endpoint with the bearer token. |
| `integrations/kirocrew/crons/capme_desk_digest.py` | `run(ctx)`: `ctx.call_tool("capme", "ledger_pending_pins", {})`, format a short summary, `ctx.notify(...)`. Raise `Skip()` when empty. |
| `docs/kirocrew-integration.md` (short) | How to register the MCP server and the cron. |

Registration (operator steps; script must live under `~/.kiro/crew/crons/`, the CLI registers it and does not copy it, VERIFIED (docs)):

```bash
cp integrations/kirocrew/crons/capme_desk_digest.py ~/.kiro/crew/crons/
kirocrew cron add "capme-desk-digest" "" --cron "0 18 * * *" \
  --script ~/.kiro/crew/crons/capme_desk_digest.py:run \
  --no-persistent-session --minimal-context
kirocrew cron list
```

Add the MCP server through Customize > Connections > MCP Servers. Do not edit the generated agent file.

NOT VERIFIED: that `ctx.call_tool` can reach a user-added stdio MCP server by the name you give it; the doc example uses `"server-name"`. Confirm in the spike. Fallback if not: a `--command` cron with `curl`, or a script that calls the REST endpoint directly (what a script body may import is NOT VERIFIED; the docs say script bodies are scanned).

### Phase 2: webhook trigger and operator agent
- Mint a webhook source (Settings > Developer > Feature Previews > Webhooks), bound to a read-only operator agent. Signing stays on (the default for new tokens).
- CAPME posts to `/api/hooks/agent` when an offline batch finishes. `sessionKey` = `hook:capme:batch-<id>`. Body well under 256 KiB.
- Operator agent summarizes the batch result using `capme-mcp` read tools and notifies.

### Phase 3: offline L2/L4 batch on workers
Prerequisite: `evolution/` and `feedback/` exist (they are empty now).
- CAPME exports a replay set and a candidate-policy schema to a directory.
- Cron fires a conductor-style prompt. Workers (`spawn_run`) each propose a candidate for one slice.
- Candidates are written as files. CAPME's replay validator and the L4 regression suite run in CAPME and decide.
- Operator approval (`ask_question` or digest reply) before activation. Activation is a CAPME call, not a Crew call.

### Phase 3B: the `capme` Bot (after phase 1 has run for a week)
1. Add one read-only tool `metrics_summary` to `capme-mcp` (daily aggregates only: Mode 1 headline length distribution, expand-rate, conflict-disclosure rate, count of staged changes). No claim text, no raw affect.
2. Create the Bot: `kirocrew agent create --name capme --kiro-agent kirocrew --workspace <capme workspace>` (flags VERIFIED (docs), `crew-members.md`). Give it only the `capme-mcp` read tools in its editor.
3. Tell it the goal in its chat. It proposes key results on a card (4A.2). Confirm them, including the guard KR.
4. Turn on the daily and weekly check-ins through its card. Leave heartbeat off.
5. After two weeks, review the reports. Decide on a dashboard page (4A.4) and on worker-led batches (4A.5).

### Phase 4: decide on B (App packaging) and C (provider)
Only after phases 1 to 3 run for a week. Decision inputs: Phase 0 latency, whether anyone uses the Crew dashboard page, whether a sync session API shows up in the App Kit docs.

### How to test
| Level | Test |
|---|---|
| Unit | REST endpoint returns only `PINNED_UNRESOLVED`; requires bearer (reuse auth tests). |
| Unit | MCP server: tool list equals the allow-list; no write verbs. Fails the build if a tool is added. |
| Unit | `metrics_summary` returns only aggregates: schema test rejects any field named like a claim, span, transcript or raw affect signal. |
| Manual | Bot: confirm key results on the card, trigger the daily check-in once, check the reading is recorded and no L5 text appears in its Notes or memory (`kirocrew memory show`). |
| Unit | Digest function with a fake `ctx` (record `notify`, assert `Skip` on empty). |
| Property | Existing property tests unchanged. Add one: the seam never imports `capme.epistemic` write paths. |
| Smoke | `kirocrew cron trigger`-style one-shot run (the `cron_trigger` MCP tool fires a job once; CLI equivalent NOT VERIFIED), then check the notification. |
| Failure | Stop CAPME, run the cron: expect a clean error notice, not a hang. Stop Crew: CAPME still serves a session. |

Success for the spike: one notification a day listing unresolved pins, zero change to CAPME's request path, CAPME passes its full test suite with Crew switched off.

---

## 7. Open questions

1. Does Crew expose any documented synchronous way for an external program to run one agent turn and read the reply (with streaming)? Nothing I read does. Check the App Kit docs and the gateway's route list.
2. Can `ctx.call_tool` reach a user-added stdio MCP server, and under what name?
3. What does a script cron's scan allow (imports, network)? This decides whether a script can call CAPME REST directly.
4. How does an MCP server entry reference a vault secret for `CAPME_BEARER_TOKEN`?
5. Which model provider terms apply to text sent through the Crew agent backend, compared with your direct Anthropic key? Matters for the privacy rule.
6. Crew has a "Decisions" feature that mentions Jev (`decisions.md`, read only in fragments). Does it overlap with your `capme.jev` layer? Not read in full; do not assume.
7. Real memory budget with Crew + `tev1` + Android emulator or desktop client on the 15 GiB machine.
8. Is there a deadline or judging format that rewards a visible Crew integration? Spike A would answer it cheaply.
9. Bots: what can a Bot's Dashboard page render, can it call a local endpoint, and can a button send a command back? Decides 4A.4.
10. Bots: can a Bot's standing thread run Incognito or Temporary so it writes no memory? Decides how hard rule 1 in 4A.7 can be enforced.
11. Bots: can a Bot's thread act as a work-ledger conductor, or is that only `kirocrew-conductor`? Decides 4A.5.
12. Bots: how are the Bot's permanent rules set and can they be locked? (The docs say manual persona, rules and briefing are documents; the edit path was not read.)
13. Can a cron be bound to a Bot, and what does it then run on? One refusal rule mentions it; setup was not read.

## 8. Risk list

| # | Risk | Likelihood | Impact | Control |
|---|---|---|---|---|
| 1 | Agent tool reaches L5 or the ledger write path | Low if read-only | Severe (truth integrity) | Allow-list test; no write tools in v1 |
| 2 | Mode 1 latency regression if Crew gets on the hot path | Medium if option C is tried | High | Keep `LLMProvider` direct; measure first |
| 3 | Raw affect or private text reaches a model through Crew | Low | High | Expose no raw signals; redact; Temporary sessions |
| 4 | Crew outage breaks a CAPME feature | Medium | Medium | CAPME works with Crew off; digest is optional |
| 5 | Memory pressure on a 15 GiB host | Medium | Medium | Measure; run batches off-peak; `resource_status` |
| 6 | Two memories confuse operators | Medium | Low | Document that Crew memory never changes CAPME behavior |
| 9 | Bot optimizes a KR by hiding content (lower expand-rate) | Medium | High | Guard KR on conflict disclosure; Bot can only propose; CAPME gates |
| 10 | Bot memory absorbs truth claims or raw affect | Low to medium | High | No claim or raw-signal tools; aggregate-only schema test |
| 11 | Credit cost of check-ins and heartbeat | Medium | Low | Daily and weekly only; heartbeat off by default |
| 12 | Bot page or card leaks the CAPME bearer token | Low | High | Never put the token in a page; snapshots only |
| 7 | Scope creep into rebuilding Crew features | Medium | Medium | Rule from the earlier study: do not reproduce Crew capabilities in CAPME |
| 8 | Packaging as an App ties CAPME to Crew's trust model | Low now | Medium | Stay on option A until needed |

What I skipped or did not check: no Crew integration was run; App Kit docs, Crew source, `secrets-vault.md`, `decisions.md` (beyond fragments), and most of `configuration.md` were not read in full; latency, memory fit and `ctx.call_tool` behavior are untested.
