"""An isolated copy of the application for test runs.

It uses the same code, configuration and models, but has its own database and vector index holding only the test
documents. Otherwise whatever somebody uploaded yesterday would change today's scores.
"""

from collections.abc import Sequence
from pathlib import Path
from typing import Self

from lab import corpus
from lab.core.config import fingerprint
from lab.core.errors import InvalidRequest
from lab.retrieval.ingest import Index
from lab.services import Services


class Workspace:
    def __init__(self, services: Services, folders: Sequence[Path]) -> None:
        # Who belongs to which group is part of it. Moving somebody changes what a search finds for them.
        self.corpus_version = fingerprint([*map(corpus.version, folders), services.users.memberships()])
        self._folders = folders
        self.texts: dict[str, tuple[str, str]] = {}
        """File name to (document id, cleaned text)."""
        folder = services.settings.data_dir / "workspaces" / self.corpus_version
        self.services = Services(services.settings.model_copy(update={"data_dir": folder}), services.models)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.services.vectors.close()

    def load(self, index: Index) -> None:
        """Index the test documents. The second time this takes a fraction of a second."""
        for folder in self._folders:
            for ingested in corpus.load(self.services, folder, index):
                document, text, _ = self.services.documents.source(ingested.document.id)
                self.texts[document.source_name] = (document.id, text)

    def text_of(self, file_name: str) -> tuple[str, str]:
        """(document id, cleaned text) of a test document."""
        if file_name not in self.texts:
            raise InvalidRequest(f"the test documents do not include {file_name!r}")
        return self.texts[file_name]
