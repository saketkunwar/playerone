# How the notebook uses the CAPME engine

The notebook states facts as spans. The engine does the reasoning. This page lists which engine
parts are used, where, and which are not used and why. Every claim here was checked against the
code in `engine_ref/` and has a test.

## The sequence for one narration

```
narration ──► parse (profile)          spans with stable keys, time intervals, cited words
          ──► domain checks (profile)  multiple changes, ambiguous comparison, fit rules
          ──► build CSP                spans + claims + topology + matrix + spoken projection
          ──► validate_csp             engine validator: structure, headline, splice cited words
          ──► enrich_conflicts         engine Allen check over span pairs
          ──► belnap.dominant          engine four-valued join
          ──► verified_cue             engine earcon rule
```

The last four steps are the same sequence the engine's own `CspEnricher.enrich` runs
(`capme/csp/enrich.py`), minus `derive` (see "Not used").
The code is `notebook/reasoning.py` (`finalize`, `enrich`) and `notebook/csp_builder.py`.

## Used

| Engine part | What it does here | Where | Tests |
|---|---|---|---|
| `csp.models` (CSP, ProvenanceSpan, AuditClaim, VisualTopology, ComparativeMatrix, SpokenProjection, EpistemicSummary, GlossaryEntry) | Every run is a CSP. No second schema. | `csp_builder.py` | `test_csp_builder.py` |
| `csp.validator.validate_csp` | Checks structure and headline length. Fetches each span's cited bytes from the narration and splices them in as `span.text`. Rejects an impossible byte range. Clears confidence. | `csp_validator.py` | `test_csp_validator.py`, `test_engine_reasoning.py` |
| `epistemic.conflicts.classified_pairs`, `enrich_conflicts` | Pairs spans with the same (entity_key, claim_predicate) and classifies each pair with Allen relations. Same value: consistent. Different value, overlapping time: CONFLICT_DETECTED. Different value, sequential time: TEMPORAL_EVOLUTION, which becomes a PRECEDES edge. Marks the claims and nodes that cite a conflict. | `reasoning.py`, `csp_builder._engine_conflict_claims` | `test_engine_reasoning.py::TestAllenIntervals` |
| `epistemic.allen` | Interval relations, used directly by the demo and the audit UI to show why a pair is what it is. | `demo.py` | same |
| `epistemic.belnap` (`node_value`, `claim_value`, `dominant`) | Joins claim and node values (T, F, N, B) into the dominant derivation. Only nodes that cite a conflict are B. | `reasoning.py` | `TestBelnapAndEarcon` |
| `csp.earcon_rule.verified_cue` | Chooses the earcon from the dominant derivation and the conflict flag. | `reasoning.py` | `TestBelnapAndEarcon` |
| `csp.glance.glance_select` | Chooses the most important node to name first in the spoken follow-up prompt. | `csp_builder._build_voice_options` | `TestSpokenProjection` |
| `views.spec` (ViewSpec, ViewData, ViewDocument, `canonical_data_sha256`) | The run timeline and the two-run diff are `ViewDocument`s: a layout tree plus typed data (metrics, timeline, graph, table), with a SHA-256 of the data. Returned by `GET /runs` and `GET /diff`. | `views.py`, `view_templates/` | `test_views.py` |
| `views.validate.validate_view_spec` | Rejects a template whose component cannot show its data shape, or binds a name that does not exist. | `views.load_spec` | `TestTemplates` |
| `memory.sqlite.SqliteStore` | Storage, WAL mode, migrations. | `storage.py` | `test_server.py` |

### How spans make the engine's checks work

- `entity_key` is the component ("R1") or variable ("voltage_v"), the same in every run. Before this
  was `run:7:R1`, which never repeats, so the engine could not pair spans across runs.
- A parameter holds from its run until something changes it: `valid_from` is the run time and
  `valid_to` is open. A measurement is an observation, valid for one millisecond.
- A later run carries a copy of each touched key's latest earlier span, with id `ctx:<original id>`.
  The copy of a parameter is closed at the time of the new run, so the engine sees the old value
  meeting the new one (a legitimate change), not overlapping it. The copy cites the earlier run's own
  words, which the validator checks again.
- A narration that states an old value ("from 10k to 2200") also yields a `prior` span for it,
  valid until this run. If an earlier run left the part at a different value, the two overlap and the
  engine reports CONFLICT_DETECTED. Run 11 of the seeded demo is found this way, and no domain rule
  fires on it (`test_the_engine_found_it_even_though_no_domain_rule_fired`).
- Every span cites the clause that said it, not the whole narration. The ambiguous phrase gets its
  own span, so its claim cites exactly "it's better now".
- Runs are placed strictly after each other in time (`csp_builder._after`), and times are whole
  milliseconds, because the engine compares intervals exactly.

### What stays in the notebook

The engine finds contradictions between facts. These rules are about how a run was set up, so they
are the notebook's, driven by the profile (`notebook/checker.py`):
two components changed in one run, an ambiguous comparison with no reference run, and fit rules
("lower resistance should raise the voltage"). Their claims are marked CONFLICT_DETECTED by the
notebook and then joined with the engine's findings by Belnap and the earcon rule.

## Not used, and why

| Engine part | Why not |
|---|---|
| `epistemic.derivation.derive`, and so the `derive` step of `CspEnricher` | `derive` computes a claim's confidence by asking a classifier whether each cited span entails the claim (`SpanEntailmentClient`). The only real implementation is `CallsiteEntailment`, which uses Jev (tev1 on Ollama); that is deferred. A word-matching stand-in written here would make "confidence" reflect that matching code and not a classifier's judgment, so none is used. Claim confidence is therefore **not computed** and stays unset. The validator clears any supplied value, as the engine intends. Plug in a Jev entailment client later and call `derive` in `reasoning.enrich`. |
| `CspEnricher` as a whole | It needs the entailment client above and the engine's HITL risk classifier. The notebook has neither a classifier nor approvals (`hitl_proposal` is for approvals, not entries). |
| `enrich_with_open_conflicts` and the L4 store | It reclassifies spans against stored records in `open_conflicts`, which the engine's full pipeline creates. The notebook carries the earlier values with each run instead (the `ctx:` spans), which the pure `enrich_conflicts` handles. The result for a pair is the same classification. |
| `ledger/` | It tracks pinned and resolved decisions, not a record of stored runs. The notebook's audit record is its own hash chain (`notebook/eventlog.py`, checked by `ledger verify`). |
| `llm/` (LLMProvider) | The notebook needs no LLM. The narration is parsed by rules, so nothing is paraphrased. |
| `views.arranger`, `views.report` | They arrange and store project reports with a model. The notebook's views are fixed templates. |
| `desktop_compiler/*.ts` | The TypeScript reference renderer. The phone is a native Android app, and the web audit page is rendered from the same `ViewDocument` in Python. |
| `audit/rest.py`, `bridge/`, `voice/`, `agent/` | They belong to the engine's agent and session stack, which the notebook does not run. |
| `jev/` | No classifier is wired. The stub call sites that returned fixed values were removed. `notebook/advisor.py` is the seam: a Jev advisor would implement `Advisor` and add flags, and `apply_advice` guarantees it can never clear a conflict or remove a claim. |

## The causal answer

`notebook/tracer.py` ranks improvements by gain and treats equal gains, or a best run with two
changes, as "not isolated". A run the engine flagged as contradictory is set aside and named, not
credited. The confidence on the causal claim is `0.9 / (number of candidate changes)`. That number
is the notebook's own heuristic, not the engine's computed confidence, and it is documented here for
that reason.

## Behaviors worth knowing

- Two different readings of one variable in one run (`voltage now 5.0 and output 6.0`) have equal
  intervals and different values, so the engine reports a conflict. That is intended.
- A run's carried spans are only added when the earlier run's narration is known, because the
  validator must be able to check them.
- A note (`run:N:note:i`) is a span like the others: it cites its clause, the validator splices
  those words back, and it shows in the topology. Each note has its own entity key and an instant
  interval, so the engine never pairs two notes as a contradiction, and notes never carry values
  into the fit rules or the causal answer.
- Runs stored before this change use the old `run:N:` entity keys. They still load, but the engine
  does not pair them with new spans.
