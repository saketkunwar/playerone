-- A tamper-evident record of what the notebook did. Each row holds the hash of the one before it,
-- so changing or removing a row breaks the chain from that point on. Rows are only ever added.
CREATE TABLE events (
    seq INTEGER PRIMARY KEY,
    at TEXT NOT NULL,
    kind TEXT NOT NULL,
    user_id TEXT NOT NULL,
    profile_id TEXT NOT NULL,
    subject TEXT NOT NULL,
    payload TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    hash TEXT NOT NULL UNIQUE
);

CREATE INDEX events_kind_subject ON events (kind, subject);
