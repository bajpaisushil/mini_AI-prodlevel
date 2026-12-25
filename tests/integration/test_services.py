"""What the application chooses by itself."""

from pathlib import Path

import pytest

from lab.core import host
from lab.core.config import PROJECT_ROOT, Settings
from lab.evaluation import datasets, quality, runner
from lab.services import Services
from tests.fakes import FakeModels


@pytest.mark.parametrize(("memory_gb", "expected"), [(64, "everyday"), (15.6, "everyday"), (8, "light")])
def test_the_default_pipeline_fits_the_memory(tmp_path: Path, monkeypatch, memory_gb: float, expected: str):
    monkeypatch.setattr(host, "memory_gb", lambda: memory_gb)
    services = Services(Settings(_env_file=None, data_dir=tmp_path), FakeModels())
    assert services.default_pipeline().name == expected
    assert services.pipeline().config.name == expected


def test_a_chosen_default_is_respected(services: Services):
    assert services.default_pipeline().name == "baseline"


def test_the_exact_cache_is_off_while_testing(services: Services):
    """It cannot change an answer, so the everyday pipeline and the guarded one are the same thing to a test."""
    golden = datasets.load(PROJECT_ROOT / "datasets" / "golden.jsonl")
    first_two = golden.model_copy(update={"cases": golden.cases[:2]})
    suite = quality.suite(first_two, PROJECT_ROOT / "datasets" / "corpus")
    everyday, guarded = (runner.run(services, suite, name) for name in ("everyday", "guarded"))
    assert everyday.config_id == guarded.config_id
    assert services.pipeline("everyday").config_id != services.pipeline("guarded").config_id
