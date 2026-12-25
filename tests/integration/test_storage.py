"""SQLite, full-text search and Chroma working together on a real folder."""

import math
import multiprocessing
import sqlite3
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import chromadb
import numpy as np
import pytest
from chromadb.config import Settings as ChromaSettings
from chromadb.errors import InternalError

from lab.core.config import ChunkingConfig, IndexConfig
from lab.core.errors import IndexNotReady
from lab.core.types import EVERYONE, Principal
from lab.retrieval.ingest import Index
from lab.services import Services
from lab.storage.vectors import VectorIndex, _name
from tests.fakes import FakeEmbedder

INDEX = "0123456789ab"
ANA = Principal(user_id="ana", tenant_id="t1", groups=frozenset({"hr"}))


def upload(services: Services, user: Principal, text: str, readers=(EVERYONE,), name="a.txt", index=None):
    index = index or services.pipeline().index
    return services.ingestor.ingest(user, name, text.encode(), index, readers).document


# Keyword search


def test_bm25_scores_match_the_formula(services, alice):
    """FTS5 computes BM25 itself. Recomputing it by hand shows what those numbers mean, and that we read them right."""
    texts = ["red fox", "red red dog jumps", "blue whale swims far away", "green bird"]
    for i, text in enumerate(texts):
        upload(services, alice, text, name=f"{i}.txt")
    index_id = services.pipeline().index.id
    found = services.documents.search_text(alice, index_id, "red dog", 10)

    k1, b = 1.2, 0.75  # fixed inside FTS5
    documents = [text.split() for text in texts]
    average_length = sum(map(len, documents)) / len(documents)

    def score(document: list[str], query: list[str]) -> float:
        total = 0.0
        for word in query:
            containing = sum(word in other for other in documents)
            rarity = math.log((len(documents) - containing + 0.5) / (containing + 0.5))
            frequency = document.count(word)
            length_penalty = k1 * (1 - b + b * len(document) / average_length)
            total += max(rarity, 1e-6) * frequency * (k1 + 1) / (frequency + length_penalty)
        return total

    expected = sorted((score(document, ["red", "dog"]) for document in documents), reverse=True)[:2]
    assert [value for _, value in found] == pytest.approx(expected, rel=1e-6)


def test_a_second_index_does_not_change_the_scores_of_the_first(services, alice):
    """In a shared full-text table, building experiment B would alter the results of experiment A."""
    for i in range(4):
        upload(
            services,
            alice,
            f"Topic {i}. " + "Filler sentence here. " * 40 + "The rare word is quokka.",
            name=f"{i}.txt",
        )
    first = services.pipeline().index
    before = services.documents.search_text(alice, first.id, "quokka filler", 10)
    small = IndexConfig(
        embedding_model=first.config.embedding_model, chunking=ChunkingConfig(max_chars=200, overlap_chars=0)
    )
    assert services.ingestor.build(services.index(small)) == 4
    assert services.documents.search_text(alice, first.id, "quokka filler", 10) == before


# Permissions


def test_search_respects_tenant_and_readers_in_both_indexes(services, alice, bruno, mallory):
    secret = "The quarterly bonus pool is ninety thousand."
    upload(services, bruno, secret, readers=("group:people-team",))
    index = services.pipeline().index
    query = FakeEmbedder().embed_query(secret)
    revision = services.documents.revision()

    def visible(user):
        dense = services.vectors.search(revision, index.id, user, query, 5)
        lexical = services.documents.search_text(user, index.id, secret, 5)
        return len(dense), len(lexical), len(services.documents.readable(user))

    assert visible(bruno) == (1, 1, 1)
    assert visible(alice) == (0, 0, 0)
    assert visible(mallory) == (0, 0, 0)


def test_a_group_name_means_nothing_in_another_tenant(services, alice, mallory):
    """Alice and Mallory are both in a group called "engineering", at different companies."""
    upload(services, alice, "Internal design notes", readers=("group:engineering",))
    assert services.documents.readable(mallory) == []
    assert services.documents.search_text(mallory, services.pipeline().index.id, "design notes", 5) == []


def test_changed_readers_apply_to_every_index(services, alice, bruno):
    first = services.pipeline().index
    small = services.index(
        IndexConfig(
            embedding_model=first.config.embedding_model,
            chunking=ChunkingConfig(max_chars=200, overlap_chars=0),
        )
    )
    document = upload(services, alice, "Shared plan", readers=(EVERYONE,))
    services.ingestor.build(small)
    assert services.documents.readable(bruno) == [document]

    upload(services, alice, "Shared plan", readers=())
    query = FakeEmbedder().embed_query("Shared plan")
    for index in (first, small):
        assert services.vectors.search(services.documents.revision(), index.id, bruno, query, 5) == []
        assert services.documents.search_text(bruno, index.id, "plan", 5) == []


# The vector index


def random_vectors(count: int, seed: int = 0) -> np.ndarray:
    raw = np.random.default_rng(seed).normal(size=(count, 32)).astype(np.float32)
    return raw / np.linalg.norm(raw, axis=1, keepdims=True)


def test_approximate_search_agrees_with_exact_search_under_a_narrow_filter(tmp_path):
    """Graph indexes can miss results when a filter excludes most of the graph, so test exactly that case."""
    vectors, index = random_vectors(1500), VectorIndex(tmp_path)
    for number in range(30):  # 30 documents, of which Ana may read three
        readers = ["group:hr"] if number % 10 == 0 else ["user:someone-else"]
        rows = slice(number * 50, number * 50 + 50)
        ids = [f"d{number}.{i}" for i in range(50)]
        index.add(number, INDEX, f"d{number}", "t1", readers, ids, vectors[rows])
    for query in random_vectors(20, seed=1):
        approximate = index.search(30, INDEX, ANA, query, 10, exact_limit=0)
        exact = index.search(30, INDEX, ANA, query, 10)
        assert [id_ for id_, _ in approximate] == [id_ for id_, _ in exact]
        assert [score for _, score in approximate] == pytest.approx([score for _, score in exact], abs=1e-5)
    index.close()


@pytest.mark.parametrize("exact_limit", [20_000, 0])
def test_a_new_chunk_is_found_immediately(tmp_path, exact_limit):
    """Chroma's graph alone sometimes loses a chunk that was added right after a search."""
    texts = [f"{word} {number}" for word in ("leave", "travel", "sensor", "refund") for number in range(15)]
    vectors, index = FakeEmbedder().embed_documents(texts), VectorIndex(tmp_path)
    everything = [f"c{number}" for number in range(len(texts))]
    index.add(0, INDEX, "d", "t1", [EVERYONE], everything[:40], vectors[:40])
    for revision, new in enumerate(range(40, 60), start=1):
        index.search(revision, INDEX, ANA, vectors[0], 5, exact_limit=exact_limit)
        index.add(revision, INDEX, f"d{new}", "t1", [EVERYONE], [everything[new]], vectors[new : new + 1])
        found = [id_ for id_, _ in index.search(revision + 1, INDEX, ANA, vectors[new], 100, exact_limit=exact_limit)]
        assert everything[new] in found
    index.close()


_open: dict[str, Any] = {}  # what the second process keeps open between calls


def _raw_search(folder: Path, query: np.ndarray, filtered: bool) -> list[str] | str:
    """Search with Chroma alone, the way a second process would without our wrapper."""
    client = _open.setdefault(
        "client", chromadb.PersistentClient(str(folder), ChromaSettings(anonymized_telemetry=False))
    )
    collection = client.get_collection(_name(INDEX, "t1"), embedding_function=None)
    try:
        return collection.query(
            [query], n_results=5, where={"readers": {"$contains": EVERYONE}} if filtered else None, include=[]
        )["ids"][0]
    except InternalError:
        return "internal error"


def _search(folder: Path, revision: int, query: np.ndarray) -> list[str]:
    index = _open.setdefault("index", VectorIndex(folder))
    return [id_ for id_, _ in index.search(revision, INDEX, ANA, query, 5)]


@pytest.fixture
def shared_index(tmp_path):
    """An index holding 50 old vectors, a way to add 50 new ones, and a second process."""
    vectors, writer = random_vectors(100), VectorIndex(tmp_path)
    writer.add(0, INDEX, "d0", "t1", [EVERYONE], [f"old{i}" for i in range(50)], vectors[:50])
    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as other:

        def elsewhere(function, *args):
            return other.submit(function, tmp_path, *args).result(timeout=60)

        def add_new() -> None:
            writer.add(1, INDEX, "d1", "t1", [EVERYONE], [f"new{i}" for i in range(50, 100)], vectors[50:])

        yield vectors, writer, add_new, elsewhere
    writer.close()


def test_chroma_alone_misleads_a_second_process(shared_index):
    """The reason VectorIndex takes a revision. If this fails after an upgrade, that workaround may be obsolete."""
    vectors, writer, add_new, elsewhere = shared_index
    assert elsewhere(_raw_search, vectors[0], False)[0] == "old0"
    add_new()
    writer.remove(2, [INDEX], "t1", "d0")
    assert elsewhere(_raw_search, vectors[0], False)[0] == "old0", "a deleted entry is still returned"
    assert "new75" not in elsewhere(_raw_search, vectors[75], False), "a new entry is missing"
    assert elsewhere(_raw_search, vectors[75], True) == "internal error"


def test_our_index_is_up_to_date_in_a_second_process(shared_index):
    vectors, writer, add_new, elsewhere = shared_index
    assert elsewhere(_search, 1, vectors[0])[0] == "old0"
    add_new()
    assert elsewhere(_search, 2, vectors[75])[0] == "new75"
    writer.remove(2, [INDEX], "t1", "d0")
    # The caller looked up revision 2 just before the deletion. That must not make its search fail.
    assert elsewhere(_search, 2, vectors[75])[0] == "new75"
    assert all(id_.startswith("new") for id_ in elsewhere(_search, 3, vectors[0]))


# Consistency


def test_a_failed_upload_leaves_nothing_behind(services, alice, monkeypatch):
    def fail(*args):
        raise RuntimeError("disk full")

    monkeypatch.setattr(services.vectors, "add", fail)
    with pytest.raises(RuntimeError):
        upload(services, alice, "text")
    assert services.documents.readable(alice) == []
    with services.db.read() as db:
        assert db.execute("SELECT count(*) FROM chunks").fetchone()[0] == 0


def test_an_interrupted_upload_is_repaired(services, alice, bruno, monkeypatch):
    """The process dies after Chroma has written and before SQLite commits, so the two disagree from then on."""
    index = services.pipeline().index
    question = FakeEmbedder().embed_query("The office opens at eight.")

    def visible_to_alice() -> int:
        return len(services.vectors.search(services.documents.revision(), index.id, alice, question, 5))

    def add_and_die(*args):
        VectorIndex.add(services.vectors, *args)
        raise KeyboardInterrupt

    document = upload(services, bruno, "The office opens at eight.")
    assert visible_to_alice() == 1
    with monkeypatch.context() as patched:
        patched.setattr(services.vectors, "add", add_and_die)
        with pytest.raises(KeyboardInterrupt):
            upload(services, bruno, "The office opens at eight.", readers=("group:people-team",))
        with pytest.raises(KeyboardInterrupt):
            upload(services, bruno, "A new document.")
    services.vectors.close()
    assert services.documents.readable(alice) == [document], "nothing of this was committed"
    assert visible_to_alice() == 1 and services.documents.is_indexed(index.id, document.id)

    assert services.ingestor.build(index) == 1
    stored = services.vectors.contents(services.documents.revision(), index.id, alice.tenant_id)
    assert list(stored.values()) == [(document.id, frozenset(document.readers))]
    assert visible_to_alice() == 1 and services.ingestor.build(index) == 0


def test_an_index_belongs_to_exact_model_weights(services, models):
    before = services.pipeline().index.id
    models.digests["embeddinggemma-2:270m-q8_0-text"] = "weights after another pull"
    assert services.pipeline().index.id != before


def test_deleting_a_document_the_wrong_way_fails(services, alice):
    """Raw SQL would leave orphaned search entries behind, so the schema refuses it."""
    document = upload(services, alice, "text")
    with pytest.raises(sqlite3.IntegrityError), services.db.write() as tx:
        tx.execute("DELETE FROM documents WHERE id = ?", (document.id,))


def test_index_ids_are_checked_before_becoming_table_names(services, alice):
    index = Index("x; DROP TABLE documents", IndexConfig(embedding_model="e"), FakeEmbedder())
    with pytest.raises(ValueError, match="malformed"):
        services.ingestor.ingest(alice, "a.txt", b"text", index)


def test_similar_questions_in_the_cache(services):
    def direction(degrees):
        return np.array([np.cos(np.radians(degrees)), np.sin(np.radians(degrees))], dtype=np.float32)

    services.cache.put("a", "scope", direction(0), "first")
    services.cache.put("b", "scope", direction(40), "second")
    services.cache.put("c", "scope", None, "no vector")
    text, similarity = services.cache.similar("scope", direction(30), 0.95, 24)
    assert text == "second" and similarity == pytest.approx(np.cos(np.radians(10)))
    assert services.cache.similar("scope", direction(90), 0.95, 24) is None
    assert services.cache.similar("another scope", direction(0), 0.95, 24) is None
    assert services.cache.similar("scope", direction(40), 0.95, max_age_hours=0) is None
    assert (services.cache.exact("a", 24), services.cache.exact("a", 0), services.cache.exact("z", 24)) == (
        "first",
        None,
        None,
    )


def test_a_lost_vector_folder_is_noticed_and_repaired(services, alice):
    """The documents are still in SQLite, so an empty search result would wrongly say that they contain no answer."""
    upload(services, alice, "The office cat is called Biscuit.")
    pipeline = services.pipeline()
    assert pipeline.retrieve(alice, "office cat")

    services.vectors.close()
    for file in sorted((services.settings.data_dir / "vectors").rglob("*"), reverse=True):
        file.rmdir() if file.is_dir() else file.unlink()

    with pytest.raises(IndexNotReady, match="0 of 1 passages"):
        pipeline.retrieve(alice, "office cat")
    assert services.ingestor.build(pipeline.index) == 1
    assert "Biscuit" in pipeline.retrieve(alice, "office cat")[0].chunk.text
    assert services.ingestor.build(pipeline.index) == 0
