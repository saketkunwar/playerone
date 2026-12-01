# LLM fallback: how it is evaluated, and what was measured

Measured on 2026-11-30 with `app.py eval --llm`, profile `joinery`, model `muse-spark-1.3-contributor`, prompt `v1`.
Anything not listed here is NOT YET MEASURED.

## What is compared

- **Rules only**: the rule parser alone (the notebook as it was).
- **Rules + model**: the rules first, then the model on the clauses no rule used and that can hold a value. An item the
  model proposes is stored only if the deterministic verifier accepts it (`notebook/llm/verify.py`).
- **Answer key**: written by hand from what a person reads in each sentence (`notebook/eval/corpus/*.jsonl`,
  `notebook/demos/joinery-*.expected.json`). It is never produced by running the parser.

## Sets

| Set | Cases | Written | Used for |
|---|---|---|---|
| dev | 30 sentences | by the agent | looking at failures, prompt work |
| held-out | 30 sentences | by the agent, frozen first (sha256 in `heldout.sha256`) | one look per prompt version, logged in `heldout_runs.jsonl` |
| joinery-mallet | 24 runs | by the agent | demo; also scored against its answer key, with earcon, headline and question |
| joinery-gada | 20 runs | by the agent | same |

## Results (items = changes and measurements a sentence states)

| Set | Rules only: items found | Rules + model: items found | Wrong values | Spurious items | Rule-read items lost |
|---|---|---|---|---|---|
| dev | 19 of 31 (61.3%) | 31 of 31 (100%) | 0 | 0 | 0 |
| held-out | 13 of 30 (43.3%) | 29 of 30 (96.7%) | 0 | 0 | 0 |
| joinery-mallet | 31 of 40 (77.5%) | 40 of 40 (100%) | 0 | 0 | 0 |
| joinery-gada | 28 of 34 (82.4%) | 34 of 34 (100%) | 0 | 0 | 0 |

Conflict calls on the demos (compared with the hand-written earcon per run):

| Demo | Rules only | Rules + model |
|---|---|---|
| mallet | 24 of 24 match | 24 of 24 match |
| gada | 19 of 20 match (run 11 missed: "2 coats" not read, so two changes looked like one) | 20 of 20 match |

False conflicts: 0 in both. The one held-out item missed (h02, "from a hundred and twenty grit to two hundred and twenty
grit") was refused by the verifier: the model quoted only "two hundred and twenty grit" but also gave the old value 120,
which is not in that quote. The refusal is the verifier working as designed.

## Cost of asking (measured; the model's hidden reasoning counts as output tokens)

| Set | Narrations the model was asked about | Tokens in / out | Latency p50 / p95 |
|---|---|---|---|
| dev | 16 of 30 | 4,626 / 18,558 | 6.6 s / 11.7 s |
| held-out | 19 of 30 | 3,504 / 26,199 | 6.8 s / 17.2 s |
| joinery-mallet | 8 of 24 | 1,323 / 11,366 | 8.2 s / 11.7 s |
| joinery-gada | 7 of 20 | 1,978 / 8,582 | 5.3 s / 12.1 s |

Cost in dollars: NOT YET MEASURED. No price is configured. Set `NOTEBOOK_LLM_PRICE_IN` and `NOTEBOOK_LLM_PRICE_OUT`
(dollars per million tokens) and the report and the run page compute it.

Latency is that of the live call that produced each answer. Answers replayed from the cache report the recorded latency.

## How the held-out set was used

One live run of the model on the held-out set, for prompt `v1` (see `notebook/eval/heldout_runs.jsonl`). No prompt change
was made after seeing the held-out result. `v1` was not changed after the dev run either, because dev reached 100%.

## Limits, stated plainly

- The agent wrote the dev set, the held-out set, the demo narrations, the answer keys, the profile and the verifier's
  list of words that mark a doubt, a negation, a plan or advice. A held-out set written by the owner would be stronger.
  The held-out sentences were written before any model work, but by the same author as the verifier.
- The demo narrations were reworded once, after the first rules-only baseline, to include freer phrasing (so that about a
  third of the runs need the model). The demos are illustrations. The sentence sets are the measurement.
- 30 sentences per set is small. A rate such as 96.7% has a wide margin.
- The verifier cannot tell whose value a sentence states. "My neighbour uses 320 grit" would be accepted if the model
  proposed it. In this run the model did not. The test `test_the_gate_fails_when_the_model_gets_a_value_the_answer_key_forbids`
  shows the gate catching it.
- A model answer can differ from run to run. Run-to-run variability is NOT YET MEASURED. Answers are cached by model,
  prompt version and input, so recordings and evals replay exactly.
- The refusal of "nine hundred revs" for lathe speed (no word tied "revs" to the variable) was fixed by adding `revs` as a
  way to say lathe speed in the profile. That is vocabulary, not a verifier change.
- Numbers use the model `muse-spark-1.3-contributor`. Other models are NOT YET MEASURED.

## Reproduce

```
NOTEBOOK_LLM_REPLAY=1 .venv/bin/python app.py eval --llm       # from the saved answers, no network
.venv/bin/python app.py eval --llm --set dev                    # live where the cache has no answer (needs a Muse key)
```
