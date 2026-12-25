"""Finding the chunks that answer a question."""

import time

from lab.core.config import RetrievalConfig
from lab.core.errors import IndexNotReady
from lab.core.types import Hit, Principal
from lab.observability.trace import Trace
from lab.providers.base import Reranker
from lab.retrieval.fusion import reciprocal_rank_fusion
from lab.retrieval.ingest import Index
from lab.storage.documents import DocumentStore
from lab.storage.vectors import VectorIndex


class Retriever:
    def __init__(self, documents: DocumentStore, vectors: VectorIndex) -> None:
        self._documents = documents
        self._vectors = vectors

    def retrieve(
        self,
        question: str,
        principal: Principal,
        index: Index,
        config: RetrievalConfig,
        reranker: Reranker | None,
        trace: Trace,
    ) -> list[Hit]:
        with trace.span("retrieve", mode=config.mode, index_id=index.id) as span:
            missing = self._documents.unindexed(index.id, principal)
            if missing:
                # Searching anyway would return plausible results from part of the documents, with no sign of a gap.
                raise IndexNotReady(
                    f"{len(missing)} of your documents are not in this pipeline's index yet; "
                    "run: lab index --pipeline <name>",
                    index_id=index.id,
                )

            dense: list[tuple[str, float]] = []
            lexical: list[tuple[str, float]] = []
            if config.mode in ("dense", "hybrid"):
                with trace.span("embed_question", model=index.embedder.name):
                    vector = index.embedder.embed_query(question)
                with trace.span("search_dense") as step:
                    self._check_vectors(index, principal.tenant_id)
                    revision = self._documents.revision()
                    dense = self._vectors.search(revision, index.id, principal, vector, config.candidates)
                    step.set(found=len(dense))
            if config.mode in ("lexical", "hybrid"):
                with trace.span("search_lexical") as step:
                    lexical = self._documents.search_text(principal, index.id, question, config.candidates)
                    step.set(found=len(lexical))

            rankings = [[chunk_id for chunk_id, _ in found] for found in (dense, lexical) if found]
            fused = reciprocal_rank_fusion(rankings, config.rrf_k)

            # The vector index is a copy that may be slightly out of date. This lookup in SQLite decides what exists
            # and what this person may read.
            permitted = self._documents.readable_chunks(principal, index.id, [chunk_id for chunk_id, _ in fused])
            dense_at = {chunk_id: (rank, score) for rank, (chunk_id, score) in enumerate(dense, start=1)}
            lexical_at = {chunk_id: (rank, score) for rank, (chunk_id, score) in enumerate(lexical, start=1)}
            hits = [
                Hit(
                    chunk=permitted[chunk_id][0],
                    document_title=permitted[chunk_id][1],
                    owner_id=permitted[chunk_id][2],
                    dense_rank=dense_at.get(chunk_id, (None, None))[0],
                    dense_score=dense_at.get(chunk_id, (None, None))[1],
                    lexical_rank=lexical_at.get(chunk_id, (None, None))[0],
                    lexical_score=lexical_at.get(chunk_id, (None, None))[1],
                    fused_score=score,
                )
                for chunk_id, score in fused
                if chunk_id in permitted
            ]
            span.set(candidates=len(hits), dropped_by_permission_check=len(fused) - len(hits))

            if reranker and hits:
                with trace.span("rerank", model=reranker.name, passages=len(hits)):
                    scores = reranker.score(question, [hit.chunk.search_text for hit in hits])
                    scored = [hit.model_copy(update={"rerank_score": s}) for hit, s in zip(hits, scores, strict=True)]
                    hits = sorted(scored, key=lambda hit: -(hit.rerank_score or 0.0))

            hits = hits[: config.top_k]
            # Ids and scores, not text: see lab.storage.traces.
            span.set(hits=[_summary(hit) for hit in hits])
            return hits

    def _check_vectors(self, index: Index, tenant_id: str) -> None:
        """Without this, a deleted or outdated vector folder would look like documents that contain no answer."""
        for attempt in range(2):
            expected = sum(self._documents.indexed(index.id).get(tenant_id, {}).values())
            stored = self._vectors.size(self._documents.revision(), index.id, tenant_id)
            if stored >= expected:
                return
            if attempt == 0:
                time.sleep(0.2)  # another process may be halfway through deleting a document
        raise IndexNotReady(
            f"the vector index has {stored} of {expected} passages; run: lab index --pipeline <name>",
            index_id=index.id,
        )


def _summary(hit: Hit) -> dict[str, object]:
    scores = hit.model_dump(exclude={"chunk", "document_title", "owner_id"}, exclude_none=True)
    return {"chunk_id": hit.chunk.id, "document_id": hit.chunk.document_id, **scores}
