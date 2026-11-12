-- L4 source snapshots (capme-agent-frontend design "Data Models").
CREATE TABLE source_snapshots (source_id TEXT PRIMARY KEY, byte_length INTEGER NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('TEXT','PDF_TEXT','TURN_RECORD','WORK_DIFF','CHECK_RUN','FACTS','LEGACY')),
  created_at INTEGER NOT NULL);
CREATE TABLE source_titles (project_id TEXT NOT NULL, title TEXT NOT NULL, source_id TEXT NOT NULL
  REFERENCES source_snapshots, origin_path TEXT, from_ms INTEGER NOT NULL, to_ms INTEGER);
CREATE UNIQUE INDEX source_titles_current ON source_titles(project_id, title) WHERE to_ms IS NULL;
CREATE TABLE source_skips (project_id TEXT NOT NULL, path TEXT NOT NULL, reason TEXT NOT NULL,
  scanned_at INTEGER NOT NULL, PRIMARY KEY (project_id, path));
CREATE TABLE source_scan_state (project_id TEXT NOT NULL, path TEXT NOT NULL, size INTEGER NOT NULL,
  mtime_ns INTEGER NOT NULL, source_id TEXT NOT NULL, PRIMARY KEY (project_id, path));
INSERT INTO source_snapshots SELECT source_id, byte_length, 'LEGACY', registered_at FROM sources;
INSERT INTO source_titles SELECT '00000000-0000-4000-8000-000000000000', title, source_id, path, registered_at, NULL FROM sources;
DROP TABLE sources;
-- source_segments (FTS5) is kept; a project_id UNINDEXED column is added by rebuilding it:
CREATE VIRTUAL TABLE source_segments_new USING fts5(
  text, source_id UNINDEXED, project_id UNINDEXED, byte_start UNINDEXED, byte_end UNINDEXED, tokenize = 'unicode61');
INSERT INTO source_segments_new (text, source_id, project_id, byte_start, byte_end)
  SELECT text, source_id, '00000000-0000-4000-8000-000000000000', byte_start, byte_end FROM source_segments;
DROP TABLE source_segments;
ALTER TABLE source_segments_new RENAME TO source_segments;
