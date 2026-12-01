# Schema gaps

**No blocking gap.** The notebook is expressed entirely with the engine's CSP types, with no new type
and no second schema. The items below are things the schema has no field for. Each has a workaround in
use, and each is a candidate to raise with the engine owners.

| # | What the notebook needs | What the engine has | Workaround in use |
|---|---|---|---|
| 1 | A span that refers to a fact from an earlier CSP | A span cites one source by `source_title` and byte range, and the conflict check pairs spans within one CSP. Cross-CSP pairing uses the L4 store (`open_conflicts`). | A later run carries a copy of the earlier span with the id `ctx:<original id>`, citing the earlier narration. The validator checks it like any span. |
| 2 | A span kind (a change, a measurement, an earlier value, a quoted phrase) | `ProvenanceSpan` has no kind field. | The kind is the third segment of the span id (`run:7:change:0`, `run:7:meas:0`, `run:7:prior:0`, `run:7:phrase:0`). `notebook/state.py` reads it. |
| 3 | A unit on a span's value | `value` is a string. Units exist only on `MatrixAttribute.unit`. | The unit comes from the profile's variable. |
| 4 | A computed confidence without a classifier | `AuditClaim.confidence` is set only by `derive`, which needs a span-entailment client (Jev). | Left unset. See `docs/engine-usage.md`. |
| 5 | A reference to a stored CSP from a view | `ViewRef.kind` accepts `CSP`, `SPAN` and others, which fits. | None needed. |

Raise with the engine owners: #1 (a cross-CSP span reference) and #2 (a span kind). Both would let the
notebook drop an id convention.
