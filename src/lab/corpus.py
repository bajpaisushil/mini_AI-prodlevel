"""A folder of documents described by a manifest, with the right owner and readers for each file."""

import hashlib
from collections.abc import Iterator
from pathlib import Path

import yaml
from pydantic import BaseModel

from lab.core.config import fingerprint
from lab.core.errors import InvalidRequest
from lab.retrieval.ingest import Index, Ingested
from lab.services import Services


class Entry(BaseModel):
    file: str
    owner: str
    readers: list[str] = []


class Manifest(BaseModel):
    documents: list[Entry]


def manifest(folder: Path) -> Manifest:
    file = folder / "manifest.yaml"
    if not file.is_file():
        raise InvalidRequest(f"there is no {file}; it names the documents and who may read them, see datasets/corpus")
    return Manifest.model_validate(yaml.safe_load(file.read_text("utf-8")))


def version(folder: Path) -> str:
    """Changes whenever a file, its owner or its readers change."""
    entries = manifest(folder).documents
    digests = [hashlib.sha256((folder / entry.file).read_bytes()).hexdigest() for entry in entries]
    return fingerprint([[entry.model_dump(), digest] for entry, digest in zip(entries, digests, strict=True)])


def load(services: Services, folder: Path, index: Index) -> Iterator[Ingested]:
    """Index every file. Files that are already in this index are skipped quickly."""
    for entry in manifest(folder).documents:
        owner = services.users.principal(entry.owner)
        yield services.ingestor.ingest(owner, entry.file, (folder / entry.file).read_bytes(), index, entry.readers)
