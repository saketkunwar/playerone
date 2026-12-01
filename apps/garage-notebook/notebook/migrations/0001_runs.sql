-- Runs and clarifications for the Garage Lab Notebook app.
-- user_id is a storage and API column only. It is never part of the CSP.
CREATE TABLE runs (
    user_id TEXT NOT NULL,
    run_number INTEGER NOT NULL,
    request_id TEXT NOT NULL,
    captured_at TEXT NOT NULL,
    narration_text TEXT NOT NULL,
    csp_json TEXT NOT NULL,
    stored_at TEXT NOT NULL,
    PRIMARY KEY (user_id, run_number),
    UNIQUE (user_id, request_id)
);

CREATE TABLE clarifications (
    user_id TEXT NOT NULL,
    run_number INTEGER NOT NULL,
    request_id TEXT NOT NULL,
    reference_run INTEGER NOT NULL,
    answer_text TEXT NOT NULL,
    captured_at TEXT NOT NULL,
    stored_at TEXT NOT NULL,
    PRIMARY KEY (user_id, run_number),
    UNIQUE (user_id, request_id),
    FOREIGN KEY (user_id, run_number) REFERENCES runs (user_id, run_number)
);
