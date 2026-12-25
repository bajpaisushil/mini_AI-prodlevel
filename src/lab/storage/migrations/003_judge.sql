-- What a judge said about one answer. Kept apart from `results`, so that several judges can grade the same run.
-- People are judges too: their rows have a judge such as 'human:alice'.
CREATE TABLE judgements (
    run_id     TEXT NOT NULL REFERENCES runs (id) ON DELETE CASCADE,
    case_id    TEXT NOT NULL,
    judge      TEXT NOT NULL,
    criterion  TEXT NOT NULL,
    value      REAL NOT NULL,
    reason     TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (run_id, case_id, judge, criterion)
) STRICT, WITHOUT ROWID;

-- What came out when a judge itself was tested.
CREATE TABLE judge_reports (
    id         INTEGER PRIMARY KEY,
    kind       TEXT NOT NULL CHECK (kind IN ('agreement', 'repeatability', 'position_bias')),
    judge      TEXT NOT NULL,
    model      TEXT NOT NULL,
    created_at TEXT NOT NULL,
    report     TEXT NOT NULL
) STRICT;
