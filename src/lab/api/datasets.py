"""Reading and editing golden datasets. They are files in datasets/, so every change shows up in version control."""

import re
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from lab.api.deps import OperatorDep, ServicesDep
from lab.core.config import PROJECT_ROOT
from lab.core.errors import InvalidRequest, NotFound
from lab.evaluation import datasets
from lab.evaluation.datasets import Case, Dataset
from lab.evaluation.workspace import Workspace

router = APIRouter(prefix="/datasets", tags=["datasets"])

FOLDER = PROJECT_ROOT / "datasets"
CORPUS = FOLDER / "corpus"


class DatasetInfo(BaseModel):
    name: str
    version: str
    cases: int
    unreviewed: int


class ImportFile(BaseModel):
    jsonl: str


def _path(name: str) -> Path:
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,60}", name):
        raise InvalidRequest("a dataset name may contain lower-case letters, digits, - and _")
    return FOLDER / f"{name}.jsonl"


def _load(name: str) -> Dataset:
    path = _path(name)
    if not path.is_file():
        raise NotFound(f"no dataset {name!r}")
    return datasets.load(path)


@router.get("")
def list_datasets(_: OperatorDep) -> list[DatasetInfo]:
    found = []
    for path in sorted(FOLDER.glob("*.jsonl")):
        try:
            dataset = datasets.load(path)
        except InvalidRequest:
            continue  # other kinds of test data live in the same folder
        unreviewed = sum(not case.reviewed for case in dataset.cases)
        found.append(
            DatasetInfo(name=path.stem, version=dataset.version, cases=len(dataset.cases), unreviewed=unreviewed)
        )
    return found


@router.get("/{name}")
def get_dataset(name: str, _: OperatorDep) -> Dataset:
    return _load(name)


@router.get("/{name}/export", response_class=PlainTextResponse)
def export_dataset(name: str, _: OperatorDep) -> str:
    """The dataset as JSONL, one case per line."""
    return datasets.to_jsonl(_load(name).cases)


@router.put("/{name}/cases/{case_id}")
def save_case(name: str, case_id: str, case: Case, services: ServicesDep, _: OperatorDep, new: bool = False) -> Dataset:
    """Add a case or replace the one with this id. Its quotes must exist in the sample documents.

    With `new`, an id that already exists is an error, so that nobody overwrites a question by accident.
    """
    if case.id != case_id:
        raise InvalidRequest("the id in the address and the id of the case differ")
    if new and _path(name).is_file() and case_id in {each.id for each in _load(name).cases}:
        raise InvalidRequest(f"{name} already has a question named {case_id!r}")
    with Workspace(services, [CORPUS]) as workspace:
        workspace.load(services.index_of())
        datasets.locate(case, workspace.text_of)
        workspace.services.users.principal(case.user)
    path = _path(name)
    cases = list(datasets.load(path).cases) if path.is_file() else []
    position = next((n for n, each in enumerate(cases) if each.id == case_id), len(cases))
    cases[position : position + 1] = [case]
    datasets.save(Dataset.of(name, cases), path)
    return _load(name)


@router.delete("/{name}/cases/{case_id}")
def delete_case(name: str, case_id: str, _: OperatorDep) -> Dataset:
    dataset = _load(name)
    remaining = [case for case in dataset.cases if case.id != case_id]
    if len(remaining) == len(dataset.cases):
        raise NotFound(f"no case {case_id!r} in {name}")
    datasets.save(Dataset.of(name, remaining), _path(name))
    return _load(name)


@router.post("/{name}/import")
def import_cases(name: str, body: ImportFile, services: ServicesDep, _: OperatorDep) -> Dataset:
    """Add cases from JSONL. An id that already exists is an error, never a silent replacement."""
    new = datasets.parse(name, body.jsonl)
    path = _path(name)
    existing = datasets.load(path).cases if path.is_file() else ()
    merged = datasets.parse(name, datasets.to_jsonl([*existing, *new.cases]))
    with Workspace(services, [CORPUS]) as workspace:
        workspace.load(services.index_of())
        for case in new.cases:
            datasets.locate(case, workspace.text_of)
    datasets.save(merged, path)
    return _load(name)
