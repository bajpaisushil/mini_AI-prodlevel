"""Getting documents into an index, and out again."""

import hashlib
import json
import logging
import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass

from lab.core.config import EmbedderSpec, IndexConfig, fingerprint
from lab.core.errors import DocumentRejected, DocumentTooLarge, InvalidRequest, NotFound
from lab.core.types import EVERYONE, Chunk, Document, Principal, Vectors
from lab.providers.base import Embedder
from lab.retrieval.chunking import TEXT_VERSION, split
from lab.retrieval.parsing import parse
from lab.storage import documents as rows
from lab.storage.db import Database, now
from lab.storage.documents import DocumentStore
from lab.storage.traces import forget_answers
from lab.storage.vectors import VectorIndex

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Index:
    """One way of cutting up and embedding documents. Different settings give a different id, so they coexist."""

    id: str
    config: IndexConfig
    embedder: Embedder

    @classmethod
    def of(cls, config: IndexConfig, embedder: Embedder, spec: EmbedderSpec, digest: str) -> "Index":
        # The digest is included because re-pulling a model tag can change its weights. Vectors from two versions of a
        # model are not comparable, yet searching across them raises no error.
        identity = {
            "config": config.model_dump(mode="json"),
            "document_prefix": spec.document_prefix,
            "embedder": digest,
            "text_version": TEXT_VERSION,
        }
        return cls(fingerprint(identity), config, embedder)


@dataclass(frozen=True)
class Ingested:
    document: Document
    chunk_count: int
    created: bool
    """False when this owner had already uploaded this exact file with the same readers."""


class Ingestor:
    def __init__(
        self,
        db: Database,
        documents: DocumentStore,
        vectors: VectorIndex,
        *,
        max_bytes: int,
        max_pages: int,
    ) -> None:
        self._db = db
        self._documents = documents
        self._vectors = vectors
        self._max_bytes = max_bytes
        self._max_pages = max_pages

    def ingest(
        self, principal: Principal, source_name: str, data: bytes, index: Index, readers: Sequence[str] = ()
    ) -> Ingested:
        """Parse, chunk, embed and store one file. By default only its owner can read it."""
        if len(data) > self._max_bytes:
            raise DocumentTooLarge(f"the file is larger than the {self._max_bytes // 2**20} MB limit")
        parsed = parse(source_name, data, max_pages=self._max_pages)
        sha256 = hashlib.sha256(data).hexdigest()
        document = Document(
            # The owner is part of the id. If it were the content alone, uploading a file would reveal whether a
            # colleague had already uploaded the same one.
            id=f"doc_{fingerprint([principal.tenant_id, principal.user_id, sha256])}",
            tenant_id=principal.tenant_id,
            owner_id=principal.user_id,
            title=parsed.title,
            source_name=source_name,
            media_type=parsed.media_type,
            sha256=sha256,
            char_count=len(parsed.text),
            page_count=len(parsed.page_starts) or None,
            readers=_validated(readers, principal),
            warnings=parsed.warnings,
            created_at=now(),
        )
        existing = self._existing(principal, document.id)
        if existing and existing.readers == document.readers:
            return Ingested(existing, self._index_existing(index, existing.id), created=False)

        # Embedding is the slow part, so it happens before the write lock is taken.
        chunks = _chunks(document, parsed.text, parsed.page_starts, index)
        vectors = index.embedder.embed_documents([chunk.search_text for chunk in chunks])

        with self._db.write() as tx:
            if tx.execute("SELECT 1 FROM documents WHERE id = ?", (document.id,)).fetchone():
                # The same file with different readers. Replace it, so that no index keeps the old permissions.
                removed_from = rows.delete_document(tx, document.id)
                self._vectors.remove(rows.current_revision(tx), removed_from, document.tenant_id, document.id)
                rows.advance_revision(tx)
            rows.insert_document(tx, document, parsed.text, parsed.page_starts)
            self._store(tx, index, document, chunks, vectors)
        logger.info(
            "document indexed",
            extra={"document_id": document.id, "index_id": index.id, "chunks": len(chunks)},
        )
        return Ingested(document, len(chunks), created=True)

    def build(self, index: Index) -> int:
        """Add every document this index does not have yet, for example after changing the chunk size, and repair it.

        Vectors differ from SQLite if somebody deleted their folder, or if a process died after writing them and before
        SQLite committed. They are then calculated again from the stored text.
        """
        missing = self._documents.unindexed(index.id)
        for document_id in missing:
            self._index_existing(index, document_id)
        wrong = self._remove_wrong_vectors(index)
        for document_id in wrong:
            self._restore_vectors(index, document_id)
        return len(missing) + len(wrong)

    def _remove_wrong_vectors(self, index: Index) -> list[str]:
        """Compare the vectors with SQLite. Returns the documents whose vectors have to be calculated again."""
        restore: list[str] = []
        with self._db.write() as tx:  # so that no other process is between writing vectors and committing just now
            for tenant_id, expected in rows.expected_vectors(tx, index.id).items():
                stored = self._vectors.contents(rows.current_revision(tx), index.id, tenant_id)
                for document_id in sorted({document for _, (document, _) in expected.items() ^ stored.items()}):
                    self._vectors.remove(rows.current_revision(tx), [index.id], tenant_id, document_id)
                    rows.advance_revision(tx)
                    if any(document == document_id for document, _ in expected.values()):
                        restore.append(document_id)
        return restore

    def _restore_vectors(self, index: Index, document_id: str) -> None:
        document, text, page_starts = self._documents.source(document_id)
        chunks = _chunks(document, text, page_starts, index)
        vectors = index.embedder.embed_documents([chunk.search_text for chunk in chunks])
        with self._db.write() as tx:
            if tx.execute("SELECT 1 FROM documents WHERE id = ?", (document_id,)).fetchone():
                self._add_vectors(tx, index, document, chunks, vectors)

    def _index_existing(self, index: Index, document_id: str) -> int:
        """Make sure a stored document is in this index, and return how many chunks it has there."""
        document, text, page_starts = self._documents.source(document_id)
        chunks = _chunks(document, text, page_starts, index)
        if not self._documents.is_indexed(index.id, document_id):
            vectors = index.embedder.embed_documents([chunk.search_text for chunk in chunks])
            with self._db.write() as tx:
                # Someone else may have finished the same work while this process was embedding.
                query = "SELECT 1 FROM index_documents WHERE index_id = ? AND document_id = ?"
                if not tx.execute(query, (index.id, document_id)).fetchone():
                    self._store(tx, index, document, chunks, vectors)
        return len(chunks)

    def delete(self, principal: Principal, document_id: str) -> None:
        document = self._documents.get(principal, document_id)
        if document.owner_id != principal.user_id:
            raise InvalidRequest("only the owner of a document can delete it")
        with self._db.write() as tx:
            index_ids = rows.delete_document(tx, document_id)
            forget_answers(tx, document_id)
            self._vectors.remove(rows.current_revision(tx), index_ids, document.tenant_id, document_id)
            rows.advance_revision(tx)
        logger.info("document deleted", extra={"document_id": document_id})

    def _store(
        self, tx: sqlite3.Connection, index: Index, document: Document, chunks: list[Chunk], vectors: Vectors
    ) -> None:
        rows.insert_chunks(tx, index.id, json.dumps(index.config.model_dump(mode="json")), document, chunks)
        # The vectors go in last, just before SQLite commits. If the process dies between the two, Chroma is left with
        # vectors that no row refers to. Searches never return those, and `build` removes them.
        self._add_vectors(tx, index, document, chunks, vectors)

    def _add_vectors(
        self, tx: sqlite3.Connection, index: Index, document: Document, chunks: list[Chunk], vectors: Vectors
    ) -> None:
        self._vectors.add(
            rows.current_revision(tx),
            index.id,
            document.id,
            document.tenant_id,
            document.readers,
            [chunk.id for chunk in chunks],
            vectors,
        )
        rows.advance_revision(tx)

    def _existing(self, principal: Principal, document_id: str) -> Document | None:
        try:
            return self._documents.get(principal, document_id)
        except NotFound:
            return None


def _chunks(document: Document, text: str, page_starts: Sequence[int], index: Index) -> list[Chunk]:
    passages = split(text, index.config.chunking, document.media_type, page_starts)
    if not passages:
        raise DocumentRejected("the file contains no text")
    return [
        Chunk(
            id=f"{document.id}.{index.id}.{ordinal}",
            document_id=document.id,
            ordinal=ordinal,
            start=passage.start,
            end=passage.end,
            text=text[passage.start : passage.end],
            heading=passage.heading,
            page=passage.page,
        )
        for ordinal, passage in enumerate(passages)
    ]


def _validated(readers: Sequence[str], principal: Principal) -> tuple[str, ...]:
    for label in readers:
        if label != EVERYONE and not re.fullmatch(r"(group|user):[A-Za-z0-9_.-]+", label):
            raise InvalidRequest(f"invalid reader {label!r}; use 'everyone', 'group:<name>' or 'user:<name>'")
    return tuple(sorted({f"user:{principal.user_id}", *readers}))
