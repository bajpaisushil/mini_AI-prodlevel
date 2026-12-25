"""Documents, their readers, and the chunk and full-text index built from them.

SQLite is the authority on what exists and who may read it. The vector index holds a copy that can lag behind, so every
result that leaves this layer has been checked here first.
"""

import hashlib
import json
import re
import sqlite3
from collections.abc import Iterable, Sequence

from lab.core.errors import NotFound
from lab.core.types import Chunk, Document, Principal
from lab.storage.db import Database, now

_READERS = "(SELECT json_group_array(label) FROM document_readers WHERE document_id = d.id) AS readers"
_CHUNK_COLUMNS = """
    c.id, c.document_id, c.ordinal, c.char_start, c.char_end, c.heading, c.page,
    substr(d.text, c.char_start + 1, c.char_end - c.char_start) AS text
"""


def readable_by(principal: Principal) -> tuple[str, dict[str, str]]:
    """SQL condition on `documents d` that holds only for documents this person may read, with its parameters."""
    labels = {f"label_{i}": label for i, label in enumerate(principal.labels)}
    condition = f"""(d.tenant_id = :tenant AND EXISTS (
        SELECT 1 FROM document_readers r
        WHERE r.document_id = d.id AND r.label IN ({", ".join(f":{name}" for name in labels)})
    ))"""  # noqa: S608 - only generated parameter names are interpolated
    return condition, {"tenant": principal.tenant_id, **labels}


def match_expression(question: str) -> str | None:
    """Turn free text into a safe FTS5 query: every word quoted, joined with OR.

    FTS5 has its own query language, so a raw question containing a quote, a colon or the word NOT would be a syntax
    error or a different search. BM25 already gives common words little weight, so no stop-word list is needed.
    """
    words = dict.fromkeys(re.findall(r"\w+", question.lower()))
    return " OR ".join(f'"{word}"' for word in words) or None


class DocumentStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    # Reading. Everything that returns content takes a principal.

    def get(self, principal: Principal, document_id: str) -> Document:
        found = self._select(principal, "d.id = :id", {"id": document_id})
        if not found:
            raise NotFound("no such document")
        return found[0]

    def readable(self, principal: Principal) -> list[Document]:
        return self._select(principal, "1 = 1", {})

    def _select(self, principal: Principal, condition: str, params: dict[str, str]) -> list[Document]:
        readable, reader_params = readable_by(principal)
        with self._db.read() as db:
            rows = db.execute(
                f"""SELECT d.*, {_READERS}
                    FROM documents d WHERE {readable} AND {condition} ORDER BY d.created_at, d.id""",  # noqa: S608
                {**reader_params, **params},
            ).fetchall()
        return [_document(row) for row in rows]

    def chunks_of(self, principal: Principal, index_id: str, document_id: str) -> list[Chunk]:
        self.get(principal, document_id)
        with self._db.read() as db:
            rows = db.execute(
                f"""SELECT {_CHUNK_COLUMNS} FROM chunks c JOIN documents d ON d.id = c.document_id
                    WHERE c.index_id = ? AND c.document_id = ? ORDER BY c.ordinal""",  # noqa: S608
                (index_id, document_id),
            ).fetchall()
        return [_chunk(row) for row in rows]

    def readable_chunks(
        self, principal: Principal, index_id: str, chunk_ids: Sequence[str]
    ) -> dict[str, tuple[Chunk, str, str]]:
        """Look up chunks with the title and owner of their document, silently dropping any this person may not read.

        This is the second permission check. The first runs inside the search, but the vector index can still return
        chunks of documents that were deleted or restricted a moment ago.
        """
        readable, params = readable_by(principal)
        with self._db.read() as db:
            rows = db.execute(
                f"""SELECT {_CHUNK_COLUMNS}, d.title, d.owner_id FROM chunks c JOIN documents d ON d.id = c.document_id
                    WHERE c.index_id = :index_id AND {readable}
                      AND c.id IN (SELECT value FROM json_each(:ids))""",  # noqa: S608
                {**params, "index_id": index_id, "ids": json.dumps(list(chunk_ids))},
            ).fetchall()
        return {row["id"]: (_chunk(row), row["title"], row["owner_id"]) for row in rows}

    def search_text(self, principal: Principal, index_id: str, question: str, limit: int) -> list[tuple[str, float]]:
        """BM25 search. Returns (chunk id, score) with the best match first and higher scores better."""
        match = match_expression(question)
        if match is None:
            return []
        readable, params = readable_by(principal)
        table = _fts_table(index_id, principal.tenant_id)
        with self._db.read() as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (table,)).fetchone():
                return []  # nobody in this tenant has indexed anything yet
            rows = db.execute(
                # FTS5 reports better matches as more negative numbers, hence the minus sign.
                f"""SELECT c.id, -bm25({table}) AS score FROM {table}
                    JOIN chunks c ON c.seq = {table}.rowid JOIN documents d ON d.id = c.document_id
                    WHERE {table} MATCH :match AND {readable} ORDER BY score DESC, c.seq LIMIT :limit""",  # noqa: S608
                {**params, "match": match, "limit": limit},
            ).fetchall()
        return [(row["id"], row["score"]) for row in rows]

    # Index bookkeeping.

    def is_indexed(self, index_id: str, document_id: str) -> bool:
        with self._db.read() as db:
            query = "SELECT 1 FROM index_documents WHERE index_id = ? AND document_id = ?"
            return db.execute(query, (index_id, document_id)).fetchone() is not None

    def unindexed(self, index_id: str, principal: Principal | None = None) -> list[str]:
        """Ids of documents missing from an index, limited to what `principal` may read when one is given."""
        readable, params = readable_by(principal) if principal else ("1 = 1", {})
        with self._db.read() as db:
            rows = db.execute(
                f"""SELECT d.id FROM documents d WHERE {readable} AND NOT EXISTS (
                        SELECT 1 FROM index_documents i WHERE i.document_id = d.id AND i.index_id = :index_id
                    ) ORDER BY d.created_at, d.id""",  # noqa: S608
                {**params, "index_id": index_id},
            ).fetchall()
        return [row["id"] for row in rows]

    def indexed(self, index_id: str) -> dict[str, dict[str, int]]:
        """For each tenant, its documents in this index and how many chunks each of them has."""
        with self._db.read() as db:
            rows = db.execute(
                """SELECT d.tenant_id, d.id, i.chunk_count
                   FROM index_documents i JOIN documents d ON d.id = i.document_id
                   WHERE i.index_id = ? ORDER BY d.created_at, d.id""",
                (index_id,),
            ).fetchall()
        found: dict[str, dict[str, int]] = {}
        for row in rows:
            found.setdefault(row["tenant_id"], {})[row["id"]] = row["chunk_count"]
        return found

    def revision(self) -> int:
        with self._db.read() as db:
            return int(db.execute("SELECT value FROM vector_revision").fetchone()[0])

    def source(self, document_id: str) -> tuple[Document, str, tuple[int, ...]]:
        """The document with its full text and page offsets. For the indexer only: there is no permission check."""
        with self._db.read() as db:
            row = db.execute(
                f"SELECT d.*, {_READERS} FROM documents d WHERE d.id = ?",  # noqa: S608
                (document_id,),
            ).fetchone()
        if row is None:
            raise NotFound("no such document")
        return _document(row), row["text"], tuple(json.loads(row["page_starts"]))


# Writing. These take an open transaction because a document, its chunks, its full-text rows and its vectors must all
# appear together. lab.retrieval.ingest owns that transaction.


def insert_document(tx: sqlite3.Connection, document: Document, text: str, page_starts: Sequence[int]) -> None:
    tx.execute(
        """INSERT INTO documents (id, tenant_id, owner_id, title, source_name, media_type, sha256, char_count,
                                  page_starts, warnings, text, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            document.id,
            document.tenant_id,
            document.owner_id,
            document.title,
            document.source_name,
            document.media_type,
            document.sha256,
            document.char_count,
            json.dumps(list(page_starts)),
            json.dumps(list(document.warnings), ensure_ascii=False),
            text,
            document.created_at,
        ),
    )
    tx.executemany(
        "INSERT INTO document_readers (document_id, label) VALUES (?, ?)",
        [(document.id, label) for label in document.readers],
    )


def insert_chunks(
    tx: sqlite3.Connection, index_id: str, index_config: str, document: Document, chunks: Iterable[Chunk]
) -> None:
    tx.execute(
        "INSERT OR IGNORE INTO indexes (id, config, created_at) VALUES (?, ?, ?)", (index_id, index_config, now())
    )
    # Each index gets its own full-text table per tenant. BM25 scores depend on how rare a word is in the whole table.
    # In a shared one, a second experiment would change the scores of the first, and one company's documents would
    # leave a faint trace in the results of another.
    # content='' stores only the inverted index, because the text already lives in documents.
    table = _fts_table(index_id, document.tenant_id)
    tx.execute(
        f"""CREATE VIRTUAL TABLE IF NOT EXISTS {table} USING fts5(
                body, content='', contentless_delete=1, tokenize='porter unicode61 remove_diacritics 2')"""
    )
    count = 0
    for chunk in chunks:
        row = tx.execute(
            """INSERT INTO chunks (id, index_id, document_id, ordinal, char_start, char_end, heading, page)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                chunk.id,
                index_id,
                document.id,
                chunk.ordinal,
                chunk.start,
                chunk.end,
                chunk.heading,
                chunk.page,
            ),
        )
        tx.execute(
            f"INSERT INTO {table} (rowid, body) VALUES (?, ?)",  # noqa: S608
            (row.lastrowid, chunk.search_text),
        )
        count += 1
    tx.execute("INSERT INTO index_documents VALUES (?, ?, ?, ?)", (index_id, document.id, count, now()))


def delete_document(tx: sqlite3.Connection, document_id: str) -> list[str]:
    """Remove a document from SQLite. Returns the indexes whose vectors the caller must now remove."""
    query = "SELECT index_id FROM index_documents WHERE document_id = ?"
    index_ids = [row["index_id"] for row in tx.execute(query, (document_id,))]
    tenant_id = tx.execute("SELECT tenant_id FROM documents WHERE id = ?", (document_id,)).fetchone()[0]
    for index_id in index_ids:
        tx.execute(
            f"""DELETE FROM {_fts_table(index_id, tenant_id)} WHERE rowid IN (
                    SELECT seq FROM chunks WHERE index_id = ? AND document_id = ?)""",  # noqa: S608
            (index_id, document_id),
        )
    tx.execute("DELETE FROM index_documents WHERE document_id = ?", (document_id,))
    tx.execute("DELETE FROM chunks WHERE document_id = ?", (document_id,))
    tx.execute("DELETE FROM documents WHERE id = ?", (document_id,))
    # Cached answers may quote the document. They could never be found again, but deleted should mean deleted.
    tx.execute("DELETE FROM cached_answers")
    return index_ids


def expected_vectors(tx: sqlite3.Connection, index_id: str) -> dict[str, dict[str, tuple[str, frozenset[str]]]]:
    """By tenant and chunk id: the document of the chunk, and who may read it. The vectors must say the same."""
    found: dict[str, dict[str, tuple[str, frozenset[str]]]] = {}
    query = f"""SELECT c.id, c.document_id, d.tenant_id, {_READERS}
                FROM chunks c JOIN documents d ON d.id = c.document_id WHERE c.index_id = ?"""  # noqa: S608
    for row in tx.execute(query, (index_id,)):
        entry = (row["document_id"], frozenset(json.loads(row["readers"])))
        found.setdefault(row["tenant_id"], {})[row["id"]] = entry
    return found


def current_revision(tx: sqlite3.Connection) -> int:
    return int(tx.execute("SELECT value FROM vector_revision").fetchone()[0])


def advance_revision(tx: sqlite3.Connection) -> None:
    tx.execute("UPDATE vector_revision SET value = value + 1")


def _fts_table(index_id: str, tenant_id: str) -> str:
    # The name becomes part of the SQL text, which parameters cannot express, so build it from hex digits only.
    if not re.fullmatch(r"[0-9a-f]{12}", index_id):
        raise ValueError(f"malformed index id {index_id!r}")
    return f"fts_{index_id}_{hashlib.sha256(tenant_id.encode()).hexdigest()[:12]}"


def _document(row: sqlite3.Row) -> Document:
    return Document(
        id=row["id"],
        tenant_id=row["tenant_id"],
        owner_id=row["owner_id"],
        title=row["title"],
        source_name=row["source_name"],
        media_type=row["media_type"],
        sha256=row["sha256"],
        char_count=row["char_count"],
        page_count=len(json.loads(row["page_starts"])) or None,
        readers=tuple(sorted(json.loads(row["readers"]))),
        warnings=tuple(json.loads(row["warnings"])),
        created_at=row["created_at"],
    )


def _chunk(row: sqlite3.Row) -> Chunk:
    return Chunk(
        id=row["id"],
        document_id=row["document_id"],
        ordinal=row["ordinal"],
        start=row["char_start"],
        end=row["char_end"],
        text=row["text"],
        heading=row["heading"],
        page=row["page"],
    )
