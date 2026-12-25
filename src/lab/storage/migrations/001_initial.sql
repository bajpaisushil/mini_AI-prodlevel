-- Documents keep their cleaned text. Chunks are slices of it, so new chunk settings never need the original file.
CREATE TABLE documents (
    id          TEXT PRIMARY KEY,
    tenant_id   TEXT NOT NULL,
    owner_id    TEXT NOT NULL,
    title       TEXT NOT NULL,
    source_name TEXT NOT NULL,
    media_type  TEXT NOT NULL CHECK (media_type IN ('pdf', 'markdown', 'text')),
    sha256      TEXT NOT NULL,
    char_count  INTEGER NOT NULL,
    page_starts TEXT NOT NULL,
    warnings    TEXT NOT NULL,
    text        TEXT NOT NULL,
    created_at  TEXT NOT NULL
) STRICT;

-- Who may read a document: 'everyone', 'group:<name>' or 'user:<name>', always within the document's tenant.
CREATE TABLE document_readers (
    document_id TEXT NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    label       TEXT NOT NULL,
    PRIMARY KEY (document_id, label)
) STRICT, WITHOUT ROWID;

-- One row per distinct combination of chunking settings and embedding model.
CREATE TABLE indexes (
    id         TEXT PRIMARY KEY,
    config     TEXT NOT NULL,
    created_at TEXT NOT NULL
) STRICT;

-- A row here means the document is completely indexed. There is no "in progress" state to clean up.
CREATE TABLE index_documents (
    index_id    TEXT NOT NULL REFERENCES indexes (id),
    document_id TEXT NOT NULL REFERENCES documents (id),
    chunk_count INTEGER NOT NULL,
    indexed_at  TEXT NOT NULL,
    PRIMARY KEY (index_id, document_id)
) STRICT, WITHOUT ROWID;

-- Offsets only. The passage is cut out of documents.text when read, so the two can never disagree.
-- There is deliberately no ON DELETE CASCADE: it would skip the full-text and vector entries and orphan them.
CREATE TABLE chunks (
    seq         INTEGER PRIMARY KEY,
    id          TEXT NOT NULL UNIQUE,
    index_id    TEXT NOT NULL REFERENCES indexes (id),
    document_id TEXT NOT NULL REFERENCES documents (id),
    ordinal     INTEGER NOT NULL,
    char_start  INTEGER NOT NULL,
    char_end    INTEGER NOT NULL,
    heading     TEXT NOT NULL,
    page        INTEGER,
    UNIQUE (index_id, document_id, ordinal)
) STRICT;

-- Counts writes to the vector index, so a process can tell that its open copy is out of date.
CREATE TABLE vector_revision (value INTEGER NOT NULL) STRICT;
INSERT INTO vector_revision (value) VALUES (0);

CREATE TABLE traces (
    id            TEXT PRIMARY KEY,
    created_at    TEXT NOT NULL,
    tenant_id     TEXT NOT NULL,
    user_id       TEXT NOT NULL,
    pipeline      TEXT NOT NULL,
    config_id     TEXT NOT NULL,
    index_id      TEXT NOT NULL,
    question      TEXT NOT NULL,
    answer        TEXT,
    status        TEXT NOT NULL CHECK (status IN ('ok', 'error', 'cancelled')),
    error_code    TEXT,
    error_message TEXT,
    duration_ms   REAL NOT NULL
) STRICT;
CREATE INDEX traces_by_user ON traces (tenant_id, user_id, created_at);

CREATE TABLE spans (
    trace_id    TEXT NOT NULL REFERENCES traces (id) ON DELETE CASCADE,
    seq         INTEGER NOT NULL,
    parent      INTEGER,
    name        TEXT NOT NULL,
    start_ms    REAL NOT NULL,
    duration_ms REAL NOT NULL,
    status      TEXT NOT NULL,
    error       TEXT,
    attributes  TEXT NOT NULL,
    PRIMARY KEY (trace_id, seq)
) STRICT, WITHOUT ROWID;
