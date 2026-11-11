# CAPME Evidence Desk: the midpoint application

Date: 2026-11-11 (revised the same day after review)
Status: SUPERSEDED (2026-11-11). The midpoint plan is replaced by the new spec `.kiro/specs/capme-agent-frontend/`. Its Evidence Desk becomes the first real project run on that spec. Kept for history.

## 0. What changed in this revision

| Earlier text | Correction | Evidence |
|---|---|---|
| "Android app assumed built"; "optional open: 25.1, 25.8"; "no real test on a phone yet" | Wave 3 is done, including 25.1 and 25.8. 25.8 ran on the device. | `tasks.md` ticks; commit `416f931` |
| Wave 0 "4/4 tasks" | Wave 0 has 5 tasks (1 to 5, task 5 is the checkpoint). | `tasks.md` |
| "Build a `SourceReader`" as new design | `SourceReader` already exists as the synchronous protocol (`src/capme/csp/sources.py`). What is missing is the spec'd `SourceStore` / `LocalFileSourceStore` (design component 1, Req 1.10 to 1.12): unique titles, snapshots keyed by `sha256(content)`. No task in `tasks.md` builds it. | `design.md` "### 1. CSP models, validator, and SourceStore"; `textslice.py` uses `NoSources` |
| Belnap values "true, false, both, neither" | Req 11.8 maps derivations only to T, ⊥ and ⊤. F is never produced. The UI should show the derivation (DIRECT_EXTRACTION, MULTI_HOP_INFERENCE, SPECULATIVE_EXTRAPOLATION, CONFLICT_DETECTED) and its Belnap value. | Req 11.8 to 11.11 |
| "Unsupported claim shows as `neither`" | Two different cases. A claim whose cited spans do not support it becomes SPECULATIVE_EXTRAPOLATION (⊥) (Req 11.2, 11.7). A claim that cites an unknown title or a bad byte range is a SCHEMA_FAILURE and goes to the retry path (Req 1.10 to 1.12). Both need a check. | Req 1, Req 11 |
| Inspector shows "kill rate" | Kept as information only. Mutation testing is not part of the gate. | `docs/decisions/0001-mutation-testing-not-a-gate.md` |

## 1. What it is

Evidence Desk answers questions about a folder of documents. Every claim in an answer is checked against the text it cites. The user sees the answer in the form that fits their mode and device. It runs on desktop and on Android.

Two parts:

- **Desk**: ask by text or voice, get a verified answer, approve or pin it.
- **Checkpoint Inspector**: a read-only command that reports what is built in a repo with a Kiro spec.

The midpoint has one purpose: prove the Wave 0 to 3 parts work together on real sources before Wave 4 builds learning on top of them. It adds the smallest missing pieces and no new features.

## 2. Why now, before Wave 4

- The truth path has never run on real sources. `textslice.py` wires `NoSources`, so every cited title is unknown and every real answer fails the provenance splice. Acceptance check 1 cannot pass today.
- Wave 4 (feedback routing, self-evolution) learns from answers and approvals. If the answers cannot be verified, Wave 4 would be built and tested on fixtures only.
- Wave 5 (vanilla baseline, Showcase_Report) measures the verification process, not the product. Doing it first does not reduce product risk.
- Fixing an integration gap is cheaper before more layers depend on it.

## 3. Users and jobs

- **Reviewer at a desk**: compare sources, spot conflicts, approve a decision with proof.
- **Same person on the move**: the one-line verdict on a phone, by glance or by voice.
- **Project owner**: what is done, what is open, and whether the checks pass.

## 4. Scope

### In

**A. Ask and verify**
1. Ask by text (desktop) or voice (desktop or phone).
2. The pipeline reads the folder through the `SourceStore`, builds a CSP, and checks every claim against its cited spans.
3. Each claim shows its derivation, its Belnap value, and its source span.
4. The compiler renders by mode: kinetic, glanceable, deep audit.

**B. Compare.** "Compare X and Y" returns the comparative matrix (already in `src/desktop/src/compiler/compile.ts`), each cell with its source.

**C. Conflicts.** Two sources that disagree on the same fact at different dates are flagged by the Allen and bi-temporal check, in all three modes, with the earcon on the phone.

**D. Decide and pin.** A proposed action goes through the Mutation_Risk_Gate. Critical-scope actions need the Double_Confirmation_Dialogue. The result goes to the Continuity_Ledger and can be pinned (Pin for Desk, Req 6.6, 6.7).

**E. Phone and desk together.** One session over the Wire_Protocol. A phone question can be opened in deep audit on the desk.

**F. Checkpoint Inspector.** CLI only for the midpoint. See section 7.

**G. Model backends.** Meta Muse through the Model API and kiro-cli as the agent backend, both behind the existing `LLMProvider` protocol. See section 10.

### Out

- Wave 4 and Wave 5 work. The Inspector shows their status only.
- The Desktop_Client Inspector panel. Serving repo and gate files from the product backend widens what the web server exposes; the CLI is enough for the checkpoint.
- Multi-user, cloud hosting, file editing.

## 5. Built parts it uses

| Feature | Where | Gate entry |
|---|---|---|
| CSP model, validator, stream scanner | `src/capme/csp/` | 6.1, 6.2 (6.2 WAIVED) |
| Claim derivation, Belnap | `src/capme/epistemic/` | 11.1, 11.2 |
| Allen and bi-temporal | `src/capme/epistemic/` | 12.2 |
| Mutation_Risk_Gate, double confirm | `src/capme/hitl/` | 13.2, 20.2 |
| Continuity_Ledger | `src/capme/ledger/` | 14.2 |
| Memory tiers | `src/capme/memory/` | 7.1, 7.2 |
| Bridge, Wire_Protocol, security | `src/capme/bridge/`, `src/capme/security/` | 8.x, 9.x |
| Jev classifier (tev1) | `src/capme/jev/` | 10.x |
| Voice resolver, audio | `src/capme/voice/`, `src/capme/audio/` | 19.2 |
| Desktop_Client | `src/desktop/src/` | 16.4 |
| Android_App | `src/android/` | 24.4, 25.4 |

## 6. New work, as proposed tasks

Numbering: the parser (`src/capme_verification/tiers.py`) accepts any dotted id, so 26.x ids work without renumbering 27 to 35. Renumbering would break `gate_status.json`, the Tier_Registry and the docs that cite task ids. Task 26 is already ticked; adding open children under a ticked parent is untested in the hooks (NOT VERIFIED). The safest form is to retitle 26 to "Checkpoint: Wave 3 and midpoint", untick it, and record the original Wave 3 checkpoint as done in 26.1.

| Id | Task | Tier | Why this tier |
|---|---|---|---|
| 26.1 | Wave 3 checkpoint (the existing task 26 content, already done) | 0 | record only |
| 26.2 | (a) Locked tests for `LocalFileSourceStore` | 2 | truth path: provenance splice depends on it |
| 26.3 | (b) Implement `LocalFileSourceStore` over a folder of `.txt` and `.md` files, and wire it into `textslice` and the voice path in place of `NoSources` | 2 | same |
| 26.4 | (c) Vanilla tests for the SourceStore | 2 | user rule: vanilla tasks are required |
| 26.5 | Turn history: last N turns per session, first checking whether L1 memory (component 17) already covers it | 1 | not truth-bearing |
| 26.6 | Demo corpus and a replay `LLMProvider` that returns recorded CSP streams, so checks 1 to 6 are repeatable without network or credits | 1 | test fixture |
| 26.7 | Checkpoint Inspector CLI | 1 | read-only tooling |
| 26.8 | `MuseProvider`: Meta Model API as the configured provider (section 10.1) | 1 | behind the existing protocol; output is still validated |
| 26.9 | Source-span MCP tool: read-only, returns exact spans from the SourceStore (section 10.2) | 2 | it produces the byte offsets the provenance splice checks |
| 26.10 | `KiroAcpProvider`: kiro-cli as the agent backend, with one measured latency number (section 10.2) | 1 | behind the existing protocol |
| 26.11 | End-to-end run: the demo script once on desktop and once on the USB phone, with Muse and kiro-cli, results written down | 0 | manual check |
| 26.12 | Checkpoint: midpoint (all gates and tests, the three-command broad check from the memory-budget rule) | 0 | checkpoint |

Spec changes needed:
- `design.md` already covers the SourceStore. 26.2 to 26.4 need only `tasks.md` lines.
- The Inspector and the replay provider have no requirement. Add a short requirement (or a design note under Amendment A) before 26.6 and 26.7, so the gate has something to cite. Draft it in `docs/spec-change-proposals/` first, as done for `mutation-gate.md`.
- Phone to desk hand-off (check 7) is not designed as a named feature. Before writing a task, check whether the shared session and Pin for Desk already give it. If not, it is new work and moves out of the midpoint.

## 7. Inspector

Module: a separate entry point that reuses `capme_verification.tiers.parse_tasks_md`, not a copy of the parser. Placing it under `src/capme_verification/` needs a `verification-layer` tag. Placing it under `src/capme/` makes the product backend read spec files. Open decision; a third option is a new small package under `src/`.

Inputs: `tasks.md`, `verification/gate_status.json`, `verification/tier_registry.json`, `verification/harness_hashes.json`, `verification/log/verification_log.jsonl`, the test folders. Nothing hard-coded.

Verdict rules (proposed):
- `NOT READY` if any of: a ticked Tier 2 task has no gate entry, or an entry other than PASSED or WAIVED; the Tier_Registry is stale (`tiers.is_stale`); a locked harness hash does not match.
- `READY WITH GAPS` if none of the above, and there are WAIVED entries or open optional items in a finished wave.
- `READY` otherwise.

Today's expected output (from the files on 2026-11-11, before 26.x is added):

```
CAPME checkpoint  2026-11-11
Wave 0  done   (5/5)
Wave 1  done   (12/12)
Wave 2  done   (5/5)
Wave 3  done   (4/4)
Wave 4  open   (0/5)
Wave 5  open   (0/4)
Gate    25 entries: 22 PASSED, 3 WAIVED (4.1, 4.2, 6.2)
Tests   python <n> files, desktop <n>, android <n>
Verdict READY WITH GAPS: 3 waived gate entries
```

It reads files only, makes no network or LLM calls, and writes nothing.

## 8. Acceptance checks

Each is pass or fail. Checks 1 to 6 run against the demo corpus with the replay provider; check 8 also runs once with the live provider.

1. Every claim in an answer has a source span whose bytes match the cited file snapshot.
2a. A claim whose spans do not support it shows SPECULATIVE_EXTRAPOLATION (⊥), not DIRECT_EXTRACTION.
2b. A CSP citing an unknown title is a SCHEMA_FAILURE and is retried, never rendered.
3. The planted conflict shows as CONFLICT_DETECTED (⊤) in all three modes.
4. The comparison matrix has a source in every cell.
5. The critical-scope action cannot complete without double confirmation.
6. A confirmed action is in the Continuity_Ledger and can be pinned.
7. A phone question opens on the desk in deep audit (subject to the check in section 6).
8. On the USB phone: glance view renders and the conflict earcon plays.
9. The Inspector runs with the network off, makes no LLM call, and leaves `git status` unchanged.
10. With a fixture `gate_status.json` where a ticked Tier 2 task is FAILED, the Inspector prints `NOT READY` and names the task.

## 9. Demo script (about 5 minutes)

1. Run the Inspector. Show the wave table.
2. On the desk, ask a question. Show deep audit with spans.
3. On the phone, ask the same by voice. Show glance and the spoken short form.
4. Ask for a comparison. Show the matrix.
5. Show the conflict, with the earcon.
6. Propose the action. Confirm twice. Show the ledger entry and the pin on both devices.

## 10. Model backends: Meta Muse and kiro-cli

Decision (2026-11-11): the demo runs on Meta's Model API (Muse) instead of Anthropic, plus kiro-cli as the agent backend. CAPME stays the presentation and verification layer. Agent and model output is treated like any LLM output: the validator, provenance splice, Jev and Belnap run after it, so neither backend can make a claim true.

Routing (proposed, open decision): kiro-cli for desk and deep-audit questions; Muse called directly for MODE_1_KINETIC voice turns, which have a latency budget (Req 15.15).

### 10.1 MuseProvider (Meta Model API)

Facts checked on 2026-11-11:
- `~/.config/muse/auth.json` (mode 600) holds `providers.meta.api_key`, `access_token` and `api_base_url = https://api.meta.ai/v1`. It was created by `muse` sign-in (`mechanism: oauth`, `obtained_via: device_code`).
- `GET https://api.meta.ai/v1/models` returns HTTP 200 with `api_key` and HTTP 401 with `access_token`. Use `api_key` only.
- Models listed include `muse-spark-1.3`, `muse-wonder-1.0`, `muse-ember-1.0`.
- `subs_active` is `false`. Whether generation calls are billed or allowed on this account is NOT VERIFIED; no generation call was made.
- Meta documents the API as compatible with the Anthropic SDK through the Messages API at `https://api.meta.ai` (no `/v1`), and with OpenAI clients at `https://api.meta.ai/v1` ([Quickstart](https://llama.developer.meta.com/docs/quickstart/), [coding agents](https://llama.developer.meta.com/docs/coding-agents)). Streaming through the Messages path is NOT VERIFIED here.

Design:
- `MuseProvider` reuses the existing Anthropic SDK code path with `base_url` set to `https://api.meta.ai`. No new dependency. If the Messages path fails a streaming test, fall back to the Responses API, which needs the `openai` SDK.
- Key loading order: env `MODEL_API_KEY` if set, else `providers.meta.api_key` from the file named by `CAPME_MUSE_AUTH_FILE` (default `~/.config/muse/auth.json`). Read at startup, held in memory, never logged, never copied into the repo or `config/secrets.env`. A missing or unreadable file is a `ConfigError` naming the path, not the value.
- Selected by `CAPME_LLM_PROVIDER=muse` and `CAPME_LLM_MODEL=muse-spark-1.3`.

Spec impact: Req 2.2 says the Anthropic implementation is used when no provider is configured. Setting `CAPME_LLM_PROVIDER=muse` in the config satisfies Req 2.2 unchanged. Making Muse the code default instead needs a change to Req 2.2, the Glossary entry for LLM_Provider, the Introduction, and `product.md` / `tech.md`. Recommended: configure, do not change the default.

### 10.2 KiroAcpProvider (kiro-cli)

- `kiro-cli acp` exists (VERIFIED: `kiro-cli acp --help`, options `--agent`, `--model`, `--effort`, `--trust-tools`). It is a streaming stdio path. How ACP message chunks map onto the CSP stream scanner is NOT VERIFIED.
- Byte offsets: Req 1.10 to 1.12 need exact byte ranges in a SourceStore snapshot. The agent gets a read-only MCP tool (26.9) that searches the SourceStore and returns spans with `source_title`, `byte_start`, `byte_end`. The agent cites those spans. This keeps the spec unchanged.
- Permissions: a narrow `--trust-tools` allowlist (the span tool and read-only tools), never `--trust-all-tools`.
- Latency: NOT YET MEASURED. 26.10 records one number for a desk question.
- Memory: each kiro-cli session is about 0.4 to 0.6 GiB; `tev1` is about 6.5 GiB; the machine has 15 GiB. One agent session per CAPME session.

### 10.3 Hydration and audit

Whether the ledger and memory tiers keep the full CSP, enough to re-render it later in another mode, is NOT VERIFIED. Check it in 26.12. It matters for every backend.

## 11. Risks

- **SourceStore is on the truth path.** It needs the locked harness first (26.2 before 26.3).
- **New backends.** Muse billing on this account and kiro-cli latency are not known yet. The replay provider keeps checks 1 to 6 independent of both.\n- **LLM nondeterminism.** Without the replay provider, the demo and checks 1 to 6 are not repeatable.
- **tev1 memory.** Run it with only the sessions you need, and unload it after.
- **Not run here.** This revision is from reading the spec, the code layout and the gate files. No tests or app were run.
