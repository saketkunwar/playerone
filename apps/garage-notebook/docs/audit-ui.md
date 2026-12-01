# The audit web UI

A set of pages served by the notebook's own server under `/admin`, for looking at everything the notebook stored and checking it still holds together. There is no JavaScript and nothing extra to install.

## Turn it on

Set a token of at least 16 characters in the environment when you start the server:

```bash
NOTEBOOK_ADMIN_TOKEN=<your token> PYTHONPATH=. .venv/bin/python app.py serve <host> 8000
```

Open `http://<host>:8000/admin` and enter the token. Without the variable the pages say how to turn them on and show nothing else.

- The token is never written to a file, a log or a page. A session is a signed cookie (HttpOnly, SameSite=Strict) that expires after 8 hours. Changing the token ends every session.
- Five wrong tokens from one address lock it out for two minutes.
- Every form carries a security value tied to your session. Pages set strict headers and run no scripts.
- The JSON API stays open for the phone. Only the admin pages and profile changes need the token.
- Serve it only on a network you trust. The connection is plain HTTP, which is fine inside a Tailscale network because the tunnel is encrypted.

## Pages

| Page | What it shows |
|---|---|
| **Dashboard** | CSPs stored per profile, how many hold a conflict, refused narrations, event-log health, profiles, whether a classifier is configured, the engine version. |
| **Runs** | Every run, filterable by profile, conflict, earcon and words in the narration. |
| **A run** | The words said, what was spoken back, every span with its valid interval and the exact words it cites, the engine's Allen verdict for each pair of spans, the Belnap value of each node, the audit claims linked to the spans they cite, the comparative matrix, the raw CSP, and a button to validate it again with the engine. |
| **Compare** | Two runs side by side with the evidence for each value. |
| **Cause** | Which change caused the improvement, every improvement and its spans, runs set aside, and how the confidence is computed. |
| **Projects** | Every project with its kind, runs, conflicts, sessions and last entry. Run addresses use the project id. |
| **Questions** | Every question answered, with its kind (notebook, advice, unverified), citations, model and latency. |
| **Refused** | Every narration the notebook could not use, with what was heard and why. Start here when the phone says it did not catch something. |
| **Event log** | Every stored run, refusal, clarification and profile save, and whether the chain is intact. |
| **Profiles** | Read a profile, or edit your own with a test panel beside it. |

## Reading a run page

- **Spans** are the facts. `run:7:change:0` is a change, `meas` a measurement, `prior` an old value the narration stated, `phrase` quoted words, and `ctx:run:6:...` a value carried from an earlier run. The *Evidence* column is spliced in by the engine's validator from the narration the span cites.
- **Allen** compares two spans about the same thing. A different value one after the other (`meets`, `before`) is a legitimate change, shown as TEMPORAL_EVOLUTION. A different value over overlapping time is a contradiction, CONFLICT_DETECTED.
- **Belnap**: T is established, N is unverified, B is both true and false. The *dominant* value joins them all and decides the sound.
- **Confidence** says "not computed" on purpose. The engine computes it only with a classifier that is not connected. See [engine-usage.md](engine-usage.md).

## The event log

Each event holds a hash of the one before it, so changing or removing an old event breaks the chain from that point on. A run's event also records a hash of the run's CSP and narration, so editing a stored run is caught even if the log is left alone. The same check runs from the command line:

```bash
python app.py ledger verify
```

What it cannot catch: events cut off the end, or the whole database replaced by another consistent one. Keep the *head hash* (shown on the dashboard and printed by `ledger verify`) somewhere else to detect that. Runs stored before the log existed were logged when it was introduced, so the log can vouch for them only from then on.

## Where a classifier would show up

The dashboard lists "Classifier (JEV / tev1): not configured". A classifier would plug in as an advisor (`notebook/advisor.py`): it can add flags, which appear as unverified claims, and it cannot remove a claim or clear a conflict. It would be configured with `OLLAMA_HOST`.
