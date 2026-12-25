"""Saving verdicts, from models and from people, and the results of testing a judge."""

import json
from collections.abc import Sequence
from typing import Any, Literal

from pydantic import BaseModel

from lab.storage.db import Database, now

ReportKind = Literal["agreement", "repeatability", "position_bias"]


class Judgement(BaseModel):
    run_id: str
    case_id: str
    judge: str
    criterion: str
    value: float
    """1 for yes and 0 for no. Metrics that count claims can lie in between."""
    reason: str = ""


class JudgeReport(BaseModel):
    kind: ReportKind
    judge: str
    model: str
    created_at: str
    report: dict[str, Any]


class JudgementStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    def save(self, judgements: Sequence[Judgement]) -> None:
        """Add verdicts. A second verdict by the same judge on the same question replaces the first."""
        with self._db.write() as tx:
            tx.executemany(
                "INSERT OR REPLACE INTO judgements VALUES (?, ?, ?, ?, ?, ?, ?)",
                [(*judgement.model_dump().values(), now()) for judgement in judgements],
            )

    def of_run(self, run_id: str) -> list[Judgement]:
        with self._db.read() as db:
            rows = db.execute(
                "SELECT run_id, case_id, judge, criterion, value, reason FROM judgements WHERE run_id = ?", (run_id,)
            ).fetchall()
        return [Judgement.model_validate(dict(row)) for row in rows]

    def save_report(self, kind: ReportKind, judge: str, model: str, report: BaseModel) -> None:
        with self._db.write() as tx:
            tx.execute(
                "INSERT INTO judge_reports (kind, judge, model, created_at, report) VALUES (?, ?, ?, ?, ?)",
                (kind, judge, model, now(), report.model_dump_json()),
            )

    def restore_report(self, report: JudgeReport) -> None:
        """Add a report from another computer, unless it is here already."""
        with self._db.write() as tx:
            tx.execute(
                """INSERT INTO judge_reports (kind, judge, model, created_at, report)
                   SELECT :kind, :judge, :model, :created_at, :report WHERE NOT EXISTS (
                       SELECT 1 FROM judge_reports WHERE kind = :kind AND judge = :judge AND created_at = :created_at
                   )""",
                report.model_dump() | {"report": json.dumps(report.report)},
            )

    def reports(self, limit: int = 50) -> list[JudgeReport]:
        """Newest first."""
        with self._db.read() as db:
            rows = db.execute(
                "SELECT * FROM judge_reports ORDER BY created_at DESC, id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [JudgeReport.model_validate({**dict(row), "report": json.loads(row["report"])}) for row in rows]
