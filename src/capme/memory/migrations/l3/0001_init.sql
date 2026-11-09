-- L3 schema (design.md "L3 DDL"). The WAL pragma is set by the store on every connection.

CREATE TABLE csp_history (
  message_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, created_at INTEGER NOT NULL,
  turn_text TEXT, csp_json TEXT NOT NULL, origin_render_cell TEXT NOT NULL);
CREATE INDEX csp_history_created ON csp_history(created_at);

CREATE TABLE wire_journal (
  envelope_id TEXT PRIMARY KEY, client_id TEXT NOT NULL, seq INTEGER NOT NULL,
  envelope_json TEXT NOT NULL, created_at INTEGER NOT NULL);
CREATE UNIQUE INDEX wire_journal_order ON wire_journal(client_id, seq);

CREATE TABLE processed_envelopes (
  envelope_id TEXT PRIMARY KEY, client_id TEXT NOT NULL, processed_at INTEGER NOT NULL);
CREATE INDEX processed_envelopes_age ON processed_envelopes(processed_at);

CREATE TABLE ledger_entries (
  entry_id TEXT PRIMARY KEY, message_id TEXT, proposal_id TEXT, bluf_headline TEXT NOT NULL,
  csp_ref TEXT,
  status TEXT NOT NULL CHECK (status IN ('PINNED_UNRESOLVED','RESOLVED','SUPERSEDED','DECLINED')),
  defer_reason TEXT CHECK (defer_reason IN ('USER_PIN','HIGH_CRITICAL_DEFERRED','APPROVAL_TIMEOUT','GATE_UNAVAILABLE','CALIBRATION_QUESTION')),
  voice_note_transcript TEXT, created_at INTEGER NOT NULL, resolved_at INTEGER,
  CHECK ((COALESCE(defer_reason, '') = 'CALIBRATION_QUESTION') = (message_id IS NULL)),
  CHECK ((COALESCE(defer_reason, '') = 'CALIBRATION_QUESTION') = (csp_ref IS NULL)),
  CHECK ((status = 'PINNED_UNRESOLVED') = (resolved_at IS NULL)));
CREATE UNIQUE INDEX ledger_one_open_per_message ON ledger_entries(message_id)
  WHERE status = 'PINNED_UNRESOLVED' AND message_id IS NOT NULL;
CREATE INDEX ledger_hydration ON ledger_entries(status, defer_reason, created_at);

CREATE TABLE hitl_proposals (
  proposal_id TEXT PRIMARY KEY, message_id TEXT NOT NULL, proposal_json TEXT NOT NULL,
  risk_tier TEXT NOT NULL, reversible REAL NOT NULL, allowed_surfaces TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('AWAITING','DEFERRED','EXECUTING','EXECUTED','DECLINED')),
  deadline_at INTEGER, created_at INTEGER NOT NULL, decided_at INTEGER);
CREATE INDEX hitl_deadline ON hitl_proposals(status, deadline_at);

CREATE TABLE feedback_events (
  feedback_id TEXT PRIMARY KEY, message_id TEXT NOT NULL, payload_json TEXT, raw_text TEXT,
  classified INTEGER NOT NULL, destination TEXT, received_at INTEGER NOT NULL);

CREATE TABLE interactions (
  interaction_id TEXT PRIMARY KEY, message_id TEXT NOT NULL, action TEXT NOT NULL,
  element_ref_json TEXT, at_ms INTEGER NOT NULL);

CREATE TABLE policy_entries (                 -- THIS_CONTEXT values
  policy_key TEXT PRIMARY KEY, value_json TEXT NOT NULL, updated_at INTEGER NOT NULL);

CREATE TABLE policy_diffs (
  diff_id TEXT PRIMARY KEY, created_at INTEGER NOT NULL, layer TEXT NOT NULL, policy_key TEXT NOT NULL,
  scope TEXT NOT NULL, before_json TEXT, after_json TEXT, cause_json TEXT NOT NULL, reverted_at INTEGER);

CREATE TABLE staged_policy_changes (
  change_id TEXT PRIMARY KEY, layer TEXT NOT NULL, payload_json TEXT NOT NULL, created_at INTEGER NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('STAGED','ACTIVATED','REJECTED')));

CREATE TABLE artifact_versions (
  artifact TEXT NOT NULL, version INTEGER NOT NULL, layer TEXT NOT NULL, blob BLOB NOT NULL,
  metrics_json TEXT, created_at INTEGER NOT NULL,
  state TEXT NOT NULL CHECK (state IN ('ACTIVE','PREVIOUS','CANDIDATE','REJECTED')),
  PRIMARY KEY (artifact, version));
CREATE UNIQUE INDEX artifact_one_active ON artifact_versions(artifact) WHERE state = 'ACTIVE';

CREATE TABLE prompt_versions (
  version INTEGER PRIMARY KEY, system_template TEXT NOT NULL, exemplars_json TEXT NOT NULL,
  created_at INTEGER NOT NULL, status TEXT NOT NULL, regression_report_json TEXT);

CREATE TABLE calibration_labels (
  label_id TEXT PRIMARY KEY, question TEXT NOT NULL, raw_prob REAL NOT NULL, outcome INTEGER NOT NULL,
  source_kind TEXT NOT NULL CHECK (source_kind IN ('WRONG_WITH_CORRECTION','INCIDENT','ROLLBACK')),
  source_ref TEXT NOT NULL, created_at INTEGER NOT NULL);

CREATE TABLE question_budget (local_date TEXT PRIMARY KEY, asked_count INTEGER NOT NULL);

CREATE TABLE reconciliation_counters (
  rule_id TEXT PRIMARY KEY, consecutive_count INTEGER NOT NULL, open_entry_id TEXT);
