-- L3 Project_Report schema (capme-agent-frontend design A27; Req 27.1, 27.8).
CREATE TABLE view_markers (
  project_id TEXT NOT NULL, client_id TEXT NOT NULL, last_viewed_at TEXT NOT NULL,
  PRIMARY KEY (project_id, client_id));
CREATE TABLE project_reports (
  report_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, client_id TEXT NOT NULL,
  window_start TEXT NOT NULL, window_end TEXT NOT NULL, template_id TEXT NOT NULL,
  spec_json TEXT NOT NULL, arrangement_json TEXT, data_json TEXT NOT NULL,
  data_sha256 TEXT NOT NULL,
  layout TEXT NOT NULL CHECK (layout IN ('ARRANGED', 'DEFAULT')),
  created_at TEXT NOT NULL);
CREATE INDEX project_reports_project ON project_reports(project_id, created_at DESC);
