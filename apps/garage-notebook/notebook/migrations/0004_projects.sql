-- Projects: one thing being built, with one profile. Run numbers count per project.
-- Each profile that already has runs gets a default project whose id equals the profile id,
-- so every existing run key, admin URL and event subject ("<profile>:<run>") stays valid.

CREATE TABLE projects (
    user_id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    profile_id TEXT NOT NULL,
    name TEXT NOT NULL,
    created_at TEXT NOT NULL,
    archived INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, project_id)
);

INSERT INTO projects (user_id, project_id, profile_id, name, created_at, archived)
SELECT user_id, profile_id, profile_id,
       upper(substr(profile_id, 1, 1)) || substr(profile_id, 2) || ' notebook',
       MIN(captured_at), 0
FROM runs
GROUP BY user_id, profile_id;

ALTER TABLE clarifications RENAME TO clarifications_old;
ALTER TABLE runs RENAME TO runs_old;

CREATE TABLE runs (
    user_id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    profile_id TEXT NOT NULL DEFAULT 'electronics',
    run_number INTEGER NOT NULL,
    request_id TEXT NOT NULL,
    captured_at TEXT NOT NULL,
    narration_text TEXT NOT NULL,
    csp_json TEXT NOT NULL,
    stored_at TEXT NOT NULL,
    profile_hash TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (user_id, project_id, run_number),
    UNIQUE (user_id, request_id)
);

INSERT INTO runs (user_id, project_id, profile_id, run_number, request_id, captured_at,
                  narration_text, csp_json, stored_at, profile_hash)
SELECT user_id, profile_id, profile_id, run_number, request_id, captured_at,
       narration_text, csp_json, stored_at, profile_hash
FROM runs_old;

CREATE TABLE clarifications (
    user_id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    profile_id TEXT NOT NULL DEFAULT 'electronics',
    run_number INTEGER NOT NULL,
    request_id TEXT NOT NULL,
    reference_run INTEGER NOT NULL,
    answer_text TEXT NOT NULL,
    captured_at TEXT NOT NULL,
    stored_at TEXT NOT NULL,
    PRIMARY KEY (user_id, project_id, run_number),
    UNIQUE (user_id, request_id),
    FOREIGN KEY (user_id, project_id, run_number) REFERENCES runs (user_id, project_id, run_number)
);

INSERT INTO clarifications (user_id, project_id, profile_id, run_number, request_id, reference_run,
                            answer_text, captured_at, stored_at)
SELECT user_id, profile_id, profile_id, run_number, request_id, reference_run,
       answer_text, captured_at, stored_at
FROM clarifications_old;

DROP TABLE clarifications_old;
DROP TABLE runs_old;
