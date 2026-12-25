from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from lab import corpus
from lab.api.app import create_app
from lab.core import host
from lab.core.config import PROJECT_ROOT, Settings
from lab.core.types import Principal
from lab.services import Services
from tests.fakes import FakeChat, FakeModels


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--live", action="store_true", help="also run tests that need a real Ollama")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if not config.getoption("--live"):
        for item in items:
            if "live" in item.keywords:
                item.add_marker(pytest.mark.skip(reason="needs Ollama; enable with --live"))


@pytest.fixture
def models() -> FakeModels:
    return FakeModels()


@pytest.fixture
def chat(models: FakeModels) -> FakeChat:
    return models.the_chat


@pytest.fixture
def services(tmp_path: Path, models: FakeModels, monkeypatch: pytest.MonkeyPatch) -> Iterator[Services]:
    """The whole application on an empty data folder, with fake models, on a computer with 16 GB."""
    monkeypatch.setattr(host, "memory_gb", lambda: 16.0)
    settings = Settings(_env_file=None, data_dir=tmp_path / "data", log_level="WARNING", default_pipeline="baseline")
    built = Services(settings, models)
    yield built
    built.vectors.close()


@pytest.fixture
def company(services: Services) -> Services:
    """The application with the sample documents loaded."""
    list(corpus.load(services, PROJECT_ROOT / "datasets" / "corpus", services.pipeline().index))
    return services


@pytest.fixture
def client(services: Services) -> Iterator[TestClient]:
    with TestClient(create_app(services), base_url="http://localhost") as test_client:
        yield test_client


@pytest.fixture
def alice(services: Services) -> Principal:
    return services.users.principal("alice")


@pytest.fixture
def bruno(services: Services) -> Principal:
    return services.users.principal("bruno")


@pytest.fixture
def mallory(services: Services) -> Principal:
    return services.users.principal("mallory")
