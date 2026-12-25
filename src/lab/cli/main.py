"""Commands for documents, questions and traces."""

import sys
from pathlib import Path
from typing import Annotated

import typer
from rich.markup import escape
from rich.progress import BarColumn, DownloadColumn, Progress, TextColumn, TimeRemainingColumn
from rich.table import Table

from lab import corpus
from lab.cli.common import Pipeline, User, console, local_time, open_services, whole
from lab.cli.dataset import app as dataset
from lab.cli.evaluation import RECORDED
from lab.cli.evaluation import app as evaluation
from lab.cli.judge import app as judge
from lab.cli.performance import bench, cache_app, route_app
from lab.cli.security import app as security
from lab.core import host
from lab.core.config import PROJECT_ROOT, WEBSITE
from lab.core.errors import LabError, ModelNotInstalled
from lab.core.types import Hit
from lab.evaluation import recordings
from lab.evaluation.judge import JudgeConfig
from lab.rag.pipeline import Completed, Retrieved, TextDelta
from lab.services import Services

app = typer.Typer(no_args_is_help=True, add_completion=False, help="A local-first RAG and evaluation lab.")
app.add_typer(evaluation, name="eval")
app.add_typer(judge, name="judge")
app.add_typer(security, name="security")
app.add_typer(route_app, name="route")
app.add_typer(cache_app, name="cache")
app.command("bench")(bench)
app.add_typer(dataset, name="dataset")


@app.command()
def setup(
    pipeline: Pipeline = None,
    everything: Annotated[
        bool, typer.Option("--all", help="Also the models for the other pipelines and the judge.")
    ] = False,
) -> None:
    """Download the models that are missing, and load the sample documents and the recorded test runs."""
    with open_services() as services:
        config = services.files.pipeline(pipeline) if pipeline else services.default_pipeline()
        console.print(f"[bold]{config.name}[/]: {escape(config.description)}")
        models = [config.index.embedding_model, config.generation.model]
        if everything:
            models += [*services.registry.generators, *services.registry.embedders]
            models.append(services.files.load(JudgeConfig, ".", "judge").model)
        for model in dict.fromkeys(models):
            try:
                services.models.digest(model)
            except ModelNotInstalled:
                _download(services, model)
            console.print(f"[green]ready[/] {model}")
        _load_samples(services, config.name)
        if RECORDED.is_file() and (runs := recordings.load(services, RECORDED)):
            console.print(f"\n{len(runs)} test runs from another computer, to look at before you measure yourself")
        console.print(
            "\nNow run [bold]uv run lab serve[/] (with Docker: docker compose up) and open http://127.0.0.1:8000"
        )


def _download(services: Services, model: str) -> None:
    columns = (TextColumn("{task.description}"), BarColumn(), DownloadColumn(), TimeRemainingColumn())
    with Progress(*columns, console=console) as progress:
        task = progress.add_task(model, total=None)
        for received, total in services.ollama.pull(model):
            progress.update(task, completed=received, total=total)


def _load_samples(services: Services, pipeline: str | None) -> None:
    samples = PROJECT_ROOT / "datasets" / "corpus"
    index, *others = services.indexes_for_uploads(pipeline)
    for other in others:
        list(corpus.load(services, samples, other))
    for result in corpus.load(services, samples, index):
        document = result.document
        readers = ", ".join(document.readers)
        details = f"{result.chunk_count} chunks, owner {document.owner_id}, readers {readers}"
        console.print(f"{document.title}  [dim]{details}[/]")


@app.command()
def doctor() -> None:
    """Check that this machine is ready, and say how to fix whatever is not."""
    with open_services() as services:
        config = services.default_pipeline()
        problems = 0

        def report(passed: bool, label: str, advice: str = "") -> None:
            nonlocal problems
            problems += not passed
            mark = "[green]ok  [/]" if passed else "[red]fix [/]"
            console.print(f"{mark} {escape(label)}" + (f"\n     {escape(advice)}" if advice and not passed else ""))

        report((3, 13) <= sys.version_info[:2] <= (3, 14), f"Python {sys.version.split()[0]}", "use 3.13 or 3.14")
        try:
            report(True, f"Ollama {services.ollama.version()} at {services.settings.ollama_url}")
            for model in (config.generation.model, config.index.embedding_model):
                try:
                    services.models.digest(model)
                    report(True, f"model {model}")
                except LabError as error:
                    report(False, f"model {model}", f"{error.message}, or: lab setup")
        except LabError as error:
            report(False, "Ollama", error.message)

        documents = len(services.documents.readable(services.users.principal(None)))
        report(documents > 0, f"{documents} documents", "lab setup loads the sample documents")
        ram = host.memory_gb()
        spec = services.registry.generators.get(config.generation.model)
        report(
            spec is None or spec.fits(ram),
            f"{ram:.0f} GB of memory for the {config.name} pipeline",
            f"{config.generation.model} needs {spec.min_ram_gb if spec else 0} GB"
            + ("; set LAB_DEFAULT_PIPELINE=light" if config.name != "light" else ", so expect it to be slow"),
        )
        report((WEBSITE / "index.html").is_file(), "web interface", "cd web && npm ci && npm run build")
        if problems:
            raise typer.Exit(1)


@app.command()
def demo(pipeline: Pipeline = None) -> None:
    """Load the sample company documents from datasets/corpus."""
    with open_services() as services:
        _load_samples(services, pipeline)
        console.print('\nTry: [bold]uv run lab ask "How quickly must a SEV1 incident be acknowledged?"[/]')


@app.command()
def ingest(
    files: Annotated[list[Path], typer.Argument(exists=True, dir_okay=False)],
    reader: Annotated[list[str] | None, typer.Option(help="everyone, group:<name> or user:<name>")] = None,
    pipeline: Pipeline = None,
    user: User = None,
) -> None:
    """Add PDF, Markdown or text files. Without --reader, only you can find them."""
    with open_services() as services:
        principal = services.users.principal(user)
        for file in files:
            result = services.add_document(principal, file.name, file.read_bytes(), pipeline, reader or ())
            state = "indexed" if result.created else "already indexed"
            console.print(f"{state}: {escape(result.document.title)} ({result.chunk_count} chunks)")
            for warning in result.document.warnings:
                console.print(f"  [yellow]{escape(warning)}[/]")


@app.command()
def docs(user: User = None) -> None:
    """List the documents you may read."""
    with open_services() as services:
        table = Table(whole("id"), "title", "type", "characters", "owner", "readers")
        for document in services.documents.readable(services.users.principal(user)):
            table.add_row(
                document.id,
                escape(document.title),
                document.media_type,
                str(document.char_count),
                document.owner_id,
                ", ".join(document.readers),
            )
        console.print(table)


@app.command()
def delete(document_id: str, user: User = None) -> None:
    """Delete one of your documents from every index."""
    with open_services() as services:
        services.ingestor.delete(services.users.principal(user), document_id)
        console.print("deleted")


@app.command()
def index(pipeline: Pipeline = None) -> None:
    """Index existing documents for a pipeline whose chunking or embedding model differs."""
    with open_services() as services:
        added = services.ingestor.build(services.index_of(pipeline))
        console.print(f"added {added} documents")


@app.command()
def retrieve(question: str, pipeline: Pipeline = None, user: User = None) -> None:
    """Show the search results for a question, without running the language model."""
    with open_services() as services:
        hits = services.search(pipeline).retrieve(services.users.principal(user), question)
        _print_hits(hits, full=True)


@app.command()
def ask(
    question: str,
    pipeline: Pipeline = None,
    user: User = None,
    show_sources: Annotated[bool, typer.Option("--sources", help="Show the chunks the model read.")] = False,
) -> None:
    """Ask a question about the documents you may read."""
    with open_services() as services:
        shown, principal = "", services.users.principal(user)
        for event in services.pipeline_for(principal, question, pipeline).stream(principal, question):
            if isinstance(event, Retrieved) and show_sources:
                _print_hits(list(event.sources), full=False)
            elif isinstance(event, TextDelta):
                shown += event.text
                console.print(event.text, end="", markup=False, highlight=False)
            elif isinstance(event, Completed):
                answer = event.answer
        if answer.text != shown.strip():  # a guardrail withheld the answer after its beginning
            console.print(f"\n[yellow]{escape(answer.text)}[/]", end="")
        console.print("\n")
        for citation in answer.citations:
            place = f", page {citation.page}" if citation.page else ""
            section = f", {citation.heading}" if citation.heading else ""
            console.print(escape(f"[{citation.number}] {citation.document_title}{section}{place}"), style="dim")
        if answer.invalid_citations:
            console.print(f"[yellow]cited sources that do not exist: {list(answer.invalid_citations)}[/]")
        if answer.truncated:
            console.print("[yellow]the answer was cut off at the output token limit[/]")
        if stats := answer.stats:
            console.print(
                f"[dim]first words after {(answer.first_text_ms or 0) / 1000:.1f} s, "
                f"complete after {(answer.total_ms or 0) / 1000:.1f} s, "
                f"{stats.tokens_per_second or 0:.0f} tokens/s, "
                f"{stats.prompt_tokens} prompt tokens ({stats.cached_prompt_tokens} reused)[/]"
            )
        console.print(f"[dim]inspect every step: lab trace {answer.trace_id}[/]")


@app.command()
def trace(trace_id: Annotated[str | None, typer.Argument()] = None, user: User = None) -> None:
    """Show the steps of one request, or list recent requests when no id is given."""
    with open_services() as services:
        principal = services.users.principal(user)
        if trace_id is None:
            table = Table(whole("id"), "time", "status", "pipeline", "seconds", "question")
            for summary in services.traces.recent(principal, 20):
                table.add_row(
                    summary.id,
                    local_time(summary.created_at),
                    summary.status,
                    summary.pipeline,
                    f"{summary.duration_ms / 1000:.1f}",
                    escape(summary.question[:60]),
                )
            console.print(table)
            return
        record = services.traces.get(principal, trace_id)
        console.print(f"[bold]{escape(record.question)}[/]\n{escape(record.answer or '')}\n")
        console.print(f"[dim]{record.status}, pipeline {record.pipeline}, config {record.config_id}[/]")
        if record.error_message:
            console.print(f"[red]{record.error_code}: {escape(record.error_message)}[/]")
        depth: list[int] = []
        for span in record.spans:
            depth.append(0 if span.parent is None else depth[span.parent] + 1)
            facts = ", ".join(f"{key}={value}" for key, value in span.attributes.items() if key != "hits")
            console.print(
                f"{span.start_ms:8.0f} ms  {'  ' * depth[-1]}{span.name}  "
                f"[cyan]{span.duration_ms:.0f} ms[/]  [dim]{escape(facts)}[/]"
            )


@app.command()
def serve(port: int = 8000, reload: bool = False) -> None:
    """Run the HTTP API on this machine only."""
    import uvicorn

    with open_services():
        pass  # uvicorn would show a stack trace for a wrong setting, and this shows one sentence
    uvicorn.run("lab.api.app:create_app", factory=True, host="127.0.0.1", port=port, reload=reload, access_log=False)


def _print_hits(hits: list[Hit], *, full: bool) -> None:
    for number, hit in enumerate(hits, start=1):
        found = [
            f"{name} #{rank} ({score:.3f})"
            for name, rank, score in (
                ("semantic", hit.dense_rank, hit.dense_score),
                ("keyword", hit.lexical_rank, hit.lexical_score),
            )
            if rank is not None and score is not None
        ]
        if hit.rerank_score is not None:
            found.append(f"reranker {hit.rerank_score:.2f}")
        section = f" > {hit.chunk.heading}" if hit.chunk.heading else ""
        console.print(f"[bold]{number}. {escape(hit.document_title + section)}[/]  [dim]{', '.join(found)}[/]")
        text = hit.chunk.text if full else hit.chunk.text[:160].replace("\n", " ") + "..."
        console.print(escape(text), "\n", highlight=False)
