-- One row per evaluation, security or benchmark run. `details` holds what is needed to repeat it.
CREATE TABLE runs (
    id              TEXT PRIMARY KEY,
    kind            TEXT NOT NULL CHECK (kind IN ('quality', 'retrieval', 'security', 'benchmark')),
    status          TEXT NOT NULL CHECK (status IN ('running', 'finished', 'failed')),
    pipeline        TEXT NOT NULL,
    config_id       TEXT NOT NULL,
    dataset         TEXT NOT NULL,
    dataset_version TEXT NOT NULL,
    corpus_version  TEXT NOT NULL,
    total           INTEGER NOT NULL,
    created_at      TEXT NOT NULL,
    finished_at     TEXT,
    details         TEXT NOT NULL,
    summary         TEXT,
    error           TEXT
) STRICT;
CREATE INDEX runs_by_kind ON runs (kind, created_at);

-- Results are saved one at a time, so an interrupted run can be repeated without asking the model everything again.
CREATE TABLE results (
    run_id   TEXT NOT NULL REFERENCES runs (id) ON DELETE CASCADE,
    seq      INTEGER NOT NULL,
    case_id  TEXT NOT NULL,
    user_id  TEXT NOT NULL,
    question TEXT NOT NULL,
    result   TEXT NOT NULL,
    PRIMARY KEY (run_id, case_id)
) STRICT, WITHOUT ROWID;
CREATE INDEX results_by_question ON results (question, user_id);
