"""Saving and reading test runs of every kind: quality, retrieval, security and benchmarks."""

import json
import sqlite3
from collections.abc import Sequence
from typing import Any, Literal

from pydantic import BaseModel

from lab.core.errors import NotFound
from lab.storage.db import Database, now

Kind = Literal["quality", "retrieval", "security", "benchmark"]

_SELECT = "SELECT r.*, (SELECT count(*) FROM results WHERE run_id = r.id) AS completed FROM runs r"


class Run(BaseModel):
    id: str
    kind: Kind
    status: Literal["running", "finished", "failed"] = "running"
    pipeline: str
    config_id: str
    dataset: str
    dataset_version: str
    corpus_version: str
    total: int
    completed: int = 0
    created_at: str
    finished_at: str | None = None
    details: dict[str, Any] = {}
    summary: dict[str, Any] | None = None
    error: str | None = None
    imported: bool = False
    """Measured on another computer and loaded from a file."""


class Row(BaseModel):
    """One result as it is stored. `result` looks different for every kind of run."""

    case_id: str
    user_id: str
    question: str
    result: dict[str, Any]


class RunStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    def start(self, run: Run) -> None:
        columns = run.model_dump(exclude={"completed", "summary"}) | {"details": json.dumps(run.details)}
        names = ", ".join(columns)
        with self._db.write() as tx:
            tx.execute(
                f"INSERT INTO runs ({names}) VALUES ({', '.join(f':{name}' for name in columns)})",  # noqa: S608
                columns,
            )

    def add(self, run_id: str, seq: int, case_id: str, user_id: str, question: str, result: BaseModel) -> None:
        with self._db.write() as tx:
            tx.execute(
                "INSERT INTO results VALUES (?, ?, ?, ?, ?, ?)",
                (run_id, seq, case_id, user_id, question, result.model_dump_json()),
            )

    def finish(self, run_id: str, summary: BaseModel) -> None:
        with self._db.write() as tx:
            tx.execute(
                "UPDATE runs SET status = 'finished', finished_at = ?, summary = ? WHERE id = ?",
                (now(), summary.model_dump_json(), run_id),
            )

    def fail(self, run_id: str, error: str) -> None:
        with self._db.write() as tx:
            tx.execute(
                "UPDATE runs SET status = 'failed', finished_at = ?, error = ? WHERE id = ?", (now(), error, run_id)
            )

    def restore(self, run: Run, rows: Sequence[Row]) -> bool:
        """Add a finished run from another computer. False if it is here already."""
        columns = run.model_dump(exclude={"completed"}) | {
            "details": json.dumps(run.details),
            "summary": json.dumps(run.summary),
            "imported": True,
        }
        names = ", ".join(columns)
        with self._db.write() as tx:
            added = tx.execute(
                f"INSERT OR IGNORE INTO runs ({names}) VALUES ({', '.join(f':{name}' for name in columns)})",  # noqa: S608
                columns,
            ).rowcount
            if added:
                tx.executemany(
                    "INSERT INTO results VALUES (?, ?, ?, ?, ?, ?)",
                    [
                        (run.id, seq, row.case_id, row.user_id, row.question, json.dumps(row.result))
                        for seq, row in enumerate(rows)
                    ],
                )
        return bool(added)

    def recent(self, kind: Kind | None = None, limit: int = 50) -> list[Run]:
        """Newest first."""
        with self._db.read() as db:
            rows = db.execute(
                f"{_SELECT} WHERE :kind IS NULL OR r.kind = :kind ORDER BY r.created_at DESC, r.id LIMIT :limit",
                {"kind": kind, "limit": limit},
            ).fetchall()
        return [_run(row) for row in rows]

    def get(self, run_id: str) -> Run:
        with self._db.read() as db:
            row = db.execute(f"{_SELECT} WHERE r.id = ?", (run_id,)).fetchone()
        if row is None:
            raise NotFound(f"no run {run_id!r}")
        return _run(row)

    def find(self, reference: str, kind: Kind | None = None) -> Run:
        """A run by its id, or the latest finished run of the pipeline with that name."""
        with self._db.read() as db:
            row = db.execute(
                f"""{_SELECT} WHERE r.id = :name OR (
                        r.pipeline = :name AND r.status = 'finished' AND (:kind IS NULL OR r.kind = :kind)
                    ) ORDER BY r.created_at DESC LIMIT 1""",
                {"name": reference, "kind": kind},
            ).fetchone()
        if row is None:
            finished = f"finished {kind} run" if kind else "finished run"
            raise NotFound(f"no run with the id {reference!r}, and no {finished} of a pipeline with that name")
        return _run(row)

    def same_configuration(self, run: Run, kind: Kind) -> Run | None:
        """The latest finished run of another kind that used exactly the same configuration."""
        with self._db.read() as db:
            row = db.execute(
                f"""{_SELECT} WHERE r.config_id = ? AND r.kind = ? AND r.status = 'finished'
                    ORDER BY r.created_at DESC LIMIT 1""",
                (run.config_id, kind),
            ).fetchone()
        return _run(row) if row else None

    def results(self, run_id: str) -> list[dict[str, Any]]:
        with self._db.read() as db:
            rows = db.execute("SELECT result FROM results WHERE run_id = ? ORDER BY seq", (run_id,)).fetchall()
        return [json.loads(row["result"]) for row in rows]

    def rows(self, run_id: str) -> list[Row]:
        with self._db.read() as db:
            rows = db.execute(
                "SELECT case_id, user_id, question, result FROM results WHERE run_id = ? ORDER BY seq", (run_id,)
            ).fetchall()
        return [Row.model_validate({**dict(row), "result": json.loads(row["result"])}) for row in rows]

    def earlier_answer(
        self, config_id: str, code_version: str, corpus_version: str, user_id: str, question: str
    ) -> dict[str, Any] | None:
        """The answer that the same configuration and program gave to the same person about the same documents, if any.

        Not if another model stood in for the intended one, which says nothing about the configuration. And not if it
        comes from another computer, because then the times would be wrong.
        """
        with self._db.read() as db:
            row = db.execute(
                """SELECT json_extract(s.result, '$.answer') AS answer FROM results s JOIN runs r ON r.id = s.run_id
                   WHERE s.question = ? AND s.user_id = ? AND r.config_id = ? AND r.corpus_version = ?
                     AND json_extract(r.details, '$.ingredients.code') = ? AND NOT r.imported
                     AND answer IS NOT NULL AND json_extract(s.result, '$.answer.route.fallback_from') IS NULL
                   ORDER BY r.created_at DESC LIMIT 1""",
                (question, user_id, config_id, corpus_version, code_version),
            ).fetchone()
        return json.loads(row["answer"]) if row else None


def _run(row: sqlite3.Row) -> Run:
    summary = json.loads(row["summary"]) if row["summary"] else None
    return Run.model_validate({**dict(row), "details": json.loads(row["details"]), "summary": summary})
