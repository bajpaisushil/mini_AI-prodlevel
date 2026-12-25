"""lab bench, lab route and lab cache: speed, choosing a model, and reusing answers."""

from typing import Annotated

import typer
from rich.markup import escape
from rich.table import Table

from lab import benchmark
from lab.benchmark import Benchmark, ModelSpeed
from lab.cli.common import Pipeline, User, console, open_services
from lab.core.config import PROJECT_ROOT
from lab.core.errors import InvalidRequest, LabError
from lab.evaluation import caching, routing
from lab.rag.context import assemble
from lab.routing.policy import RoutingPolicy
from lab.services import Services

route_app = typer.Typer(no_args_is_help=True, help="See and measure which model answers which question.")
cache_app = typer.Typer(no_args_is_help=True, help="Reuse answers, and measure the risk of doing so.")

PAIRS = PROJECT_ROOT / "datasets" / "question_pairs.jsonl"


def bench(
    models: Annotated[
        list[str] | None, typer.Argument(help="Default: every installed model in config/models.yaml")
    ] = None,
    run_id: Annotated[str | None, typer.Option(hidden=True)] = None,
) -> None:
    """Measure speed and memory of language models. Takes one to four minutes per model."""
    with open_services() as services:
        chosen = models or [name for name in services.registry.generators if _is_installed(services, name)]
        if not chosen:
            raise InvalidRequest("none of the models in config/models.yaml is installed; see: lab doctor")
        run = benchmark.run(services, chosen, run_id=run_id, on_model=_print_speed)
        table = Table("embedding model", "texts at once", "texts per second")
        for each in Benchmark.model_validate(run.summary).embeddings:
            for size, speed in each.texts_per_s.items():
                table.add_row(each.model, str(size), f"{speed:.0f}")
        console.print(table)
        console.print(f"[dim]saved as {run.id}[/]")


def _is_installed(services: Services, name: str) -> bool:
    try:
        return bool(services.models.digest(name))
    except LabError:
        return False


def _print_speed(speed: ModelSpeed) -> None:
    console.print(f"\n[bold]{speed.model}[/]")
    if speed.footprint:
        size, share = speed.footprint.memory_bytes / 1e9, speed.footprint.gpu_share
        console.print(f"  {size:.1f} GB in memory, {share:.0%} of it on the graphics processor")
    console.print(f"  loading took {speed.load_ms / 1000:.1f} s")
    table = Table("scenario", "requests", "prompt", "reused", "first token", "total", "slowest", "reads/s", "writes/s")
    for each in speed.timings:
        table.add_row(
            each.scenario,
            str(each.requests),
            f"{each.prompt_tokens:.0f}",
            f"{each.reused_tokens:.0f}",
            f"{each.first_token_ms / 1000:.2f} s",
            f"{each.total_ms / 1000:.2f} s",
            f"{each.slowest_ms / 1000:.2f} s",
            f"{each.prompt_tokens_per_s:.0f}" if each.prompt_tokens_per_s else "",
            f"{each.output_tokens_per_s:.0f}" if each.output_tokens_per_s else "",
        )
    console.print(table)
    for load in speed.load:
        console.print(
            f"  {load.requests} requests, {load.at_once} at once: {load.total_ms / 1000:.1f} s in all, "
            f"{load.median_ms / 1000:.1f} s each, {load.output_tokens_per_s:.0f} tokens/s together"
        )
    if speed.speed_kept:
        console.print(f"  the last request ran at {speed.speed_kept:.0%} of the speed of the first")
    if speed.quality:
        rate = speed.quality.pass_rate
        console.print(
            f"  quality: {speed.quality.passed} of {speed.quality.total} golden questions "
            f"({rate.low:.0%} to {rate.high:.0%}), from {speed.quality.run_id}"
        )
        if speed.quality.latency_ms:
            median, p95 = (speed.quality.latency_ms[name] / 1000 for name in ("total_p50", "total_p95"))
            console.print(f"  a whole answer there took {median:.1f} s (median) and {p95:.1f} s (95th percentile)")
    else:
        console.print("  [yellow]quality unknown: run lab eval run with a pipeline that uses this model[/]")


@route_app.command("explain")
def explain_command(question: str, pipeline: Pipeline = "routed", user: User = None) -> None:
    """Which model would answer this question, and why. Nothing is generated."""
    with open_services() as services:
        built = services.pipeline(pipeline)
        if built.router is None:
            raise InvalidRequest(f"the pipeline {pipeline!r} has no routing policy")
        hits = built.retrieve(services.users.principal(user), question)
        context = assemble(hits, built.config.generation.max_context_chars)
        route = built.router.choose(question, context.used, len(context.text) + len(built.prompt.system))
        console.print(f"[bold]{route.model}[/]\n  {escape(route.reason)}")
        for name, value in route.signals.items():
            console.print(f"  [dim]{name.replace('_', ' ')}: {value:g}[/]")


@route_app.command("evaluate")
def evaluate_routing_command(
    small: Annotated[str, typer.Option(help="A run in which the small model answered everything.")] = "small",
    large: Annotated[str, typer.Option(help="A run in which the large model answered everything.")] = "baseline",
    policies: Annotated[
        list[str] | None, typer.Option("--policy", help="A file in config/routing, without .yaml. Default: all.")
    ] = None,
    split: Annotated[str | None, typer.Option(help="dev or test. Tune rules on dev only.")] = None,
) -> None:
    """Score routing policies with the answers of two finished runs. Takes no model and no time."""
    from lab.cli.evaluation import GOLDEN
    from lab.evaluation import datasets

    with open_services() as services:
        wanted = {case.id for case in datasets.load(GOLDEN).cases if case.split == split} if split else None
        names = policies or sorted(path.stem for path in (services.settings.config_dir / "routing").glob("*.yaml"))
        for name in names:
            rules = services.files.load(RoutingPolicy, "routing", name)
            try:
                report = routing.evaluate_runs(services, rules, small, large, wanted)
            except InvalidRequest as error:
                advice = "Run both pipelines, or name two runs that belong together with --small and --large"
                raise InvalidRequest(f"{error.message}. {advice} (see: lab eval list)") from error
            _print_routing(name, report)


def _print_routing(policy: str, report: routing.RoutingReport) -> None:
    console.print(f"\n[bold]{policy}[/]")
    table = Table("strategy", "passed", "mean time", "small model")
    for each in report.strategies:
        table.add_row(
            each.name,
            f"{each.passed:.0f} of {each.total}",
            f"{each.mean_ms / 1000:.1f} s",
            f"{each.small_share:.0%}",
        )
    console.print(table)
    if report.accuracy:
        console.print(
            f"the choice mattered for {report.decisive} questions, and {report.decided_right} of them went to the "
            f"right model ({report.accuracy.low:.0%} to {report.accuracy.high:.0%})"
        )
    if report.wrongly_small:
        console.print(f"[yellow]the small model failed on: {', '.join(report.wrongly_small)}[/]")
    console.print("rules: " + ", ".join(f"{name} {count}" for name, count in report.rules.items()))


@cache_app.command("evaluate")
def evaluate_cache_command(
    model: Annotated[str | None, typer.Option(help="An embedding model from config/models.yaml.")] = None,
) -> None:
    """How often a semantic cache would help, and how often it would give a wrong answer."""
    with open_services() as services:
        name = model or services.default_pipeline().index.embedding_model
        report = caching.evaluate(services.models.embedder(name), caching.load_pairs(PAIRS))
        table = Table(
            "similarity from",
            f"same question, reused (of {report.same})",
            f"different question, wrong (of {report.different})",
        )
        for each in report.thresholds:
            table.add_row(f"{each.similarity:.2f}", str(each.reused), f"[red]{each.wrong}[/]" if each.wrong else "0")
        console.print(table)
        console.print("most similar questions with different answers:")
        for similarity, a, b in report.most_similar_but_different:
            console.print(f"  {similarity:.3f}  {escape(a)}  /  {escape(b)}", highlight=False)
