-- Domain profiles: each run belongs to a profile, and run numbers are counted per profile.
-- Existing rows become profile 'electronics' (the only domain before this change).
-- profile_hash is empty for those rows: it was not recorded then.

ALTER TABLE clarifications RENAME TO clarifications_old;
ALTER TABLE runs RENAME TO runs_old;

CREATE TABLE runs (
    user_id TEXT NOT NULL,
    profile_id TEXT NOT NULL DEFAULT 'electronics',
    run_number INTEGER NOT NULL,
    request_id TEXT NOT NULL,
    captured_at TEXT NOT NULL,
    narration_text TEXT NOT NULL,
    csp_json TEXT NOT NULL,
    stored_at TEXT NOT NULL,
    profile_hash TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (user_id, profile_id, run_number),
    UNIQUE (user_id, request_id)
);

INSERT INTO runs (user_id, profile_id, run_number, request_id, captured_at, narration_text,
                  csp_json, stored_at, profile_hash)
SELECT user_id, 'electronics', run_number, request_id, captured_at, narration_text,
       csp_json, stored_at, ''
FROM runs_old;

CREATE TABLE clarifications (
    user_id TEXT NOT NULL,
    profile_id TEXT NOT NULL DEFAULT 'electronics',
    run_number INTEGER NOT NULL,
    request_id TEXT NOT NULL,
    reference_run INTEGER NOT NULL,
    answer_text TEXT NOT NULL,
    captured_at TEXT NOT NULL,
    stored_at TEXT NOT NULL,
    PRIMARY KEY (user_id, profile_id, run_number),
    UNIQUE (user_id, request_id),
    FOREIGN KEY (user_id, profile_id, run_number) REFERENCES runs (user_id, profile_id, run_number)
);

INSERT INTO clarifications (user_id, profile_id, run_number, request_id, reference_run,
                            answer_text, captured_at, stored_at)
SELECT user_id, 'electronics', run_number, request_id, reference_run,
       answer_text, captured_at, stored_at
FROM clarifications_old;

DROP TABLE clarifications_old;
DROP TABLE runs_old;

-- Narrations the server refused, so "what did the phone hear" can be answered later.
CREATE TABLE rejections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    profile_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    captured_at TEXT NOT NULL,
    narration_text TEXT NOT NULL,
    error_code TEXT NOT NULL,
    message TEXT NOT NULL,
    stored_at TEXT NOT NULL,
    UNIQUE (user_id, request_id)
);
