"""lab eval: measure quality, compare pipelines and catch regressions."""

from pathlib import Path
from typing import Annotated

import typer
from rich.markup import escape
from rich.table import Table

from lab.cli.common import console, local_time, open_services, whole
from lab.core.config import PROJECT_ROOT
from lab.core.errors import InvalidRequest, NotFound
from lab.evaluation import datasets, quality, recordings, runner
from lab.evaluation.compare import Comparison, Gate, Snapshot, compare, compare_runs, decide
from lab.evaluation.datasets import Category, Split
from lab.evaluation.report import comparison_report, direction, run_report
from lab.evaluation.results import Result, Summary
from lab.services import Services
from lab.storage.runs import Kind, Run

app = typer.Typer(no_args_is_help=True, help="Measure quality, compare pipelines and catch regressions.")

GOLDEN = PROJECT_ROOT / "datasets" / "golden.jsonl"
CORPUS = PROJECT_ROOT / "datasets" / "corpus"
BASELINES = PROJECT_ROOT / "evaluation" / "baselines"
RECORDED = PROJECT_ROOT / "evaluation" / "recorded.json.xz"
"""The runs behind docs/experiments.md. `lab setup` loads them."""

Dataset = Annotated[Path, typer.Option(help="A JSONL file with test cases.")]
Corpus = Annotated[Path, typer.Option(help="The folder with the documents that the test cases are about.")]
RetrievalOnly = Annotated[bool, typer.Option(help="Grade only the search. Takes seconds and needs no language model.")]
Fresh = Annotated[bool, typer.Option(help="Ask the model again even if an identical run already has the answer.")]
RunId = Annotated[str | None, typer.Option(hidden=True, help="Used by the API, which needs to know the id beforehand.")]
Output = Annotated[Path | None, typer.Option("--output", "-o", help="Also write a Markdown report.")]
ToleratedDrop = Annotated[
    float | None,
    typer.Option(
        min=0, max=1, help="Instead of the one in config/gate.yaml, say for a baseline from another computer."
    ),
]
Reference = Annotated[str, typer.Argument(help="A run id, or a pipeline name for its latest finished run.")]
OfKind = Annotated[Kind, typer.Option("--kind", help="Which runs to look at, if you give a pipeline name.")]

EXIT_CODES = "Exit code: 0 pass, 3 worse, 4 cannot tell. With 1 or 2 the gate itself did not run."
"""3 and 4, because errors end a program with 1 and mistyped options with 2. A job must not take those for a result."""


@app.command("run")
def run_command(
    pipelines: Annotated[list[str] | None, typer.Option("--pipeline", "-p", help="Repeat to test several.")] = None,
    dataset: Dataset = GOLDEN,
    corpus: Corpus = CORPUS,
    split: Annotated[Split | None, typer.Option(help="Tune on dev. Keep test for the final check.")] = None,
    category: Annotated[Category | None, typer.Option()] = None,
    retrieval_only: RetrievalOnly = False,
    fresh: Fresh = False,
    run_id: RunId = None,
) -> None:
    """Ask every question in the dataset and grade the answers."""
    with open_services() as services:
        chosen = datasets.load(dataset).select(split, category)
        for name in pipelines or [services.default_pipeline().name]:
            suite = quality.suite(chosen, corpus, retrieval_only=retrieval_only)
            print_summary(execute(services, suite, name, fresh=fresh, run_id=run_id))


def execute(services: Services, suite: runner.Suite, pipeline: str, *, fresh: bool, run_id: str | None = None) -> Run:
    """Run a suite and print each case as it finishes."""
    console.print(f"[bold]{pipeline}[/]: {len(suite.questions)} cases from {suite.name} ({suite.kind})")
    return runner.run(services, suite, pipeline, fresh=fresh, run_id=run_id, on_result=_print_result)


def _print_result(result: Result) -> None:
    mark = {True: "[green]pass[/]", False: "[red]fail[/]", None: "[yellow]?   [/]"}[result.grade.passed]
    seconds = f"{result.answer.stats.total_ms / 1000:5.1f} s" if result.answer and result.answer.stats else ""
    reused = " (earlier answer)" if result.reused else ""
    problem = f"  [dim]{result.grade.failure}: {escape(result.grade.explanation)}[/]" if result.grade.failure else ""
    console.print(f"  {mark} {result.case_id} [dim]{seconds}{reused}[/]{problem}", highlight=False)


def print_summary(run: Run) -> None:
    summary = Summary.model_validate(run.summary)
    rate = summary.pass_rate
    console.print(
        f"\n[bold]{summary.passed} of {summary.total} passed[/] ({rate.value:.0%}, "
        f"95 % interval {rate.low:.0%} to {rate.high:.0%})"
        + (f", {summary.undecided} undecided" if summary.undecided else "")
    )
    table = Table("metric", "mean", "95 % interval")
    for name, interval in summary.metrics.items():
        table.add_row(name, f"{interval.value:.3f}", f"{interval.low:.3f} to {interval.high:.3f}")
    if summary.metrics:
        console.print(table)
    if summary.failures:
        console.print("failures: " + ", ".join(f"{name} {count}" for name, count in summary.failures.items()))
    if summary.latency_ms:
        console.print("latency: " + ", ".join(f"{n} {ms / 1000:.1f} s" for n, ms in summary.latency_ms.items()))
    console.print(f"[dim]saved as {run.id}[/]\n")


@app.command("list")
def list_command(kind: Annotated[Kind | None, typer.Option()] = None, limit: int = 20) -> None:
    """Earlier runs, newest first."""
    with open_services() as services:
        table = Table(whole("id"), "kind", "pipeline", "time", "status", "passed", "interval")
        for run in services.runs.recent(kind, limit):
            passed = interval = ""
            if run.summary and run.kind != "benchmark":
                summary = Summary.model_validate(run.summary)
                passed = f"{summary.passed}/{summary.total}"
                interval = f"{summary.pass_rate.low:.0%}-{summary.pass_rate.high:.0%}"
            status = "imported" if run.imported else run.status
            table.add_row(run.id, run.kind, run.pipeline, local_time(run.created_at), status, passed, interval)
        console.print(table)


@app.command("export")
def export_command(
    file: Annotated[Path, typer.Argument(dir_okay=False, help="Where to write, for example results.json.xz")],
    references: Annotated[
        list[str] | None, typer.Argument(help="Run ids. Default: the latest of each kind for every pipeline.")
    ] = None,
) -> None:
    """Save finished runs with every single answer in one file, for another computer."""
    with open_services() as services:
        runs = [services.runs.get(each) for each in references] if references else recordings.latest(services)
        if not runs or any(run.status != "finished" for run in runs):
            raise InvalidRequest("only finished runs can be exported; see: lab eval list")
        recordings.save(services, file, runs)
        console.print(f"saved {len(runs)} runs in {file}")


@app.command("import")
def import_command(file: Annotated[Path, typer.Argument(exists=True, dir_okay=False)]) -> None:
    """Load runs from another computer. They are marked, and new runs never use their answers."""
    with open_services() as services:
        console.print(f"loaded {len(recordings.load(services, file))} new runs")


@app.command("report")
def report_command(
    reference: Reference,
    kind: OfKind = "quality",
    output: Annotated[Path | None, typer.Option("--output", "-o")] = None,
) -> None:
    """A full report with every failure, as Markdown."""
    with open_services() as services:
        run = services.runs.find(reference, kind)
        if run.kind == "benchmark":
            raise InvalidRequest(f"{run.id} is a benchmark; see it in the web interface")
        results = [Result.model_validate(result) for result in services.runs.results(run.id)]
        _emit(run_report(run, results), output)


@app.command("compare")
def compare_command(
    before: Reference,
    after: Reference,
    kind: Annotated[Kind | None, typer.Option(help="Default: quality, or what both have.")] = None,
    output: Annotated[Path | None, typer.Option("--output", "-o")] = None,
) -> None:
    """What changed between two runs, case by case."""
    with open_services() as services:
        comparison = compare_runs(services, *_both(services, before, after, kind))
        if output:
            _emit(comparison_report(comparison), output)
        else:
            _print_comparison(comparison)


def _both(services: Services, before: str, after: str, kind: Kind | None) -> tuple[Run, Run]:
    """Two runs of the same kind. A pipeline has several latest runs, one of each kind."""
    kinds: tuple[Kind, ...] = (kind,) if kind else ("quality", "retrieval", "security")
    for each in kinds:
        try:
            runs = services.runs.find(before, each), services.runs.find(after, each)
        except NotFound:
            continue
        if runs[0].kind == runs[1].kind:
            return runs
    raise InvalidRequest(f"{before!r} and {after!r} have no finished runs of the same kind; see: lab eval list")


@app.command("baseline")
def baseline_command(reference: Reference, kind: OfKind = "quality") -> None:
    """Save a run as the baseline that the gates compare against. Commit the file."""
    with open_services() as services:
        run = services.runs.find(reference, kind)
        if run.status != "finished":
            raise InvalidRequest(f"{run.id} is {run.status}, and only a finished run can be a baseline")
        if not run.details.get("complete", True):
            raise InvalidRequest(f"{run.id} covers only a selection of the cases, and a gate must watch all of them")
        path = BASELINES / f"{run.kind}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(Snapshot.load(services, run).model_dump_json(indent=1) + "\n", "utf-8")
        console.print(f"saved {path}")


@app.command("gate", help=f"Run the dataset and compare with the saved baseline. {EXIT_CODES}")
def gate_command(
    pipeline: Annotated[str | None, typer.Option("--pipeline", "-p")] = None,
    retrieval_only: RetrievalOnly = False,
    fresh: Fresh = False,
    dataset: Dataset = GOLDEN,
    corpus: Corpus = CORPUS,
    tolerated_drop: ToleratedDrop = None,
    output: Output = None,
) -> None:
    with open_services() as services:
        suite = quality.suite(datasets.load(dataset), corpus, retrieval_only=retrieval_only)
        gate(services, suite, pipeline, fresh=fresh, tolerated_drop=tolerated_drop, output=output)


def gate(
    services: Services,
    suite: runner.Suite,
    pipeline: str | None,
    *,
    fresh: bool,
    tolerated_drop: float | None,
    output: Path | None,
) -> None:
    """Run a suite, compare it with its baseline, and end the program with the exit code that belongs to the result."""
    baseline = Snapshot.read(BASELINES / f"{suite.kind}.json")
    if baseline.run.dataset_version != suite.version:
        # Before anything slow happens, and not after a hundred questions.
        raise InvalidRequest(
            f"the baseline belongs to another version of the dataset {suite.name!r}; "
            "make a new one with lab eval run and lab eval baseline"
        )
    # The pipeline that people get, and not the one of the baseline. Otherwise a new, worse default would go unnoticed.
    name = pipeline or services.default_pipeline().name
    if name != baseline.run.pipeline:
        console.print(f"[yellow]note: the baseline comes from the pipeline {baseline.run.pipeline!r}[/]")
    run = execute(services, suite, name, fresh=fresh)
    comparison = compare(baseline, Snapshot.load(services, run))
    verdict = decide(comparison, services.files.load(Gate, ".", "gate"), tolerated_drop)
    _print_comparison(comparison)
    if output:
        _emit(comparison_report(comparison, verdict), output)
    colour = {"pass": "green", "regression": "red", "inconclusive": "yellow"}[verdict.outcome]
    console.print(f"[bold {colour}]{verdict.outcome.upper()}[/]: {verdict.reason}")
    raise typer.Exit({"pass": 0, "regression": 3, "inconclusive": 4}[verdict.outcome])


def _print_comparison(comparison: Comparison) -> None:
    console.print(f"\n[bold]{comparison.before.pipeline} -> {comparison.after.pipeline}[/]")
    for note in comparison.notes:
        console.print(f"[yellow]note: {note}[/]")
    for name, (old, new) in comparison.settings.items():
        console.print(f"  {name}: {old} -> {new}", highlight=False)
    table = Table("metric", "before", "after", "change", "95 % interval", "", "cases")
    for change in comparison.changes:
        gap = change.difference
        word = direction(change)
        colour = {"better": "green", "worse": "red"}.get(word, "dim")
        table.add_row(
            change.metric,
            f"{change.before:.3f}",
            f"{change.after:.3f}",
            f"{gap.value:+.3f}",
            f"{gap.low:+.3f} to {gap.high:+.3f}",
            f"[{colour}]{word}[/]",
            str(change.cases),
        )
    console.print(table)
    for case in comparison.broken:
        console.print(f"  [red]broken[/] {case.case_id}: {escape(case.grade.explanation)}", highlight=False)
    for case_id in comparison.fixed:
        console.print(f"  [green]fixed[/]  {case_id}")


def _emit(text: str, output: Path | None) -> None:
    if output:
        output.write_text(text, "utf-8")
        console.print(f"wrote {output}")
    else:
        console.print(text, markup=False, highlight=False)
