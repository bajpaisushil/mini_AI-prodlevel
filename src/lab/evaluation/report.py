"""Reports as Markdown, readable in a terminal, a pull request or a file."""

import json
from collections.abc import Sequence

from lab.core.errors import InvalidRequest
from lab.evaluation.compare import Change, Comparison, Verdict
from lab.evaluation.results import Result, Summary
from lab.evaluation.stats import Interval
from lab.storage.runs import Run


def run_report(run: Run, results: Sequence[Result]) -> str:
    if run.summary is None:
        raise InvalidRequest(f"{run.id} has no results to report, because it is {run.status}")
    summary = Summary.model_validate(run.summary)
    machine = run.details.get("machine", {})
    lines = [
        f"# {run.kind.capitalize()} run: {run.pipeline}",
        "",
        f"- Run `{run.id}`, {run.created_at[:16].replace('T', ' ')} UTC",
        f"- Configuration `{run.config_id}`, dataset {run.dataset} `{run.dataset_version}`",
        f"- Machine: {', '.join(f'{key} {value}' for key, value in machine.items())}",
        "",
        f"**{summary.passed} of {summary.total} passed ({_percent(summary.pass_rate)})**"
        + (f", {summary.undecided} undecided" if summary.undecided else ""),
        "",
        *_table(
            ("Category", "Passed", "Total"),
            [(name, share.passed, share.total) for name, share in summary.categories.items()],
        ),
    ]
    if summary.metrics:
        metrics = [(name, f"{i.value:.3f}", f"{i.low:.3f} to {i.high:.3f}") for name, i in summary.metrics.items()]
        lines += ["", "## Metrics", "", *_table(("Metric", "Mean", "95 % interval"), metrics)]
    if summary.latency_ms:
        times = [(name.replace("_", " "), f"{ms / 1000:.1f} s") for name, ms in summary.latency_ms.items()]
        lines += ["", "## Latency", "", *_table(("Measure", "Time"), times)]
    failed = [result for result in results if not result.grade.passed]
    if failed:
        lines += ["", "## Failures"]
        for result in failed:
            answer = result.answer.text.replace("\n", " ") if result.answer else "no answer"
            lines += [
                "",
                f"### {result.case_id} ({result.grade.failure})",
                "",
                f"- Question ({result.user}): {result.question}",
                f"- Answer: {answer}",
                f"- Why it failed: {result.grade.explanation}",
            ]
    lines += ["", "## Configuration", "", "```json", json.dumps(run.details.get("config", {}), indent=2), "```", ""]
    return "\n".join(lines)


def comparison_report(comparison: Comparison, verdict: Verdict | None = None) -> str:
    before, after = comparison.before, comparison.after
    lines = [f"# {before.pipeline} → {after.pipeline}", ""]
    if verdict:
        lines += [f"**{verdict.outcome.upper()}**: {verdict.reason}", ""]
    lines += [f"Run `{before.id}` compared with `{after.id}`."]
    lines += [f"- Note: {note}" for note in comparison.notes]
    if comparison.settings:
        rows = [(f"`{key}`", old, new) for key, (old, new) in comparison.settings.items()]
        lines += ["", "## Changed settings", "", *_table(("Setting", "Before", "After"), rows)]
    lines += [
        "",
        "## Metrics",
        "",
        *_table(("Metric", "Before", "After", "Change", "95 % interval", "", "Cases"), _changes(comparison)),
    ]
    lines += ["", f"McNemar test on the changed cases: p = {comparison.p_value:.3f}", ""]
    if comparison.broken:
        lines += [f"## Newly failing ({len(comparison.broken)})", ""]
        lines += [f"- `{case.case_id}` ({case.grade.failure}): {case.grade.explanation}" for case in comparison.broken]
    if comparison.fixed:
        lines += ["", f"## Newly passing ({len(comparison.fixed)})", "", *[f"- `{case}`" for case in comparison.fixed]]
    return "\n".join(lines) + "\n"


def direction(change: Change) -> str:
    """Whether the data show a change, in one word."""
    if change.difference.low > 0:
        return "better"
    if change.difference.high < 0:
        return "worse"
    return "unclear" if change.changed else "same"


def _changes(comparison: Comparison) -> list[tuple[object, ...]]:
    return [
        (
            change.metric,
            f"{change.before:.3f}",
            f"{change.after:.3f}",
            f"{change.difference.value:+.3f}",
            f"{change.difference.low:+.3f} to {change.difference.high:+.3f}",
            direction(change),
            change.cases,
        )
        for change in comparison.changes
    ]


def _table(header: Sequence[str], rows: Sequence[Sequence[object]]) -> list[str]:
    return [
        f"| {' | '.join(header)} |",
        f"|{'---|' * len(header)}",
        *(f"| {' | '.join(str(cell).replace('|', '/') for cell in row)} |" for row in rows),
    ]


def _percent(interval: Interval) -> str:
    return f"{interval.value:.0%}, 95 % interval {interval.low:.0%} to {interval.high:.0%}"
