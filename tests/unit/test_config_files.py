"""The files that come with the project are read when they are first used. Without these tests a mistake would only show
up then."""

import pytest

from lab.core.config import PROJECT_ROOT, ConfigFiles
from lab.evaluation import recordings
from lab.evaluation.compare import Snapshot
from lab.evaluation.judge import JudgeConfig
from lab.guardrails.policy import GuardrailPolicy
from lab.routing.policy import RoutingPolicy

FILES = ConfigFiles(PROJECT_ROOT / "config")
PIPELINES = sorted(path.stem for path in (PROJECT_ROOT / "config" / "pipelines").glob("*.yaml"))


@pytest.mark.parametrize("name", PIPELINES)
def test_every_pipeline_names_only_things_that_exist(name):
    config, models = FILES.pipeline(name), FILES.models()
    assert config.description
    assert config.index.embedding_model in models.embedders
    assert config.generation.model in models.generators
    assert FILES.prompt(config.generation.prompt).refusal
    if config.retrieval.reranker:
        assert config.retrieval.reranker in models.rerankers
    if config.guardrails:
        FILES.load(GuardrailPolicy, "guardrails", config.guardrails)
    if config.routing:
        FILES.load(RoutingPolicy, "routing", config.routing)


def test_the_judge_comes_from_another_family_than_the_models_it_grades():
    judge = FILES.load(JudgeConfig, ".", "judge").model
    families = {name.split("-")[0].rstrip("0123456789.") for name in FILES.models().generators}
    assert not any(judge.startswith(family) for family in families)


def test_the_recorded_runs_are_complete():
    shipped = recordings.read(PROJECT_ROOT / "evaluation" / "recorded.json.xz")
    known = {*PIPELINES, *FILES.models().generators}
    for recording in shipped.recordings:
        run = recording.run
        assert run.status == "finished" and run.summary and run.total == len(recording.rows)
        assert set(run.pipeline.split(", ")) <= known
    kinds = {recording.run.kind for recording in shipped.recordings}
    assert kinds == {"quality", "retrieval", "security", "benchmark"}, "every page has something to show"
    assert "/Users/" not in shipped.model_dump_json(), "nothing about the computer except its hardware"


@pytest.mark.parametrize("kind", ["quality", "retrieval", "security"])
def test_every_gate_has_a_baseline(kind):
    baseline = Snapshot.read(PROJECT_ROOT / "evaluation" / "baselines" / f"{kind}.json")
    assert baseline.run.kind == kind and baseline.run.total == len(baseline.results)
