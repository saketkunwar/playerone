-- L3 agent schema (capme-agent-frontend design "Data Models", DA-4).
CREATE TABLE projects (
  project_id TEXT PRIMARY KEY, name TEXT NOT NULL, root TEXT NOT NULL, config_json TEXT NOT NULL,
  archived INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL);
CREATE UNIQUE INDEX projects_name_active ON projects(name) WHERE archived = 0;
CREATE UNIQUE INDEX projects_root_active ON projects(root) WHERE archived = 0;

CREATE TABLE agent_sessions (
  agent_session_id TEXT PRIMARY KEY, backend_session_id TEXT, project_id TEXT NOT NULL REFERENCES projects,
  backend TEXT NOT NULL CHECK (backend IN ('KIRO_ACP','DIRECT')), mode TEXT, title TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('STARTING','IDLE','RUNNING','WAITING_ON_USER','STALLED',
                                         'SUSPENDED','INTERRUPTED','FAILED','CLOSED')),
  ungated_hold INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL, last_activity_at INTEGER NOT NULL);
CREATE INDEX agent_sessions_project ON agent_sessions(project_id, last_activity_at DESC);

CREATE TABLE agent_events (
  agent_session_id TEXT NOT NULL, seq INTEGER NOT NULL, turn_index INTEGER NOT NULL,
  kind TEXT NOT NULL, received_at INTEGER NOT NULL, payload_json TEXT NOT NULL,
  PRIMARY KEY (agent_session_id, seq));

CREATE TABLE turn_record_lines (
  agent_session_id TEXT NOT NULL, turn_index INTEGER NOT NULL, line_no INTEGER NOT NULL,
  line TEXT NOT NULL, final INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (agent_session_id, turn_index, line_no));
CREATE TABLE turn_records (
  agent_session_id TEXT NOT NULL, turn_index INTEGER NOT NULL, record_sha256 TEXT NOT NULL,
  prev_record_sha256 TEXT NOT NULL, byte_length INTEGER NOT NULL, source_id TEXT NOT NULL,
  presenter_status TEXT, presenter_message_id TEXT, created_at INTEGER NOT NULL,
  PRIMARY KEY (agent_session_id, turn_index));
-- Immutability triggers: reject UPDATE/DELETE on final lines and on turn_records unless
-- the connection set the session-delete marker table row for this agent_session_id.
CREATE TABLE deletion_marker (agent_session_id TEXT PRIMARY KEY);
CREATE TRIGGER trl_no_update BEFORE UPDATE ON turn_record_lines WHEN OLD.final = 1
  BEGIN SELECT RAISE(ABORT, 'turn record is immutable'); END;
CREATE TRIGGER trl_no_delete BEFORE DELETE ON turn_record_lines
  WHEN OLD.final = 1 AND NOT EXISTS (SELECT 1 FROM deletion_marker d WHERE d.agent_session_id = OLD.agent_session_id)
  BEGIN SELECT RAISE(ABORT, 'turn record is immutable'); END;
-- Only presenter_status and presenter_message_id may change after insert.
CREATE TRIGGER tr_no_update BEFORE UPDATE ON turn_records
  WHEN OLD.agent_session_id <> NEW.agent_session_id OR OLD.turn_index <> NEW.turn_index
       OR OLD.record_sha256 <> NEW.record_sha256 OR OLD.prev_record_sha256 <> NEW.prev_record_sha256
       OR OLD.byte_length <> NEW.byte_length OR OLD.source_id <> NEW.source_id
       OR OLD.created_at <> NEW.created_at
  BEGIN SELECT RAISE(ABORT, 'turn record is immutable'); END;
CREATE TRIGGER tr_no_delete BEFORE DELETE ON turn_records
  WHEN NOT EXISTS (SELECT 1 FROM deletion_marker d WHERE d.agent_session_id = OLD.agent_session_id)
  BEGIN SELECT RAISE(ABORT, 'turn record is immutable'); END;

CREATE TABLE permission_requests (
  request_key TEXT PRIMARY KEY,                 -- <agent_session_id>:<turn_index>:<json-rpc id>
  agent_session_id TEXT NOT NULL, turn_index INTEGER NOT NULL, tool_call_id TEXT,
  proposal_id TEXT UNIQUE, state TEXT NOT NULL CHECK (state IN
    ('RECEIVED','PROPOSED','AWAITING','HELD','ALLOWED','REJECTED','EXPIRED','CANCELLED')),
  option_sent TEXT, received_at INTEGER NOT NULL, answered_at INTEGER,
  CHECK ((state IN ('ALLOWED','REJECTED','EXPIRED','CANCELLED')) = (answered_at IS NOT NULL)));
CREATE TABLE agent_actions (
  proposal_id TEXT PRIMARY KEY, action_kind TEXT NOT NULL, target_resource TEXT NOT NULL,
  target_scope TEXT NOT NULL, state_before_json TEXT, state_after_json TEXT, view_json TEXT NOT NULL);

CREATE TABLE ungated_actions (
  ungated_id TEXT PRIMARY KEY, agent_session_id TEXT NOT NULL, turn_index INTEGER NOT NULL,
  source TEXT NOT NULL CHECK (source IN ('tool_call','work_diff')), detail_json TEXT NOT NULL,
  ledger_entry_id TEXT NOT NULL, created_at INTEGER NOT NULL);

CREATE TABLE work_diffs (
  agent_session_id TEXT NOT NULL, turn_index INTEGER NOT NULL, available INTEGER NOT NULL,
  entries_json TEXT NOT NULL, source_id TEXT, PRIMARY KEY (agent_session_id, turn_index));
CREATE TABLE check_runs (
  check_run_id TEXT PRIMARY KEY, agent_session_id TEXT NOT NULL, project_id TEXT NOT NULL,
  name TEXT NOT NULL, argv_json TEXT NOT NULL, started_at INTEGER NOT NULL, ended_at INTEGER,
  result TEXT CHECK (result IN ('EXITED','TIMEOUT','OUT_OF_MEMORY','REFUSED')), exit_code INTEGER,
  source_id TEXT);

CREATE TABLE csp_citations (message_id TEXT NOT NULL, source_id TEXT NOT NULL, PRIMARY KEY (message_id, source_id));
CREATE TABLE turn_record_spans (agent_session_id TEXT NOT NULL, turn_index INTEGER NOT NULL,
  source_id TEXT NOT NULL, byte_start INTEGER NOT NULL, byte_end INTEGER NOT NULL);

CREATE TABLE agent_processes (
  agent_session_id TEXT NOT NULL, pid INTEGER NOT NULL, pgid INTEGER NOT NULL, unit TEXT,
  started_at INTEGER NOT NULL, ended_at INTEGER, PRIMARY KEY (agent_session_id, started_at));

CREATE TABLE budget_ledger (project_id TEXT NOT NULL, local_date TEXT NOT NULL, metric TEXT NOT NULL,
  amount REAL NOT NULL, PRIMARY KEY (project_id, local_date, metric));
CREATE TABLE budget_warnings (project_id TEXT NOT NULL, local_date TEXT NOT NULL, metric TEXT NOT NULL,
  PRIMARY KEY (project_id, local_date, metric));

CREATE TABLE turn_metrics (agent_session_id TEXT NOT NULL, turn_index INTEGER NOT NULL, backend TEXT NOT NULL,
  first_event_ms INTEGER, first_text_ms INTEGER, duration_ms INTEGER, presenter_ms INTEGER,
  credits REAL, input_tokens INTEGER, output_tokens INTEGER, PRIMARY KEY (agent_session_id, turn_index));
CREATE TABLE permission_waits (request_key TEXT PRIMARY KEY, wait_ms INTEGER NOT NULL);

-- Rebuild hitl_proposals: message_id nullable when agent_session_id is set.
CREATE TABLE hitl_proposals_new (
  proposal_id TEXT PRIMARY KEY, message_id TEXT, agent_session_id TEXT, proposal_json TEXT NOT NULL,
  risk_tier TEXT NOT NULL, reversible REAL NOT NULL, allowed_surfaces TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('AWAITING','DEFERRED','EXECUTING','EXECUTED','DECLINED')),
  deadline_at INTEGER, created_at INTEGER NOT NULL, decided_at INTEGER,
  CHECK ((message_id IS NOT NULL) OR (agent_session_id IS NOT NULL)));
INSERT INTO hitl_proposals_new (proposal_id, message_id, agent_session_id, proposal_json, risk_tier, reversible,
  allowed_surfaces, status, deadline_at, created_at, decided_at)
  SELECT proposal_id, message_id, NULL, proposal_json, risk_tier, reversible, allowed_surfaces, status,
         deadline_at, created_at, decided_at FROM hitl_proposals;
DROP TABLE hitl_proposals;
ALTER TABLE hitl_proposals_new RENAME TO hitl_proposals;
CREATE INDEX hitl_deadline ON hitl_proposals(status, deadline_at);

-- Rebuild ledger_entries: agent entries have no message_id/csp_ref; new defer reason UNGATED_ACTION.
CREATE TABLE ledger_entries_new (
  entry_id TEXT PRIMARY KEY, message_id TEXT, proposal_id TEXT, agent_session_id TEXT,
  bluf_headline TEXT NOT NULL, csp_ref TEXT,
  status TEXT NOT NULL CHECK (status IN ('PINNED_UNRESOLVED','RESOLVED','SUPERSEDED','DECLINED')),
  defer_reason TEXT CHECK (defer_reason IN ('USER_PIN','HIGH_CRITICAL_DEFERRED','APPROVAL_TIMEOUT',
                           'GATE_UNAVAILABLE','CALIBRATION_QUESTION','UNGATED_ACTION')),
  voice_note_transcript TEXT, created_at INTEGER NOT NULL, resolved_at INTEGER,
  -- engine rule kept: calibration questions have no message; other entries need a message
  -- unless they belong to an agent session (permission and ungated entries).
  CHECK (NOT (COALESCE(defer_reason,'') = 'CALIBRATION_QUESTION' AND message_id IS NOT NULL)),
  CHECK (message_id IS NOT NULL OR COALESCE(defer_reason,'') = 'CALIBRATION_QUESTION' OR agent_session_id IS NOT NULL),
  CHECK ((message_id IS NULL) = (csp_ref IS NULL)),
  CHECK ((status = 'PINNED_UNRESOLVED') = (resolved_at IS NULL)));
INSERT INTO ledger_entries_new (entry_id, message_id, proposal_id, agent_session_id, bluf_headline, csp_ref,
  status, defer_reason, voice_note_transcript, created_at, resolved_at)
  SELECT entry_id, message_id, proposal_id, NULL, bluf_headline, csp_ref, status, defer_reason,
         voice_note_transcript, created_at, resolved_at FROM ledger_entries;
DROP TABLE ledger_entries;
ALTER TABLE ledger_entries_new RENAME TO ledger_entries;
CREATE UNIQUE INDEX ledger_one_open_per_message ON ledger_entries(message_id)
  WHERE status = 'PINNED_UNRESOLVED' AND message_id IS NOT NULL;
CREATE UNIQUE INDEX ledger_one_open_per_proposal ON ledger_entries(proposal_id)
  WHERE status = 'PINNED_UNRESOLVED' AND proposal_id IS NOT NULL;
CREATE INDEX ledger_hydration ON ledger_entries(status, defer_reason, created_at);
