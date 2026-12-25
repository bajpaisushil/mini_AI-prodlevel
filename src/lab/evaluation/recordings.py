"""Taking finished runs to another computer, with every answer, every verdict and the tests of the judge.

The runs behind docs/experiments.md come with the project as such a file. So every number there can be checked down to
the single answer, and the web interface has something to show before anybody has waited for a measurement.
"""

import lzma
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel, ValidationError

from lab.core.errors import InvalidRequest
from lab.services import Services
from lab.storage.judgements import Judgement, JudgeReport
from lab.storage.runs import Row, Run


class Recording(BaseModel):
    run: Run
    rows: list[Row]
    judgements: list[Judgement]


class Recordings(BaseModel):
    recordings: list[Recording]
    judge_reports: list[JudgeReport]


def latest(services: Services) -> list[Run]:
    """The newest run of each kind for every pipeline, without those that cover only a selection of the cases."""
    newest: dict[tuple[str, str], Run] = {}
    for run in services.runs.recent(limit=1000):
        if run.status == "finished" and run.details.get("complete", True):
            newest.setdefault((run.kind, run.pipeline), run)
    return list(newest.values())


def save(services: Services, path: Path, runs: Sequence[Run]) -> None:
    content = Recordings(
        recordings=[
            Recording(run=run, rows=services.runs.rows(run.id), judgements=services.judgements.of_run(run.id))
            for run in runs
        ],
        judge_reports=services.judgements.reports(),
    )
    # The same passages appear in hundreds of results, so compression makes the file about sixty times smaller.
    path.write_bytes(lzma.compress(content.model_dump_json().encode()))


def read(path: Path) -> Recordings:
    try:
        return Recordings.model_validate_json(lzma.decompress(path.read_bytes()))
    except (lzma.LZMAError, ValidationError) as error:
        raise InvalidRequest(f"{path} was not written by lab eval export") from error


def load(services: Services, path: Path) -> list[Run]:
    """Add the runs in a file, except those that are here already. Returns the new ones."""
    content = read(path)
    added = []
    for recording in content.recordings:
        if services.runs.restore(recording.run, recording.rows):
            services.judgements.save(recording.judgements)
            added.append(recording.run)
    for report in content.judge_reports:
        services.judgements.restore_report(report)
    return added
