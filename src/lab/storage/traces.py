"""Saving and reading traces.

A trace records which chunks were used, by id and score, but not their text. Copies of document text in a trace table
would outlive the document and sidestep its permissions. The question and the answer are stored, but card numbers, keys,
addresses and similar data are removed first, whether or not guardrails are on.
"""

import json
import sqlite3
from typing import Any, Literal

from pydantic import BaseModel

from lab.core.errors import NotFound
from lab.core.redaction import redact
from lab.core.text import without_broken_characters
from lab.core.types import Principal
from lab.observability.trace import Status, Trace
from lab.storage.db import Database

Outcome = Literal["answered", "refused", "blocked"]


class SpanRecord(BaseModel):
    name: str
    parent: int | None
    start_ms: float
    duration_ms: float
    status: str
    error: str | None
    attributes: dict[str, Any]


class TraceSummary(BaseModel):
    id: str
    created_at: str
    user_id: str
    pipeline: str
    config_id: str
    index_id: str
    question: str
    answer: str | None
    status: str
    outcome: str | None
    error_code: str | None
    error_message: str | None
    duration_ms: float


class TraceRecord(TraceSummary):
    spans: list[SpanRecord]


def forget_answers(tx: sqlite3.Connection, document_id: str) -> None:
    """Blank the answers that were written with a document that is being deleted. They may quote it."""
    tx.execute(
        """UPDATE traces SET answer = '[removed, because a document it used was deleted]'
           WHERE answer IS NOT NULL AND id IN (
               SELECT s.trace_id FROM spans s, json_each(s.attributes, '$.hits') AS hit
               WHERE s.name = 'retrieve' AND json_extract(hit.value, '$.document_id') = ?)""",
        (document_id,),
    )


class TraceStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    def save(
        self,
        trace: Trace,
        principal: Principal,
        *,
        pipeline: str,
        config_id: str,
        index_id: str,
        question: str,
        answer: str | None,
        status: Status,
        outcome: Outcome | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> None:
        # Before the transaction, because nobody else can write while it is open.
        question = redact(without_broken_characters(question))[0]
        answer = redact(answer)[0] if answer else answer
        with self._db.write() as tx:
            tx.execute(
                """INSERT INTO traces (id, created_at, tenant_id, user_id, pipeline, config_id, index_id, question,
                                       answer, status, outcome, error_code, error_message, duration_ms)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    trace.id,
                    trace.created_at,
                    principal.tenant_id,
                    principal.user_id,
                    pipeline,
                    config_id,
                    index_id,
                    question,
                    answer,
                    status,
                    outcome,
                    error_code,
                    error_message,
                    trace.elapsed_ms,
                ),
            )
            tx.executemany(
                "INSERT INTO spans VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        trace.id,
                        seq,
                        span.parent,
                        span.name,
                        span.start_ms,
                        span.duration_ms,
                        span.status,
                        span.error,
                        json.dumps(span.attributes, ensure_ascii=False),
                    )
                    for seq, span in enumerate(trace.spans)
                ],
            )

    def recent(self, principal: Principal, limit: int = 50) -> list[TraceSummary]:
        """This person's own traces, newest first."""
        with self._db.read() as db:
            rows = db.execute(
                "SELECT * FROM traces WHERE tenant_id = ? AND user_id = ? ORDER BY created_at DESC, id LIMIT ?",
                (principal.tenant_id, principal.user_id, limit),
            ).fetchall()
        return [TraceSummary.model_validate(dict(row)) for row in rows]

    def get(self, principal: Principal, trace_id: str) -> TraceRecord:
        with self._db.read() as db:
            row = db.execute(
                "SELECT * FROM traces WHERE id = ? AND tenant_id = ? AND user_id = ?",
                (trace_id, principal.tenant_id, principal.user_id),
            ).fetchone()
            if row is None:
                raise NotFound("no such trace")
            spans = db.execute("SELECT * FROM spans WHERE trace_id = ? ORDER BY seq", (trace_id,)).fetchall()
        return TraceRecord.model_validate({**dict(row), "spans": [_span(span) for span in spans]})

    def spans_since(self, tenant_id: str, since: str) -> list[dict[str, Any]]:
        """The steps of all requests in one company that say something about models, guardrails and the cache."""
        with self._db.read() as db:
            rows = db.execute(
                """SELECT s.trace_id, s.name, s.status, s.attributes FROM spans s JOIN traces t ON t.id = s.trace_id
                   WHERE t.tenant_id = ? AND t.created_at >= ?
                     AND s.name IN ('generate', 'look_in_cache', 'check_question', 'check_sources', 'check_answer')""",
                (tenant_id, since),
            ).fetchall()
        return [dict(row) for row in rows]

    def requests_since(self, tenant_id: str, since: str) -> list[dict[str, Any]]:
        """Times and outcomes only. Totals for a whole company must not reveal who asked what."""
        with self._db.read() as db:
            rows = db.execute(
                """SELECT id, created_at, pipeline, status, outcome, error_code, duration_ms FROM traces
                   WHERE tenant_id = ? AND created_at >= ? ORDER BY created_at""",
                (tenant_id, since),
            ).fetchall()
        return [dict(row) for row in rows]


def _span(row: sqlite3.Row) -> dict[str, object]:
    return {**dict(row), "attributes": json.loads(row["attributes"])}
