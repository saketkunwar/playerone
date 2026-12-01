# Garage Lab Notebook - Design

## CSP Mapping

### 1. ProvenanceSpan (provenance_ledger)

Each narrated fact becomes a ProvenanceSpan with:
- `entity_key`: "run:{n}:{component}" (e.g., "run:1:R1")
- `claim_predicate`: property name ("resistance_ohms", "voltage_v")
- `value`: measured value ("10000", "5.2")
- `valid_from`/`valid_to`: when the condition held (set to run timestamp)
- `recorded_at`: when narrated
- `span_id`: unique ID like "run:1:R1:resistance"
- `source_title`: "voice:narration:1"

### 2. AuditClaim (audit_claims)

Each run has claims:
- `statement`: human-readable summary
- `derivation`: DIRECT_EXTRACTION, MULTI_HOP_INFERENCE, CONFLICT_DETECTED
- `cited_span_ids`: list of span IDs this claim references
- `confidence`: computed (never from LLM)

### 3. VisualTopology

- `topology_kind`: TEMPORAL_TIMELINE for run sequence
- Nodes: one per run with status (NOMINAL, CONFLICT)
- Edges: PRECEDES from run N to run N+1
- `node.status`: CONFLICT for flagged runs

### 4. ComparativeMatrix

- `entities`: runs as rows
- `attributes`: parameters and measurements as columns
- `cells`: values with span_id citations
- Used for side-by-side run comparison

### 5. SpokenProjection

- `bluf_headline`: spoken confirmation ("Run 7: 4.7kΩ, 5.6V")
- `voice_options_prompt`: follow-up commands
- `grammar_triggers`: voice commands ("compare to run 6", "which change caused it", "rerun")

### 6. EpistemicSummary

- `earcon_cue`: CHIME_VERIFIED, ALERT_CONFLICT, PROMPT_HITL
- `dominant_derivation`: DIRECT_EXTRACTION, CONFLICT_DETECTED, etc.
- `has_unresolved_conflict`: boolean

### 7. GlossaryEntry

Define domain terms:
- "run": "one experiment entry"
- "variable": "measured parameter like resistance or voltage"

## Checker Rules (Deterministic, Never LLM)

### (a) Measurement doesn't fit claimed change

**Rule**: If change is "decrease resistance", voltage should increase (for constant current) or current should increase (for constant voltage).

**Implementation**: Parse claim predicates, check value trends against expected physical relationships.

### (b) Two changes made in one run

**Rule**: If multiple entity_keys change in the same run (same valid_from timestamp), cause cannot be isolated.

**Implementation**: Group spans by run prefix, count distinct entity_keys with changed values.

### (c) Ambiguous comparison phrase

**Rule**: Phrases like "it's better now" lack reference point. Need "better than run N" or "improved by X".

**Implementation**: Text pattern matching for ambiguous comparative phrases.

## Voice Query Handling

**Query**: "which change actually caused the improvement?"

**Answer**:
1. Find runs where metric improved (e.g., voltage increased)
2. Trace which span changes preceded the improvement
3. Use MULTI_HOP_INFERENCE derivation
4. Cite span IDs and run numbers in headline

## Data Flow

1. Parse narration → extract changes, measurements
2. Build ProvenanceSpans with entity_key, claim_predicate, value
3. Run deterministic checkers
4. Mark conflicts with CONFLICT_DETECTED derivation
5. Build VisualTopology with PRECEDES edges
6. Build ComparativeMatrix for run comparison
7. Generate SpokenProjection with bluf_headline
8. Emit earcon_cue based on conflict status

## Template

Desktop rendering uses View_Spec with:
- Timeline of runs (TEMPORAL_TIMELINE)
- Side-by-side diff (STATE_DIFF)
- Conflict indicators on nodes