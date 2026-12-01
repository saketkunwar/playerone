# The model fallback

The rule parser reads a sentence only if it was written the way a profile's rules expect. The fallback lets a
model read the rest. **The model proposes. Deterministic code decides.** Every stored value still cites the
speaker's exact words. The fallback is off unless you turn it on, and the notebook works without it.

## What happens to one narration

1. The rules read the narration as before.
2. The clauses no rule used, and that could hold a value (a digit, a number word or one of a profile's choice
   words), are sent to the model with the profile's vocabulary. Nothing else is sent. A run with nothing left is
   never sent.
3. The model answers with items: kind, variable, new value, old value if stated, and a **quote** copied from the text.
4. `notebook/llm/verify.py` checks every item. It is accepted only if all of these hold:
   - the variable is one the profile declares, and the item's kind fits it;
   - the quote is in the narration exactly, and its clause is an assertion (not a doubt, a negation, a plan or advice);
   - the number is read again from the quote with the rule parser's own reader and is equal; the quote states no other number;
   - the quote names the variable (its label, a word people say for it, a unit word);
   - a choice word is allowed by the profile and is a whole word of the quote;
   - the variable has an entity, the caps hold, and the item is not a repeat.
5. Accepted items become ordinary changes and measurements. Items for something the rules already read are refused, so a
   rule result is never replaced. The engine's validator, checkers and Allen/Belnap logic then see no difference.
6. The model's work is written into the run's event in the hash-chained log: the text sent, each accepted item with its
   span id and quote, each refused item with its reason, the model, tokens, latency and cost.

If the model is off, slow, over a cap, unreachable or answers badly, the rules-only result stands and the run's event says why.

## Questions and answers

The same model also answers the questions you ask (see [projects.md](projects.md)). One call answers all the questions of a
narration. It is shown the project's stored facts (each with an id) and must answer `notebook` with the ids it used, or
`advice` with none. `notebook/answer.py` checks the ids exist and that every number in a notebook answer appears in the cited
spans. The answer, kind, citations, model, tokens and latency are an event in the log (`question_answered`).

## Turning it on

| Variable | Meaning | Default |
|---|---|---|
| `NOTEBOOK_LLM` | `on` to use the model | off |
| `NOTEBOOK_LLM_MODEL` | model id (else `CAPME_LLM_MODEL`) | `muse-spark-1.3-contributor` |
| `NOTEBOOK_LLM_REPLAY` | `1`: answer only from saved answers, never the network | off |
| `NOTEBOOK_LLM_CACHE_DIR` | where saved answers live | `notebook/llm/cache` (that folder holds the demo recordings; the live server uses `data/llm-cache` so your narrations are not mixed into it) |
| `NOTEBOOK_LLM_MAX_CALLS_PER_RUN` | live calls per narration (one try, one retry) | 2 |
| `NOTEBOOK_LLM_MAX_CALLS_PER_SESSION` | live calls per process | 100 |
| `NOTEBOOK_LLM_TIMEOUT` | seconds per call | 20 (the live server uses 45: with open fields a call took about 19 s) |
| `NOTEBOOK_LLM_MAX_TOKENS` | output budget per call, including the model's hidden reasoning | 4000 (the live server uses 8000: one open-fields call used 3,746 and another hit 4000 and was refused as cut off) |
| `NOTEBOOK_LLM_PRICE_IN`, `NOTEBOOK_LLM_PRICE_OUT` | dollars per million tokens, to compute a cost | unset: cost is not computed |

The key is read by the engine's `load_muse_key` from `MODEL_API_KEY` or the owner's auth file (which must be mode 600).
It is never written to a file, a log, a page or the cache. A cut-off answer (the whole token budget used) is refused and not saved.

Saved answers are named by a hash of the model, the prompt version and the exact input, so a recording or an evaluation
replays the same way offline. Changing the prompt (`PROMPT_VERSION` in `notebook/llm/prompt.py`) or a profile's
vocabulary changes the input and so asks the model again.

## Drafting new variables

`python app.py profile draft <base> <new id> "<what you want to record>" --llm` prints a draft, and
`/admin/drafts` lets you make one, read it and approve it. The model proposes variables only (an id, a label, a kind,
words people say, and a choice's allowed words). The rules are made from fixed templates, the whole profile is validated,
and the draft becomes a **new** profile of your own. A built-in profile is never changed. The draft, its diff hash and your
decision are events in the log. Approval rebuilds the profile from the logged diff and checks both hashes before saving.

## What the verifier cannot do

- It cannot tell whose value a sentence states. "My neighbour uses 320 grit" would be accepted if the model proposed it.
- It does not convert units ("two days" is not 48 hours) and does not resolve "same as last time". Those stay unrecorded.
- Its list of words that mark a doubt, a negation, a plan or advice is short and errs towards refusing.
- Cost in dollars and run-to-run variability of the model are NOT YET MEASURED. See [llm-eval.md](llm-eval.md) for what was measured.
