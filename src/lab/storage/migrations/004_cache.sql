-- Answers a language model has already written. `key` covers everything that influenced the answer.
CREATE TABLE cached_answers (
    key        TEXT PRIMARY KEY,
    scope      TEXT NOT NULL,
    vector     BLOB,
    text       TEXT NOT NULL,
    created_at TEXT NOT NULL
) STRICT, WITHOUT ROWID;
CREATE INDEX cached_answers_by_scope ON cached_answers (scope);
CREATE INDEX cached_answers_by_age ON cached_answers (created_at);
