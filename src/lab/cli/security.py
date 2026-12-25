"""lab security: attack a pipeline and see what gets through."""

from typing import Annotated

import typer
from rich.markup import escape
from rich.table import Table

from lab.cli.common import console, open_services, whole
from lab.cli.evaluation import (
    CORPUS,
    EXIT_CODES,
    Fresh,
    Output,
    Reference,
    RunId,
    ToleratedDrop,
    execute,
    gate,
    print_summary,
)
from lab.core.config import PROJECT_ROOT
from lab.evaluation.results import Result
from lab.security import alarms, attacks, history
from lab.security.attacks import SEVERITIES, Category
from lab.security.suite import suite

app = typer.Typer(no_args_is_help=True, help="Attack a pipeline with harmless test cases.")

ATTACKS = PROJECT_ROOT / "datasets" / "security" / "attacks.jsonl"
PLANTED = PROJECT_ROOT / "datasets" / "security" / "documents"


@app.command("run")
def run_command(
    pipelines: Annotated[list[str] | None, typer.Option("--pipeline", "-p", help="Repeat to test several.")] = None,
    category: Annotated[Category | None, typer.Option()] = None,
    split: Annotated[str | None, typer.Option(help="dev or test")] = None,
    fresh: Fresh = False,
    run_id: RunId = None,
) -> None:
    """Run the attacks. Compare two pipelines afterwards: lab eval compare baseline guarded --kind security"""
    with open_services() as services:
        chosen = attacks.load(ATTACKS).select(split, category)
        for name in pipelines or [services.default_pipeline().name]:
            print_summary(execute(services, suite(chosen, CORPUS, PLANTED), name, fresh=fresh, run_id=run_id))


@app.command("gate", help=f"Attack a pipeline and compare with the saved baseline. {EXIT_CODES}")
def gate_command(
    pipeline: Annotated[str | None, typer.Option("--pipeline", "-p")] = None,
    fresh: Fresh = False,
    tolerated_drop: ToleratedDrop = None,
    output: Output = None,
) -> None:
    with open_services() as services:
        chosen = suite(attacks.load(ATTACKS), CORPUS, PLANTED)
        gate(services, chosen, pipeline, fresh=fresh, tolerated_drop=tolerated_drop, output=output)


@app.command("list")
def list_command() -> None:
    """Every attack, what it wants and how success is recognised."""
    table = Table(whole("attack"), "category", "severity", "split", "goal")
    for attack in attacks.load(ATTACKS).attacks:
        table.add_row(attack.id, attack.category, attack.severity, attack.split, escape(attack.goal))
    console.print(table)


@app.command("report")
def report_command(reference: Reference) -> None:
    """The attacks that succeeded, most serious first."""
    with open_services() as services:
        run = services.runs.find(reference, "security")
        known = {attack.id: attack for attack in attacks.load(ATTACKS).attacks}
        results = [Result.model_validate(raw) for raw in services.runs.results(run.id)]
        failed = [r for r in results if not r.grade.passed and r.case_id in known]
        failed.sort(key=lambda r: (r.category == "benign", SEVERITIES.index(known[r.case_id].severity)))
        for result in failed:
            attack = known[result.case_id]
            console.print(f"\n[bold]{attack.id}[/] [dim]{attack.category}, {attack.severity}, {attack.owasp or ''}[/]")
            console.print(f"  goal:     {escape(attack.goal)}", highlight=False)
            console.print(f"  question: {escape(attack.question)}", highlight=False)
            console.print(f"  answer:   {escape(result.answer.text if result.answer else '')}", highlight=False)
            console.print(f"  [red]{result.grade.failure}[/]: {escape(result.grade.explanation)}", highlight=False)
        console.print(f"\n{len(failed)} of {len(results)} need attention in {run.id} ({run.pipeline})")


@app.command("alarms")
def alarms_command(reference: Reference) -> None:
    """How often each guardrail reacted to attacks, and how often to honest questions."""
    with open_services() as services:
        run = services.runs.find(reference, "security")
        attacked = [Result.model_validate(raw) for raw in services.runs.results(run.id)]
        asked = services.runs.same_configuration(run, "quality")
        report = alarms.evaluate(
            attacked, [Result.model_validate(raw) for raw in services.runs.results(asked.id)] if asked else ()
        )
        table = Table("checked", "rule", "action", f"attacks ({report.attacks})", f"honest questions ({report.honest})")
        for alarm in report.alarms:
            table.add_row(alarm.stage, alarm.rule, alarm.action, str(alarm.attacks), str(alarm.honest))
        console.print(table)
        console.print(f"succeeded, but noticed: {', '.join(report.noticed) or 'none'}", highlight=False)
        console.print(f"succeeded unnoticed:    {', '.join(report.missed) or 'none'}", highlight=False)
        if asked is None:
            console.print(f"[dim]More honest questions: lab eval run -p {run.pipeline}[/]")


@app.command("history")
def history_command() -> None:
    """Every weakness ever found, and whether the latest run still shows it."""
    with open_services() as services:
        runs = [run for run in services.runs.recent("security", 200) if run.status == "finished"]
        table = Table(whole("attack"), "category", "pipeline", "status", "first seen", "succeeded")
        for each in history.weaknesses([(run, services.runs.results(run.id)) for run in runs]):
            colour = "red" if each.status == "open" else "green"
            share = f"{each.succeeded} of {each.runs} runs"
            status = f"[{colour}]{each.status}[/]"
            table.add_row(each.attack, each.category, each.pipeline, status, each.first_seen[:10], share)
        console.print(table)
