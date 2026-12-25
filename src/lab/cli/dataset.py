"""lab dataset: check, extend and share golden datasets."""

from collections import Counter
from pathlib import Path
from typing import Annotated

import typer
from rich.markup import escape
from rich.table import Table

from lab.cli.common import console, open_services
from lab.cli.evaluation import CORPUS, GOLDEN, Corpus
from lab.core.config import PROJECT_ROOT
from lab.corpus import manifest
from lab.evaluation import datasets, judge, synthetic
from lab.evaluation.datasets import Dataset
from lab.evaluation.workspace import Workspace
from lab.services import Services

app = typer.Typer(no_args_is_help=True, help="Check, extend and share golden datasets.")

DRAFTS = PROJECT_ROOT / "datasets" / "drafts.jsonl"


@app.command("check")
def check_command(path: Path = GOLDEN, corpus: Corpus = CORPUS) -> None:
    """Validate every case and find every quote in the documents."""
    with open_services() as services:
        dataset = datasets.load(path)
        _locate_all(services, dataset, corpus)
        table = Table("category", "dev", "test")
        counts = Counter((case.category, case.split) for case in dataset.cases)
        for category in sorted({case.category for case in dataset.cases}):
            table.add_row(category, str(counts[category, "dev"]), str(counts[category, "test"]))
        console.print(table)
        console.print(f"{len(dataset.cases)} cases, version {dataset.version}, every quote found")


@app.command("import")
def import_command(source: Path, target: Path = GOLDEN, corpus: Corpus = CORPUS) -> None:
    """Add the cases of another JSONL file. Existing ids are an error, never a silent replacement."""
    with open_services() as services:
        merged = Dataset.of(target.stem, [*datasets.load(target).cases, *datasets.load(source).cases])
        datasets.parse(target.name, datasets.to_jsonl(merged.cases))
        _locate_all(services, merged, corpus)
        datasets.save(merged, target)
        console.print(f"{target.name} now has {len(merged.cases)} cases, version {merged.version}")


@app.command("draft")
def draft_command(
    count: Annotated[int, typer.Option(help="How many usable drafts to aim for.")] = 5, seed: int = 0
) -> None:
    """Let a language model draft test cases. Review them before importing."""
    with open_services() as services:
        golden = datasets.load(GOLDEN)
        # The judge model writes the questions, not the generator. No model should write its own exam.
        writer = judge.load(services)
        documents = []
        for entry in manifest(CORPUS).documents:
            if "everyone" in entry.readers and entry.owner != "mallory":
                documents.append((entry.file, (CORPUS / entry.file).read_text("utf-8")))
        cases = list(synthetic.draft(writer, documents, count, golden.cases, seed))
        if not cases:
            console.print("[yellow]no usable draft; try another --seed[/]")
            raise typer.Exit(1)
        datasets.save(Dataset.of("drafts", cases), DRAFTS)
        for case in cases:
            console.print(
                f"[bold]{escape(case.question)}[/]\n  {escape(case.reference)}  [dim]{case.facts[0][0].document}[/]"
            )
        file = DRAFTS.relative_to(PROJECT_ROOT)
        console.print(f"\n{len(cases)} drafts in {file}. Read and edit them, then: uv run lab dataset import {file}")


def _locate_all(services: Services, dataset: Dataset, corpus: Path) -> None:
    with Workspace(services, [corpus]) as workspace:
        workspace.load(services.index_of())
        for case in dataset.cases:
            datasets.locate(case, workspace.text_of)
