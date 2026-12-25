"""The vector index, stored by Chroma in a local folder.

Chroma keeps the vectors on disk and finds neighbours with an HNSW graph. Two of its properties need care here.

* The graph can lose the newest entry. When a chunk was added right after a search, the same process sometimes could
  not find it, even when asking for every entry. With the test vectors of this project that happened in 6 of 19 tries.
  Somebody would upload a document, ask about it and be told that it does not exist. So up to EXACT_LIMIT chunks this
  class compares the question with every vector itself. That finds everything, and for a few thousand vectors it is
  also faster than walking the graph. Only larger collections use the graph, and reopen it after a write.
* A process does not notice what another one writes to the same folder, such as an ingest on the command line while the
  API is running. It goes on returning old results or fails with an internal error. So SQLite counts every write,
  callers pass in the current count, and this class reopens the folder whenever that count has moved.
"""

import hashlib
import threading
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import chromadb
import numpy as np
import numpy.typing as npt
from chromadb.api import ClientAPI
from chromadb.api.models.Collection import Collection
from chromadb.config import Settings as ChromaSettings
from chromadb.errors import InternalError, NotFoundError

from lab.core.types import Principal, Vector, Vectors

EXACT_LIMIT = 20_000
"""About 60 MB of vectors with 768 dimensions, and a few milliseconds per search."""


@dataclass
class _Loaded:
    """All vectors of one collection, held in memory."""

    ids: list[str]
    vectors: Vectors
    readers: list[frozenset[str]]
    permitted: dict[tuple[str, ...], npt.NDArray[np.bool_]] = field(default_factory=dict)
    """For each set of reader labels, which of the vectors it may see."""


class VectorIndex:
    def __init__(self, folder: Path) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        self._folder = folder
        self._client: Any = None  # a chromadb.ClientAPI, whose declared type lacks close()
        self._opened_at = -1
        self._graph_is_stale = False
        self._loaded: dict[str, _Loaded] = {}
        # Reopening closes the client other threads might be using, so every operation takes this lock. Searches take
        # about a millisecond, so nobody waits long.
        self._lock = threading.RLock()

    def add(
        self,
        revision: int,
        index_id: str,
        document_id: str,
        tenant_id: str,
        readers: Sequence[str],
        chunk_ids: Sequence[str],
        vectors: Vectors,
    ) -> None:
        """Store vectors. Call inside Database.write() and advance the revision in that same transaction."""
        with self._lock:
            collection = self._open(revision).get_or_create_collection(
                _name(index_id, tenant_id), embedding_function=None, configuration={"hnsw": {"space": "cosine"}}
            )
            metadata: dict[str, Any] = {"document": document_id, "readers": list(readers)}
            for start in range(0, len(chunk_ids), 1000):
                batch = slice(start, start + 1000)
                collection.upsert(
                    ids=list(chunk_ids[batch]),
                    embeddings=vectors[batch],
                    metadatas=[metadata for _ in chunk_ids[batch]],
                )
            self._written(revision)

    def remove(self, revision: int, index_ids: Sequence[str], tenant_id: str, document_id: str) -> None:
        """Delete a document's vectors. Same calling rule as `add`."""
        with self._lock:
            for index_id in index_ids:
                collection = self._collection(revision, index_id, tenant_id)
                if collection is not None:
                    collection.delete(where={"document": document_id})
            self._written(revision)

    def search(
        self,
        revision: int,
        index_id: str,
        principal: Principal,
        query: Vector,
        limit: int,
        *,
        exact_limit: int = EXACT_LIMIT,
    ) -> list[tuple[str, float]]:
        """Return (chunk id, cosine similarity), best first, limited to what this person may read.

        The permission filter runs inside the search. Filtering afterwards would be wrong even without a leak: if the
        ten nearest chunks all belong to someone else, the caller would get nothing although good matches exist.
        """
        with self._lock:
            try:
                return self._search(revision, index_id, principal, query, limit, exact_limit)
            except InternalError:
                # Another process wrote something after the caller looked up the revision. Reopen and try once more.
                self.close()
                return self._search(revision, index_id, principal, query, limit, exact_limit)

    def size(self, revision: int, index_id: str, tenant_id: str) -> int:
        """How many vectors there are. Compare it with SQLite: a lost or outdated folder gives no error by itself."""
        with self._lock:
            self._open(revision)
            loaded = self._loaded.get(_name(index_id, tenant_id))
            if loaded:
                return len(loaded.ids)
            collection = self._collection(revision, index_id, tenant_id)
            return collection.count() if collection else 0

    def contents(self, revision: int, index_id: str, tenant_id: str) -> dict[str, tuple[str, frozenset[str]]]:
        """For each chunk id, its document and who may find it, for comparing them with SQLite."""
        with self._lock:
            collection = self._collection(revision, index_id, tenant_id)
            if collection is None:
                return {}
            stored: Any = collection.get(include=["metadatas"])
        return {
            chunk_id: (metadata["document"], frozenset(metadata["readers"]))
            for chunk_id, metadata in zip(stored["ids"], stored["metadatas"], strict=True)
        }

    def _search(
        self, revision: int, index_id: str, principal: Principal, query: Vector, limit: int, exact_limit: int
    ) -> list[tuple[str, float]]:
        name = _name(index_id, principal.tenant_id)
        client = self._open(revision)  # forgets the loaded vectors if another process has written
        if name not in self._loaded:
            try:
                # Without embedding_function=None, Chroma would download a default model the first time it is used.
                collection = client.get_collection(name, embedding_function=None)
            except NotFoundError:
                return []
            if collection.count() > exact_limit:
                if self._graph_is_stale:
                    self.close()
                    collection = self._open(revision).get_collection(name, embedding_function=None)
                return _approximate(collection, principal, query, limit)
            self._loaded[name] = _load(collection)
        return _exact(self._loaded[name], principal, query, limit)

    def _written(self, revision: int) -> None:
        self._opened_at = revision + 1
        self._graph_is_stale = True
        self._loaded.clear()

    def close(self) -> None:
        with self._lock:
            if self._client is not None:
                self._client.close()
            self._client = None
            self._opened_at = -1
            self._graph_is_stale = False
            self._loaded.clear()

    def _open(self, revision: int) -> ClientAPI:
        if self._client is None or self._opened_at != revision:
            self.close()
            settings = ChromaSettings(anonymized_telemetry=False)
            self._client = chromadb.PersistentClient(path=str(self._folder), settings=settings)
            self._opened_at = revision
        client: ClientAPI = self._client
        return client

    def _collection(self, revision: int, index_id: str, tenant_id: str) -> Collection | None:
        try:
            # embedding_function=None: without it Chroma would download a default model the first time it is used.
            return self._open(revision).get_collection(_name(index_id, tenant_id), embedding_function=None)
        except NotFoundError:
            return None


def _load(collection: Collection) -> _Loaded:
    stored: Any = collection.get(include=["embeddings", "metadatas"])
    return _Loaded(
        ids=stored["ids"],
        vectors=np.asarray(stored["embeddings"], dtype=np.float32),
        readers=[frozenset(metadata["readers"]) for metadata in stored["metadatas"]],
    )


def _exact(loaded: _Loaded, principal: Principal, query: Vector, limit: int) -> list[tuple[str, float]]:
    if not loaded.ids:
        return []
    if principal.labels not in loaded.permitted:
        labels = set(principal.labels)
        loaded.permitted[principal.labels] = np.array([not labels.isdisjoint(each) for each in loaded.readers])
    allowed = np.flatnonzero(loaded.permitted[principal.labels])
    similarities = loaded.vectors[allowed] @ query
    best = np.argsort(-similarities, kind="stable")[:limit]
    return [(loaded.ids[allowed[i]], float(similarities[i])) for i in best]


def _approximate(collection: Collection, principal: Principal, query: Vector, limit: int) -> list[tuple[str, float]]:
    permitted: Any = {"$or": [{"readers": {"$contains": label}} for label in principal.labels]}
    embeddings: Any = [query]
    found = collection.query(query_embeddings=embeddings, n_results=limit, where=permitted, include=["distances"])
    distances = found["distances"] or [[]]
    return [(id_, 1.0 - distance) for id_, distance in zip(found["ids"][0], distances[0], strict=True)]


def _name(index_id: str, tenant_id: str) -> str:
    # A collection per tenant: even a search that forgot its permission filter could not cross between companies.
    return f"idx_{index_id}_{hashlib.sha256(tenant_id.encode()).hexdigest()[:12]}"
