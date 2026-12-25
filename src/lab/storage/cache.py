"""Reusing answers instead of generating them again.

The usual difficulty with a cache is noticing that an entry is out of date. Here the key is a hash of the complete
prompt, including every retrieved passage. When a document changes, or somebody loses access to it, the prompt is a
different one and the old entry is simply never found again. The price is that retrieval still runs for every question,
which takes well under a tenth of a second where generating takes several.
"""

from datetime import UTC, datetime, timedelta

import numpy as np

from lab.core.types import Vector
from lab.storage.db import Database, now

MAX_ENTRIES = 2000


class AnswerCache:
    def __init__(self, db: Database) -> None:
        self._db = db

    def exact(self, key: str, max_age_hours: float) -> str | None:
        with self._db.read() as db:
            row = db.execute(
                "SELECT text FROM cached_answers WHERE key = ? AND created_at > ?", (key, _cutoff(max_age_hours))
            ).fetchone()
        return row["text"] if row else None

    def similar(
        self, scope: str, vector: Vector, min_similarity: float, max_age_hours: float
    ) -> tuple[str, float] | None:
        """The answer to the most similar question in this scope, if it is similar enough."""
        with self._db.read() as db:
            rows = db.execute(
                "SELECT text, vector FROM cached_answers WHERE scope = ? AND created_at > ? AND vector IS NOT NULL",
                (scope, _cutoff(max_age_hours)),
            ).fetchall()
        if not rows:
            return None
        similarities = np.stack([np.frombuffer(row["vector"], dtype=np.float32) for row in rows]) @ vector
        best = int(np.argmax(similarities))
        similarity = float(similarities[best])
        return (rows[best]["text"], similarity) if similarity >= min_similarity else None

    def put(self, key: str, scope: str, vector: Vector | None, text: str) -> None:
        blob = vector.astype(np.float32).tobytes() if vector is not None else None
        with self._db.write() as tx:
            tx.execute("INSERT OR REPLACE INTO cached_answers VALUES (?, ?, ?, ?, ?)", (key, scope, blob, text, now()))
            tx.execute(
                """DELETE FROM cached_answers WHERE key IN (
                       SELECT key FROM cached_answers ORDER BY created_at DESC LIMIT -1 OFFSET ?)""",
                (MAX_ENTRIES,),
            )


def _cutoff(max_age_hours: float) -> str:
    return (datetime.now(UTC) - timedelta(hours=max_age_hours)).isoformat(timespec="milliseconds")
