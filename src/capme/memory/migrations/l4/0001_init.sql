-- L4 schema (design.md "L4 DDL"). The WAL pragma is set by the store on every connection.

CREATE TABLE sources (
  source_id TEXT PRIMARY KEY,                  -- sha256 of content
  title TEXT NOT NULL UNIQUE, path TEXT NOT NULL, byte_length INTEGER NOT NULL, registered_at INTEGER NOT NULL);

CREATE VIRTUAL TABLE source_segments USING fts5(
  text, source_id UNINDEXED, byte_start UNINDEXED, byte_end UNINDEXED, tokenize = 'unicode61');

CREATE TABLE provenance_spans (
  row_id INTEGER PRIMARY KEY, message_id TEXT NOT NULL, span_id TEXT NOT NULL, source_id TEXT NOT NULL,
  source_title TEXT NOT NULL, byte_start INTEGER NOT NULL, byte_end INTEGER NOT NULL,
  entity_key TEXT, claim_predicate TEXT, value TEXT,
  valid_from_ms INTEGER, valid_to_ms INTEGER,  -- NULL = -inf / +inf
  recorded_at_ms INTEGER,
  tx_from_ms INTEGER NOT NULL, tx_to_ms INTEGER, -- transaction time; tx_to NULL = current record
  UNIQUE (message_id, span_id));
CREATE INDEX spans_key_current ON provenance_spans(entity_key, claim_predicate, tx_to_ms);

CREATE TABLE open_conflicts (
  entity_key TEXT NOT NULL, claim_predicate TEXT NOT NULL, opened_at INTEGER NOT NULL, closed_at INTEGER,
  PRIMARY KEY (entity_key, claim_predicate, opened_at));

CREATE TABLE salience_priors (
  concept_key TEXT PRIMARY KEY, delta REAL NOT NULL CHECK (delta BETWEEN -0.3 AND 0.3),
  version INTEGER NOT NULL, updated_at INTEGER NOT NULL);

CREATE TABLE salience_evidence (
  evidence_id TEXT PRIMARY KEY, concept_key TEXT NOT NULL, message_id TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('MISSED_ITEM','NOT_USEFUL','SKIP')), weight REAL NOT NULL, at_ms INTEGER NOT NULL);

CREATE TABLE jev_decisions (
  decision_id TEXT PRIMARY KEY, call_site TEXT NOT NULL, inputs_sha256 TEXT NOT NULL,
  outputs_json TEXT NOT NULL, model_version TEXT NOT NULL, latency_ms REAL NOT NULL,
  safe_default_applied INTEGER NOT NULL, created_at INTEGER NOT NULL);
CREATE INDEX jev_decisions_site_time ON jev_decisions(call_site, created_at);

CREATE TABLE risk_cache (
  proposal_sha256 TEXT PRIMARY KEY, risk_tier TEXT NOT NULL, reversible REAL NOT NULL,
  model_version TEXT NOT NULL, created_at INTEGER NOT NULL);
