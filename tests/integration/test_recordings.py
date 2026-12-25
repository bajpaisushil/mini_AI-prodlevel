"""Runs that travel from one computer to another in a file."""

import lzma

import pytest

from lab import benchmark
from lab.core.config import PROJECT_ROOT
from lab.core.errors import InvalidRequest
from lab.evaluation import datasets, quality, recordings, routing, runner
from lab.evaluation.calibration import Repeatability
from lab.evaluation.results import Result
from lab.evaluation.stats import proportion
from lab.routing.policy import RoutingPolicy
from lab.services import Services
from lab.storage.judgements import Judgement

CORPUS = PROJECT_ROOT / "datasets" / "corpus"


@pytest.fixture
def elsewhere(services, tmp_path):
    """The same application on another computer."""
    built = Services(services.settings.model_copy(update={"data_dir": tmp_path / "elsewhere"}), services.models)
    yield built
    built.vectors.close()


@pytest.fixture
def suite():
    golden = datasets.load(PROJECT_ROOT / "datasets" / "golden.jsonl")
    return quality.suite(golden.select("dev", "identifier"), CORPUS)


def test_a_run_arrives_complete_and_marked(services, elsewhere, suite, tmp_path):
    run = runner.run(elsewhere, suite, "baseline")
    verdict = Judgement(run_id=run.id, case_id=suite.questions[0].id, judge="judge_1", criterion="judge.x", value=1)
    elsewhere.judgements.save([verdict])
    report = Repeatability(answers=2, times=3, unanimous=proportion(2, 2), unstable={})
    elsewhere.judgements.save_report("repeatability", "judge_1", "granite", report)
    recordings.save(elsewhere, tmp_path / "runs.xz", [run])

    assert [each.id for each in recordings.load(services, tmp_path / "runs.xz")] == [run.id]
    assert services.runs.get(run.id) == run.model_copy(update={"imported": True})
    assert services.runs.rows(run.id) == elsewhere.runs.rows(run.id)
    assert services.judgements.of_run(run.id) == [verdict]
    assert services.judgements.reports() == elsewhere.judgements.reports()

    assert recordings.load(services, tmp_path / "runs.xz") == [], "nothing is added twice"
    assert len(services.judgements.reports()) == 1


def test_answers_from_another_computer_are_not_used_again(services, elsewhere, suite, chat, tmp_path):
    recordings.save(elsewhere, tmp_path / "runs.xz", [runner.run(elsewhere, suite, "baseline")])
    recordings.load(services, tmp_path / "runs.xz")
    asked = len(chat.calls)
    own = runner.run(services, suite, "baseline")
    assert len(chat.calls) == asked + len(suite.questions)
    assert not any(Result.model_validate(raw).reused for raw in services.runs.results(own.id))


def test_times_of_two_computers_are_not_mixed(services, elsewhere, suite, tmp_path):
    golden = quality.suite(datasets.load(PROJECT_ROOT / "datasets" / "golden.jsonl"), CORPUS)
    recordings.save(elsewhere, tmp_path / "runs.xz", [runner.run(elsewhere, golden, "small")])
    recordings.load(services, tmp_path / "runs.xz")
    runner.run(services, golden, "baseline")
    policy = services.files.load(RoutingPolicy, "routing", "by_weakness")
    with pytest.raises(InvalidRequest, match="another computer"):
        routing.evaluate_runs(services, policy, "small", "baseline")

    run = benchmark.run(services, ["qwen3.5:2b-q4_K_M"])
    measured = benchmark.ModelSpeed.model_validate(services.runs.results(run.id)[0]).quality
    assert measured.total == len(golden.questions), "the answers are as good on any computer"
    assert measured.latency_ms == {}


def test_only_the_latest_complete_runs_are_recorded(services, suite):
    golden = datasets.load(PROJECT_ROOT / "datasets" / "golden.jsonl")
    runner.run(services, suite, "baseline")
    everything = quality.suite(golden, CORPUS, retrieval_only=True)
    runner.run(services, everything, "baseline")
    newest = [runner.run(services, everything, name).id for name in ("baseline", "hybrid")]
    assert {run.id for run in recordings.latest(services)} == set(newest)


def test_another_file_is_refused(services, tmp_path):
    for content in (b"not compressed", lzma.compress(b'{"something": "else"}')):
        (tmp_path / "file.xz").write_bytes(content)
        with pytest.raises(InvalidRequest, match="was not written by"):
            recordings.load(services, tmp_path / "file.xz")
