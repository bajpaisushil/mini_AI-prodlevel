"""lab judge: grade runs with a local model, and find out how far that model can be trusted."""

import random
from typing import Annotated

import typer
from rich.markup import escape
from rich.table import Table

from lab.cli.common import console, open_services
from lab.cli.evaluation import Reference
from lab.core import host
from lab.core.config import PROJECT_ROOT
from lab.evaluation import answer_metrics, calibration, judge
from lab.evaluation.results import Result
from lab.evaluation.stats import Interval
from lab.storage.judgements import Judgement

app = typer.Typer(no_args_is_help=True, help="Grade answers with a local model, and test that model.")

LABELS = PROJECT_ROOT / "datasets" / "judge_labels.jsonl"


@app.command("run")
def run_command(
    reference: Reference,
    sample: Annotated[int | None, typer.Option(help="Grade only this many. Every run gets the same questions.")] = None,
) -> None:
    """Grade the answers of a finished run. See the result with: lab eval compare, lab judge show."""
    with open_services() as services, host.stay_awake():
        run = services.runs.find(reference, "quality")
        grader = judge.load(services)
        console.print(f"[bold]{grader.model}[/] grades {run.id} ({run.pipeline})")
        failed = judge.grade_run(services, grader, run, sample=sample, on_result=_print_judgements)
        if failed:
            console.print(f"[yellow]{failed} answers could not be graded[/]")
        _print_scores([j for j in services.judgements.of_run(run.id) if j.judge == grader.id])


def _print_judgements(result: Result, judgements: list[Judgement]) -> None:
    low = [f"{j.criterion.removeprefix('judge.')}: {escape(j.reason)}" for j in judgements if j.value < 1]
    mark = "[yellow]look[/]" if low else "[green]good[/]"
    console.print(f"  {mark} {result.case_id}  [dim]{' | '.join(low)}[/]", highlight=False)


def _print_scores(judgements: list[Judgement]) -> None:
    table = Table("criterion", "answers", "mean")
    for criterion in sorted({j.criterion for j in judgements}):
        values = [j.value for j in judgements if j.criterion == criterion]
        table.add_row(criterion, str(len(values)), f"{sum(values) / len(values):.3f}")
    console.print(table)


@app.command("calibrate")
def calibrate_command() -> None:
    """Compare the judge with answers whose quality is known."""
    with open_services() as services, host.stay_awake():
        grader = judge.load(services)
        everything = calibration.load_labelled(LABELS)
        for split in ("dev", "test"):
            examples = [example for example in everything if example.split == split]
            console.print(f"\n[bold]{grader.model}[/] on {len(examples)} labelled answers ({split})")
            report = calibration.agreement(grader, examples)
            services.judgements.save_report("agreement", grader.id, grader.model, report)
            print_agreement(report)


def print_agreement(report: calibration.AgreementReport) -> None:
    table = Table("criterion", "answers", "bad answers caught", "good answers passed", "kappa")
    for each in report.criteria:
        table.add_row(
            each.criterion, str(each.total), _share(each.bad_caught), _share(each.good_passed), f"{each.kappa:.2f}"
        )
    console.print(table)
    for each in report.criteria:
        for mistake in each.mistakes:
            said = "good" if not mistake.label else "bad"
            console.print(
                f"  {each.criterion}: called {mistake.case_id} {said}. [dim]{escape(mistake.reason)}[/]",
                highlight=False,
            )
    if report.unjudged:
        console.print(f"[yellow]{report.unjudged} verdicts were unusable[/]")


@app.command("consistency")
def consistency_command(times: int = 3) -> None:
    """Ask for the same verdicts several times, and in pairs with the order swapped."""
    with open_services() as services, host.stay_awake():
        grader = judge.load(services)
        examples = calibration.load_labelled(LABELS)
        repeated = calibration.repeatability(grader, examples, times)
        services.judgements.save_report("repeatability", grader.id, grader.model, repeated)
        console.print(f"same verdict {times} times in a row: {_share(repeated.unanimous)}")
        for case_id, yes in repeated.unstable.items():
            console.print(f"  [dim]{case_id}: yes {yes} times, no {times - yes} times[/]")
        bias = calibration.position_bias(grader, examples)
        services.judgements.save_report("position_bias", grader.id, grader.model, bias)
        console.print(f"winner changed when the answers swapped places: {_share(bias.flipped)} of {bias.pairs} pairs")
        console.print(f"when it chose one, took the first: {_share(bias.chose_first)} (50 % means no bias)")
        console.print(f"chose the better answer in both orders: {_share(bias.correct)}")


@app.command("frameworks")
def frameworks_command(
    reference: Reference, sample: Annotated[int, typer.Option(help="How many answers to grade.")] = 10
) -> None:
    """Grade some answers with DeepEval and RAGAS too. Needs: uv sync --extra frameworks"""
    with open_services() as services, host.stay_awake():
        from lab.evaluation import frameworks

        run = services.runs.find(reference, "quality")
        grader = judge.load(services)
        config = services.default_pipeline()
        embedder = services.models.embedder(config.index.embedding_model)
        results = [Result.model_validate(raw) for raw in services.runs.results(run.id)]
        answered = [r for r in results if r.answer and not answer_metrics.refused(r.answer)]
        chosen = random.Random(0).sample(answered, min(sample, len(answered)))  # noqa: S311
        judgements = []
        for result in chosen:
            assert result.answer is not None  # noqa: S101 - filtered above
            sources = [hit.chunk.text for hit in result.answer.sources]
            scores = frameworks.score(grader, embedder, result.question, result.answer.text, sources)
            console.print(f"  {result.case_id}  [dim]{', '.join(f'{k} {v:.2f}' for k, v in scores.items())}[/]")
            judgements += [
                Judgement(run_id=run.id, case_id=result.case_id, judge=grader.id, criterion=name, value=value)
                for name, value in scores.items()
            ]
            services.judgements.save(judgements[-len(scores) :])
        _print_scores(judgements)


@app.command("show")
def show_command(reference: Reference) -> None:
    """What judges and people said about a run, and how often they agree."""
    with open_services() as services:
        run = services.runs.find(reference, "quality")
        judgements = services.judgements.of_run(run.id)
        for name in sorted({j.judge for j in judgements}):
            console.print(f"[bold]{name}[/]")
            _print_scores([j for j in judgements if j.judge == name])
            if name.startswith("judge_"):
                report = calibration.with_people(judgements, name)
                if report.criteria:
                    console.print("agreement with people:")
                    print_agreement(report)


def _share(interval: Interval | None) -> str:
    if interval is None:
        return "no examples"
    return f"{interval.value:.0%} ({interval.low:.0%} to {interval.high:.0%})"
