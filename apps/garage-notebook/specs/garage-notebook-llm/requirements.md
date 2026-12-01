# Garage Lab Notebook: LLM-assisted parsing and recorded demos - Requirements

## Purpose

The rule parser misses phrasings and cannot record non-numeric values (a wood species, a finish). Add an LLM that proposes parses for text the rules left unparsed. Deterministic code decides what is accepted, so every span still cites the owner's exact words. Show the result as three recorded, replayable demos on a static site.

## Requirements

1. **LLM off changes nothing.** With the LLM disabled (the default), every run's CSP, event and page is byte-identical to the current code. No second schema.
2. **The LLM proposes, code decides.** A proposed item is accepted only if all of these hold:
   - its quote appears verbatim in the narration;
   - a number re-parses to the same value from the quote, using the rule parser's own reader;
   - a choice value is an allowed word for that variable and appears as a word in the quote;
   - its entity and variable are in the profile's vocabulary;
   - the per-run caps hold.
   An accepted item becomes a normal span that passes the engine's CSP validator.
3. **Only unparsed text goes to the LLM.** Text the rules already understood is never sent. A timeout, an error, a refused proposal or an exhausted cap falls back to the rules-only result.
4. **Choice values.** A profile variable may be of kind `choice` with a list of allowed words. Numbers stay numbers. Existing profiles and stored runs keep working.
5. **Provenance of every proposal.** Each proposal, its verdict (accepted or the rejection reason), model id, prompt version, tokens and cost is written to the hash-chained event log. The run page shows them.
6. **Provider.** Muse through the engine's `MuseProvider`. The key comes from `MODEL_API_KEY` or the chmod-600 auth file. No secret value is written to any file, log, page or doc.
7. **Cost control.** An environment variable caps LLM calls per run and per session. Responses are cached by model id, prompt version and input hash, so recordings and evals replay offline.
8. **Evaluation without self-deception.**
   - The corpus is split into a dev set and a held-out set. The held-out set is frozen (hash recorded) before any prompt work.
   - Reported: coverage, wrong-value rate, false-conflict rate, rules-only regressions; later calls per run, tokens, cost, p50 and p95 latency.
   - Gates: wrong-value rate 0, rules-only regressions 0, false-conflict rate not above the rules-only baseline.
   - The held-out set is written by the agent, not the owner. This is weaker than owner-written data and the paper says so.
9. **Profile drafting with approval.** The LLM may draft profile vocabulary from a description. Nothing is saved until the owner approves it in the audit UI. The approved diff and its hash go to the event log.
10. **Demos.** Two recorded demos of the `joinery` profile: a mallet (24 runs) and a gada (20 runs). A third demo shows the same story in the CAPME desktop audit. Numbers in narrations are placeholders labelled "illustrative". Expected results per run are written by hand and reviewed by the owner. Generated snapshots are regression checks only.
11. **Static replay site.** Demos 1 and 2 are the existing notebook audit UI rendered to static, read-only pages with previous/next links. A play button (`replay.js`, the only script, served from the site, no inline scripts, no network calls) steps through the runs and plays an audio clip when its file exists. Demo 3 is the CAPME desktop audit reading a read-only adapter over a fixture exported from the mallet database. The footer reads: "Recorded replay, no live model calls, numbers illustrative."
12. **Deploy is the owner's.** The agent builds and checks the site locally and prints the deploy steps. It does not deploy and does not touch any Vercel account.

## Non-functional

- Built on the existing code in this repository. `engine_ref` and `~/playerone` are read-only. The Android app is unchanged.
- The server's `/admin` pages stay byte-identical after the read-only export mode is added.
- The exported site contains no state-changing form, no `/admin` link, no inline script and no local path.
- `mypy --strict` clean. The existing 459 tests stay green. No network in the test suite.
- Anything not measured is written as NOT YET MEASURED.

## Out of scope

LLM ambiguity resolution, spoken phrasing, summaries, live model calls from the site, visitor-typed narration, Android changes, a span-entailment classifier.
