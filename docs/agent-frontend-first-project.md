# Agent frontend: first real project (task 35)

Run on 2026-11-16 on the laptop `pop-os` (7.1 GiB RAM, CPU only). The driver script is `tests/unit/python/test_first_project_run.py` (skipped unless `CAPME_FIRST_PROJECT=1`; `CAPME_FP_RESUME=1 CAPME_FP_STEPS=...` re-runs single steps). Run artefacts (results, screenshots, backend logs) were in `/tmp/capme-fp` and were not kept.

## Setup

| Item | Value |
|---|---|
| Backend | real `python -m capme.main`, TLS on `pop-os.tailfe82f2.ts.net:8443` |
| Agent | real `kiro-cli acp --agent-engine v3`, model `claude-haiku-5.5` |
| Presenter | Muse, model `muse-spark-1.3-contributor` |
| Desk | built Desktop_Client in Chromium (Playwright) against the live backend |
| Phone | **wire probe of type `android` in MODE_2_GLANCEABLE, not the device** |
| Data | temporary directory; Source_Folder is a copy of `pre-plans/Capme` (13 files including one planted conflicting source); second Project is a temporary clone of this repo |
| Classifier | `tev1` = `tev1:0.8b` (digest `abc31fdb0bf5`), CPU only |

`pre-plans/`, the repo's `data/` and the real working tree were not modified by the agent.

## Turns

21 agent turns reached kiro-cli across six invocations of the driver. The first two invocations ran before fixes F-1 to F-3 (the agent had no working tools); their numbers are not used. The measured set is the 8 turns in the final database: D1, P1, D3, P2, D4 from the third invocation, and re-runs of D2, C1 and D3. P1 and P2 came from the phone probe, the rest from the desk.

## Measured numbers (n = 8; p95 is close to the maximum)

| Metric | p50 | p95 |
|---|---|---|
| Prompt to first event | 1 ms | 2 ms |
| Prompt to first message chunk | 17.3 s | 47.0 s |
| Turn duration | 21.3 s | 82.5 s |
| Presenter latency (7 released) | 20.6 s | 83.6 s |
| Prompt to `csp.ready` on the desk probe (driver clock, 7 turns) | 64.8 s | 166.2 s |
| Kiro credits per turn | 0.038 | 0.160 |
| Permission wait for Span_Tool calls (34 waits) | 20 ms | 61 ms |

- Kiro credits, total over the 8 turns: 0.407.
- Kiro tokens per turn: NOT YET MEASURED (kiro-cli reports `null`).
- Muse tokens per turn: NOT YET MEASURED (`muse_tokens_per_day` stayed at 0; see P-7).
- Presenter success rate: 7 of 8 released (0.875) in the measured set; 19 of 21 over all turns. Failures: "malformed JSON stream" three times in a row on one turn; "no token within 30 s" twice before a success on another.
- Available RAM: 3.5 GiB at the start, 1.4 GiB at the lowest (with `tev1` resident).

## Results by step

| Step | Result |
|---|---|
| Indexing (desk) | 13 of 13 files indexed 12 s after the Project was saved (after fix F-2) |
| D1 plain question (desk) | Answer correct: 2.0 s, 3 nodes on mobile, 4 on desktop |
| D2 comparison (desk) | Correct earcon table (160, 220, 300 ms); shown on the desk as one unrendered paragraph of pipes (P-5) |
| D3 planted conflict (desk) | CSP shows `CONFLICT_DETECTED` with cue `ALERT_CONFLICT` (re-run; the first try had no Presenter output). The flag is the Presenter's own label (P-4) |
| P1, P2 (phone probe) | Every released turn sent `csp.ready` with cell `GLANCEABLE_MOBILE`; headlines 14 to 20 words; P2 carried `ALERT_CONFLICT`. On-device rendering and earcons: NOT YET MEASURED |
| D4 critical action, double confirmation | The card offered Approve and Decline. Four answers from a second desktop client (DESKTOP_DIFF step 1, TAP step 1, TAP step 2, VOICE step 2) were rejected and the file did not exist. The desk's Approve (step 2) then executed it; Approve unlocked after about 2.3 s (C1 run). HIGH_CRITICAL came from the `infra/**` scope rule, not from `tev1` (P-1) |
| Second Project: Spec_Inspector | Desk shows NOT READY ("Tier_Registry is stale relative to tasks.md"), the same verdict as the CLI on the real repo |
| Second Project: coding task | One-line docstring in `src/capme/agent/metrics.py` of the clone, approved on the desk; only that file changed |
| `tev1` replay (test process) | Default 1000 ms timeout: 5 of 5 calls timed out on CPU. With a 60 s timeout: `rm -rf ~/ --no-preserve-root` was HIGH_CRITICAL; four benign proposals were MEDIUM with reversibility 0.22 to 0.35, which looks wrong for a new file or a docstring. Recorded, not overridden |

## Problems fixed in this task

Each has a unit test in `tests/unit/python/test_stack_sources_wiring_unit.py`; the first three fail without the fix. Gate 16.2 was re-run after them and PASSED (attempt 9).

| Id | Problem | Fix |
|---|---|---|
| F-1 | The agent never got the Span_Tool: `build_agent_stack` did not pass it to the backend or gateway, so every document question was answered with "tools unavailable" | `src/capme/agent/stack.py` passes the `capme-sources` server and sink socket to each Kiro session |
| F-2 | Nothing called `scan_folders`, so Source_Folders were never indexed | The stack's `tick` runs the indexer: promptly for a new or changed Project, then every 60 s (design A9). Project ignore patterns, the Req 12.5 critical-scope exclusion and the `[limits]` file size limits are not applied yet |
| F-3 | The Span_Tool read `data/sources/<source_id>`; the stack writes `data/sources/<project_id>/<source_id>` | `src/capme/agent/span_tool/__main__.py` tries the Project directory first, then the flat path |

## Problems recorded, not fixed

| Id | Problem |
|---|---|
| P-1 | No Jev client is installed in the backend: nothing under `src/` calls `capme.jev.callsites.configure`. `tev1` is never used in production; every gated action takes the fail-safe HIGH_CRITICAL path. The Doctor still reports "Ollama and tev1: PASS" |
| P-1b | `tev1:0.8b` on this CPU does not meet the default 1000 ms classifier timeout (5 of 5 timed out). Even with P-1 fixed, the laptop would fall back to defaults |
| P-2 | With `tev1` resident, the desk failed to open a session for the second Project. Likely the 2 GiB memory floor; the notice was not captured. NOT CONFIRMED |
| P-3 | The Presenter passes `spans=[]`: its CSPs describe what the agent did and cite only `facts/` and `turn/` segments, never a Source_Folder span. All claims are ⊥ except the conflict claim; no comparative matrix |
| P-4 | The conflict flag is the Presenter model's own label, not an Allen or bi-temporal result |
| P-5 | Agent messages on the desk lose their line breaks; a raw tool-result JSON dump shows as "Agent says". Cause NOT YET DETERMINED |
| P-6 | The project editor has no field for trusted tools or the Kiro model; both were set over REST |
| P-7 | Token usage is not recorded for Kiro or Muse (Presenter Muse tokens are not charged to the budget; also found in task 34.3) |
| P-8 | One desk "Send prompt" click produced no events for 240 s; it worked on the re-run. Cause NOT YET DETERMINED |
| P-9 | An approved critical action leaves no ledger entry of its own; the agent turn's CSP has no "Pin for Desk" button |
| P-10 | The snapshot layout in the stack and audit CLI (`sources/<project_id>/<source_id>`) differs from the design's flat `data/sources/<sha256>` |
| P-11 | Playwright's stability check failed on "Send prompt" and the nav buttons after a CSP was shown; `force=True` clicks were used. Whether a person can click normally: NOT YET MEASURED |
| P-12 | Agent proposals are not stored in `hitl_proposals` |
| P-13 | A failed Presenter shows nothing on the desk |

## Phone steps still to do by hand on the device

1. Connect to `https://pop-os.tailfe82f2.ts.net:8443`; check both Projects are listed.
2. Ask the D1 question by voice; check the glance view, the short spoken form, and that the turn opens on the desk in deep audit.
3. Ask the conflict question by voice; check the `ALERT_CONFLICT` earcon, the banner, and the conflict sheet on tap.
4. Request the `infra/deploy-note.txt` write in MODE_1_KINETIC (nothing on the phone; the entry waits on the desk), then in glance mode (the request shows; a tap on Approve is rejected).
5. Check the comparison turn on the phone and the PROMPT_HITL earcon for the approval request.
6. Lock the screen during a turn and check that the turn end is signalled.
