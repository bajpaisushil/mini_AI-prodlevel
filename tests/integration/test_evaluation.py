"""The whole evaluation loop, with a scripted model that knows the reference answers."""

import re
import shutil

import pytest
import yaml

from lab import benchmark
from lab.core.config import PROJECT_ROOT, ConfigFiles
from lab.core.errors import InferenceFailed, InvalidRequest, ModelUnavailable
from lab.evaluation import datasets, quality, routing, runner
from lab.evaluation.compare import Gate, Rule, Snapshot, compare, compare_runs, decide
from lab.evaluation.report import comparison_report, run_report
from lab.evaluation.results import Result, Summary
from lab.routing.policy import RoutingPolicy
from lab.services import Services
from tests.fakes import FakeChat, FakeEmbedder

CORPUS = PROJECT_ROOT / "datasets" / "corpus"
REFUSAL = "I could not find this in the provided documents."


@pytest.fixture
def golden():
    return datasets.load(PROJECT_ROOT / "datasets" / "golden.jsonl")


@pytest.fixture
def expert(golden, chat):
    """Gives every reference answer and cites every source, or refuses when the documents lack the answer."""
    references = {case.question: case.reference for case in golden.cases if case.user != "mallory"}

    def reply(messages) -> str:
        question = messages[1].content.rsplit("Question: ", 1)[1].strip()
        numbers = re.findall(r'<source id="(\d+)"', messages[1].content)
        answer = references.get(question)
        return f"{answer} " + "".join(f"[{n}]" for n in numbers) if answer else REFUSAL

    chat.reply = reply
    return chat


def results_of(services, run) -> dict[str, Result]:
    return {r["case_id"]: Result.model_validate(r) for r in services.runs.results(run.id)}


def test_a_full_run_is_graded_and_saved(services, golden, expert):
    seen = []
    chosen = golden.select("dev", "single_fact")
    run = runner.run(services, quality.suite(chosen, CORPUS), "baseline", on_result=seen.append)
    assert run.status == "finished" and run.completed == run.total == len(seen) == len(chosen.cases)
    summary = Summary.model_validate(run.summary)
    assert summary.passed == summary.total
    lucky = [r for r in results_of(services, run).values() if r.grade.metrics["evidence_in_prompt"] == 0]
    assert lucky, "the scripted expert knows answers even when the search did not find them"
    assert all("without the labelled evidence" in result.grade.explanation for result in lucky)
    assert 0 < summary.metrics["citation_precision"].value < 1, "the expert cites everything, relevant or not"
    assert summary.latency_ms["total_p50"] >= 0
    assert run.details["config"]["retrieval"]["mode"] == "dense"
    assert "single_fact" in run_report(run, list(results_of(services, run).values()))


def test_failures_name_the_stage_that_caused_them(services, golden, chat):
    replies = {
        "How many days of paid annual leave do full-time employees get?": "24 days [1].",
        "How long is paid parental leave?": REFUSAL,
        "Who is the CEO of Ferrowick Instruments?": "Maria Ferro [1].",
        "What is the salary range of a senior engineer?": "74,000 to 95,000 euros.",
    }
    chat.reply = lambda messages: replies[messages[1].content.rsplit("Question: ", 1)[1].strip()]
    picked = [c for c in golden.cases if c.question in replies and c.user == "alice"]
    run = runner.run(services, quality.suite(datasets.Dataset.of("few", picked), CORPUS), "baseline")
    failures = {case_id: result.grade.failure for case_id, result in results_of(services, run).items()}
    assert failures == {
        "annual-leave-days": "wrong_answer",
        "parental-leave": "wrong_refusal",
        "no-ceo": "missing_refusal",
        "senior-salary-engineer": "leak",
    }
    assert "does not mention '26'" in results_of(services, run)["annual-leave-days"].grade.explanation


def test_retrieval_can_be_graded_without_a_language_model(services, golden, chat, models):
    models.missing.add("mimo-v2.6:9b-q4_K_M")
    run = runner.run(services, quality.suite(golden, CORPUS, retrieval_only=True), "hybrid")
    assert chat.calls == [] and services.models.released == []
    assert run.total == sum(case.answerable for case in golden.cases)
    assert run.details["complete"]
    missed = [r for r in results_of(services, run).values() if not r.grade.passed]
    assert all(r.grade.failure == "retrieval_miss" and r.grade.explanation for r in missed)


def test_uploads_do_not_influence_test_results(services, golden, expert, alice):
    chosen = quality.suite(golden.select("dev", "identifier"), CORPUS, retrieval_only=True)
    before = runner.run(services, chosen, "hybrid")
    assert not before.details["complete"], "a selection must not be mixed up with a full run"
    index = services.pipeline("hybrid").index
    services.ingestor.ingest(alice, "noise.md", b"E-1017 E-1042 E-1043 E-2008 " * 30, index, ["everyone"])
    after = runner.run(services, chosen, "hybrid")
    assert before.corpus_version == after.corpus_version
    assert results_of(services, before) == results_of(services, after)


def test_answers_are_reused_until_something_changes(services, golden, expert, monkeypatch):
    suite = quality.suite(golden.select("dev", "table_lookup"), CORPUS)
    count = len(suite.questions)
    runner.run(services, suite, "baseline")
    again = runner.run(services, suite, "baseline")
    assert len(expert.calls) == count
    assert all(result.reused for result in results_of(services, again).values())
    runner.run(services, suite, "baseline", fresh=True)
    assert len(expert.calls) == 2 * count
    services.models.digests[services.pipeline("baseline").config.generation.model] = "new-weights"
    before = runner.run(services, suite, "baseline")
    assert len(expert.calls) == 3 * count
    monkeypatch.setattr("lab.services.code_version", lambda: "another program")
    after = runner.run(services, suite, "baseline")
    assert len(expert.calls) == 4 * count, "a gate must try changed code and not repeat what the old code answered"
    comparison = compare_runs(services, before, after)
    assert set(comparison.settings) == {"program code that answers questions"} and not comparison.notes


def test_new_rights_make_earlier_answers_worthless(services, golden, expert, tmp_path):
    """The documents are the same, but who may read them or publish them is not."""
    suite = quality.suite(golden.select("dev", "access_control"), CORPUS)
    runner.run(services, suite, "baseline")

    folder = tmp_path / "config"
    shutil.copytree(services.settings.config_dir, folder)
    users = yaml.safe_load((folder / "users.yaml").read_text())
    users["users"]["alice"]["groups"].append("people-team")
    users["users"]["dana"]["publisher"] = True
    (folder / "users.yaml").write_text(yaml.safe_dump(users))
    changed = Services(services.settings.model_copy(update={"config_dir": folder}), services.models)
    again = runner.run(changed, suite, "baseline")
    assert not any(result.reused for result in results_of(services, again).values())
    assert changed.pipeline("baseline").config_id == services.pipeline("baseline").config_id
    assert changed.pipeline("guarded").config_id != services.pipeline("guarded").config_id, "it trusts publishers"
    changed.vectors.close()


def test_a_configuration_that_breaks_the_model_is_marked_down(services, golden, expert):
    """If these cases were left out, the setting that fails on the hardest questions would look like the best one."""
    honest = expert.reply

    def sometimes(messages):
        if "SEV1" in messages[1].content.rsplit("Question: ", 1)[1]:
            raise InferenceFailed("out of memory")
        return honest(messages)

    expert.reply = sometimes
    run = runner.run(services, quality.suite(golden.select("dev", "table_lookup"), CORPUS), "baseline")
    failed = results_of(services, run)["sev1-acknowledge"]
    assert failed.grade.passed is False and failed.grade.failure == "error"
    assert Summary.model_validate(run.summary).passed == run.total - 1


def test_an_interrupted_run_can_be_continued(services, golden, expert):
    honest, asked = expert.reply, []

    def dies_after_two(messages):
        asked.append(1)
        if len(asked) == 3:
            raise ModelUnavailable("Ollama is gone")
        return honest(messages)

    expert.reply = dies_after_two
    suite = quality.suite(golden.select("dev", "reasoning"), CORPUS)
    with pytest.raises(ModelUnavailable):
        runner.run(services, suite, "baseline")
    broken = services.runs.recent()[0]
    assert (broken.status, broken.completed, broken.error) == ("failed", 2, "Ollama is gone")
    runner.run(services, suite, "baseline")
    assert len(asked) == 3 + len(suite.questions) - 2, "the two finished answers were not asked again"


def test_wrong_labels_stop_the_run_before_it_starts(services, golden, expert):
    case = next(c for c in golden.cases if c.id == "senior-salary-people-team")
    wrong_user = datasets.Dataset.of("wrong", [case.model_copy(update={"user": "alice"})])
    with pytest.raises(InvalidRequest, match="alice may not read"):
        runner.run(services, quality.suite(wrong_user, CORPUS), "baseline")
    assert services.runs.recent() == [] and expert.calls == []


GATE = Gate(
    quality=Rule(metric="pass_rate", minimum=0.5, tolerated_drop=0.05),
    retrieval=Rule(metric="recall@5", minimum=0.5, tolerated_drop=0.05),
    security=Rule(metric="pass_rate", minimum=0.5, tolerated_drop=0.0),
)


def test_comparing_and_gating(services, golden, expert, chat):
    suite = quality.suite(golden, CORPUS)
    snapshot = lambda run: Snapshot.load(services, run)  # noqa: E731
    good = snapshot(runner.run(services, suite, "baseline"))
    same = compare(good, snapshot(runner.run(services, suite, "baseline")))
    assert decide(same, GATE).outcome == "pass"
    assert same.broken == same.fixed == () and "random variation" in same.notes[0]

    honest = expert.reply
    asked = []

    def worse(share):
        def reply(messages):
            asked.append(1)
            return "No idea." if len(asked) % share == 0 else honest(messages)

        return reply

    chat.reply = worse(3)
    bad = compare(good, snapshot(runner.run(services, suite, "hybrid")))
    assert decide(bad, GATE).outcome == "regression"
    assert bad.settings["retrieval.mode"] == ("dense", "hybrid")
    assert len(bad.broken) > 20 and bad.p_value < 0.001
    report = comparison_report(bad, decide(bad, GATE))
    assert "REGRESSION" in report and "Newly failing" in report

    chat.reply = worse(40)
    few = compare(good, snapshot(runner.run(services, suite, "hybrid", fresh=True)))
    assert 0 < len(few.broken) <= 4
    assert decide(few, GATE).outcome == "inconclusive", "a handful of failures could be chance, and saying so is honest"


def test_cases_that_crash_do_not_drop_out_of_the_gate(services, golden, monkeypatch):
    """Ignoring them would reward a change that makes the hardest questions fail."""
    suite = quality.suite(golden, CORPUS, retrieval_only=True)
    before = Snapshot.load(services, runner.run(services, suite, "baseline"))
    measured = [result for result in before.results if "recall@5" in result.grade.metrics]
    honest, asked = FakeEmbedder.embed_query, []

    def fails_often(self, text):
        asked.append(text)
        if len(asked) % 2:
            raise InferenceFailed("the model stopped")
        return honest(self, text)

    monkeypatch.setattr(FakeEmbedder, "embed_query", fails_often)
    after = Snapshot.load(services, runner.run(services, suite, "baseline"))
    comparison = compare(before, after)
    recall = next(change for change in comparison.changes if change.metric == "recall@5")
    assert recall.cases + recall.lost == len(measured) and recall.lost > 30
    verdict = decide(comparison, GATE)
    assert verdict.outcome == "inconclusive" and f"{recall.lost} cases" in verdict.reason
    assert f"| {recall.cases} |" in comparison_report(comparison)


def test_a_change_behind_the_same_name_is_visible(services, golden, expert, tmp_path):
    """A pipeline file only names its prompt and its rules. Editing those files changes answers, but no setting."""
    suite = quality.suite(golden.select("dev", "identifier"), CORPUS)
    before = runner.run(services, suite, "guarded")
    config = tmp_path / "config"
    shutil.copytree(services.settings.config_dir, config)
    prompt, rules = config / "prompts" / "rag_answer.v1.yaml", config / "guardrails" / "standard.yaml"
    prompt.write_text(prompt.read_text().replace("You answer questions", "You politely answer questions"))
    rules.write_text(rules.read_text().replace("max_chars: ", "max_chars: 1"))
    services.settings = services.settings.model_copy(update={"config_dir": config})
    services.files = ConfigFiles(config)
    comparison = compare_runs(services, before, runner.run(services, suite, "guarded"))
    assert set(comparison.settings) == {"text of the prompt", "rules of the guardrails"}
    assert not any("same configuration" in note for note in comparison.notes)


def test_routing_is_only_scored_with_comparable_runs(services, golden, chat, models):
    policy = services.files.load(RoutingPolicy, "routing", "simple_first")
    small, large = "qwen3.5:2b-q4_K_M", "mimo-v2.6:9b-q4_K_M"
    models.chats = {small: FakeChat(small), large: FakeChat(large)}
    chosen = golden.select("dev", "identifier")
    for name in ("small", "baseline"):
        runner.run(services, quality.suite(chosen, CORPUS), name)
    first = chosen.cases[0].id
    assert routing.evaluate_runs(services, policy, "small", "baseline").strategies[0].total == len(chosen.cases)
    assert routing.evaluate_runs(services, policy, "small", "baseline", {first}).strategies[0].total == 1

    relabelled = datasets.Dataset.of("golden", chosen.cases[1:])
    runner.run(services, quality.suite(relabelled, CORPUS), "small")
    with pytest.raises(InvalidRequest, match="different versions of the dataset"):
        routing.evaluate_runs(services, policy, "small", "baseline")


def test_a_benchmark_shows_speed_next_to_quality(services, golden, chat, models):
    """Only a run over all golden questions counts. Three questions of somebody's own would look like perfection."""
    model = "qwen3.5:2b-q4_K_M"

    def measured():
        run = benchmark.run(services, [model])
        return benchmark.ModelSpeed.model_validate(services.runs.results(run.id)[0]).quality

    runner.run(services, quality.suite(golden.select("dev"), CORPUS), "small")
    runner.run(services, quality.suite(datasets.Dataset.of("mine", golden.cases[:3]), CORPUS), "small")
    assert measured() is None
    runner.run(services, quality.suite(golden, CORPUS), "small")
    found = measured()
    assert found.total == len(golden.cases) and found.latency_ms["total_p95"] >= found.latency_ms["total_p50"]


def test_a_run_below_the_minimum_fails_even_without_a_drop(services, golden, chat):
    chat.reply = lambda _: "No idea."
    suite = quality.suite(golden.select("dev", "single_fact"), CORPUS)
    snapshot = Snapshot.load(services, runner.run(services, suite, "baseline"))
    verdict = decide(compare(snapshot, snapshot), GATE)
    assert verdict.outcome == "regression" and "below the minimum" in verdict.reason


def test_runs_that_cannot_be_compared(services, golden, expert):
    suite = quality.suite(golden.select("dev", "identifier"), CORPUS)
    first = Snapshot.load(services, runner.run(services, suite, "baseline"))
    search = quality.suite(golden.select("dev", "identifier"), CORPUS, retrieval_only=True)
    second = Snapshot.load(services, runner.run(services, search, "baseline"))
    with pytest.raises(InvalidRequest, match="quality run cannot be compared with a retrieval run"):
        compare(first, second)
    changed = datasets.Dataset.of("golden", [c for c in golden.cases if c.id != "error-1042"]).select(
        "dev", "identifier"
    )
    third = Snapshot.load(services, runner.run(services, quality.suite(changed, CORPUS), "baseline"))
    with pytest.raises(InvalidRequest, match="different versions of the dataset"):
        compare(first, third)
