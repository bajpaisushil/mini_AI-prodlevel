"""Comparing two runs, and deciding whether a change made things worse."""

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Literal, Self

from pydantic import BaseModel

from lab.core.config import Frozen
from lab.core.errors import InvalidRequest
from lab.core.types import Value
from lab.evaluation import stats
from lab.evaluation.results import Grade
from lab.evaluation.stats import Interval
from lab.services import Services
from lab.storage.runs import Run


class Graded(BaseModel):
    """The part of a result that a comparison needs."""

    case_id: str
    question: str
    grade: Grade


class Snapshot(BaseModel):
    """A run with its results. It can be saved as a file, so that a baseline can live in version control."""

    run: Run
    results: list[Graded]

    @classmethod
    def load(cls, services: Services, run: Run, judge: str | None = None) -> Self:
        """Read a run. The scores that this judge gave are added as metrics such as "judge.correctness"."""
        scores: dict[str, dict[str, float]] = defaultdict(dict)
        for judgement in services.judgements.of_run(run.id):
            if judgement.judge == judge:
                scores[judgement.case_id][judgement.criterion] = judgement.value
        results = [Graded.model_validate(result) for result in services.runs.results(run.id)]
        for result in results:
            result.grade.metrics.update(scores[result.case_id])
        return cls(run=run, results=results)

    @classmethod
    def read(cls, path: Path) -> Self:
        if not path.is_file():
            command = f"lab eval baseline <pipeline> --kind {path.stem}"
            raise InvalidRequest(f"no baseline at {path}; create one from a finished run with: {command}")
        return cls.model_validate_json(path.read_text("utf-8"))


class Change(Value):
    metric: str
    before: float
    after: float
    difference: Interval
    cases: int
    """Cases that have this metric in both runs. Only these are compared."""
    changed: int
    """How many of them have another value now."""
    lost: int
    """Cases that had this metric before and have none now, because they ended in an error."""


class Comparison(Value):
    before: Run
    after: Run
    settings: dict[str, tuple[Any, Any]]
    """Everything that differs, as (before, after). For texts and model files it is a short hash of the content."""
    notes: tuple[str, ...]
    changes: tuple[Change, ...]
    """The pass rate first, then every metric both runs have."""
    p_value: float
    """McNemar's test on the cases whose result changed."""
    broken: tuple[Graded, ...]
    """Cases that passed before and do not now, with what went wrong now."""
    fixed: tuple[str, ...]


def compare_runs(services: Services, before: Run, after: Run) -> Comparison:
    """Compare two saved runs, with the scores of the one judge that graded most questions in both.

    Scores of different judges are never mixed. One of them may simply be stricter than the other.
    """
    first, second = ({(each.judge, each.case_id) for each in services.judgements.of_run(r.id)} for r in (before, after))
    both = Counter(judge for judge, _ in first & second if not judge.startswith("human:"))
    judge = both.most_common(1)[0][0] if both else None
    comparison = compare(Snapshot.load(services, before, judge), Snapshot.load(services, after, judge))
    if first and second and judge is None:
        note = "the runs were graded by different judges, so the scores of the judges are left out"
        return comparison.model_copy(update={"notes": (*comparison.notes, note)})
    return comparison


def compare(before: Snapshot, after: Snapshot) -> Comparison:
    if before.run.kind != after.run.kind:
        raise InvalidRequest(f"a {before.run.kind} run cannot be compared with a {after.run.kind} run")
    require_same_dataset(before.run, after.run)

    old = {result.case_id: result for result in before.results}
    pairs = [(old[result.case_id], result) for result in after.results if result.case_id in old]
    if not pairs:
        raise InvalidRequest("the two runs have no test case in common")

    changes = [_change("pass_rate", [(bool(a.grade.passed), bool(b.grade.passed)) for a, b in pairs])]
    for metric in pairs[0][1].grade.metrics | {name: 0 for _, b in pairs for name in b.grade.metrics}:
        both = [(a.grade.metrics, b.grade.metrics) for a, b in pairs]
        measured = [(a[metric], b[metric]) for a, b in both if metric in a and metric in b]
        if measured:
            changes.append(_change(metric, measured, lost=sum(metric in a and metric not in b for a, b in both)))

    broken = tuple(b for a, b in pairs if a.grade.passed and not b.grade.passed)
    fixed = tuple(b.case_id for a, b in pairs if b.grade.passed and not a.grade.passed)
    return Comparison(
        before=before.run,
        after=after.run,
        settings=_differences(before.run, after.run),
        notes=tuple(_notes(before, after, len(pairs))),
        changes=tuple(changes),
        p_value=stats.mcnemar(len(broken), len(fixed)),
        broken=broken,
        fixed=fixed,
    )


def require_same_dataset(one: Run, other: Run) -> None:
    if one.dataset_version != other.dataset_version:
        raise InvalidRequest("the two runs used different versions of the dataset; run the older one again")


def _change(metric: str, pairs: Sequence[tuple[float, float]], lost: int = 0) -> Change:
    before, after = zip(*pairs, strict=True)
    return Change(
        metric=metric,
        before=sum(before) / len(pairs),
        after=sum(after) / len(pairs),
        difference=stats.paired_difference(before, after),
        cases=len(pairs),
        changed=sum(a != b for a, b in pairs),
        lost=lost,
    )


def _notes(before: Snapshot, after: Snapshot, common: int) -> list[str]:
    notes = []
    if common < max(len(before.results), len(after.results)):
        notes.append(f"only the {common} test cases that both runs contain are compared")
    same_documents = before.run.corpus_version == after.run.corpus_version
    if not same_documents:
        notes.append("the documents or the groups of the users changed between the two runs")
    if before.run.details.get("machine") != after.run.details.get("machine"):
        notes.append(
            "the runs come from different machines or Python versions, so do not compare their speed, and expect that "
            "passages which are almost equally similar to a question have changed places"
        )
    if not _differences(before.run, after.run):
        if before.run.config_id != after.run.config_id:
            notes.append("the configurations differ in something that the runs did not record")
        elif same_documents:
            notes.append("both runs used the same configuration, so any difference is random variation")
    return notes


_CONTENT = {
    "index": ("index", "how passages are stored"),
    "query_prefix": ("index.embedding_model", "text put before a question"),
    "prompt": ("generation.prompt", "text of the prompt"),
    "generator": ("generation.model", "file of the language model"),
    "guardrails": ("guardrails", "rules of the guardrails"),
    "routing": ("routing", "rules for choosing a model"),
    "reranker": ("retrieval.reranker", "reranking model"),
    "code": ("code", "program code that answers questions"),
}
"""Parts whose content can change although no setting does: the setting that names each of them, and a label."""


def _differences(before: Run, after: Run) -> dict[str, tuple[Any, Any]]:
    """Changed settings, and changed content where the setting itself is the same."""
    a, b = (_flatten(run.details.get("config", {})) for run in (before, after))
    different = {key: (a.get(key), b.get(key)) for key in sorted(a.keys() | b.keys()) if a.get(key) != b.get(key)}
    old, new = (run.details.get("ingredients", {}) for run in (before, after))
    for part, (setting, label) in _CONTENT.items():
        explained = any(key == setting or key.startswith(f"{setting}.") for key in different)
        if part in old and part in new and old[part] != new[part] and not explained:
            different[label] = (old[part], new[part])
    return different


def _flatten(settings: Mapping[str, Any], prefix: str = "") -> dict[str, Any]:
    flat: dict[str, Any] = {}
    for key, value in settings.items():
        flat |= _flatten(value, f"{prefix}{key}.") if isinstance(value, Mapping) else {f"{prefix}{key}": value}
    return flat


class Rule(Frozen):
    metric: str
    minimum: float
    """Below this the gate fails, whatever the baseline was."""
    tolerated_drop: float
    """How far the metric may fall below the baseline."""


class Gate(Frozen):
    """One deciding metric per kind of run. Letting ten metrics decide would raise false alarms by luck alone."""

    quality: Rule
    retrieval: Rule
    security: Rule


class Verdict(Value):
    outcome: Literal["pass", "regression", "inconclusive"]
    reason: str


def decide(comparison: Comparison, gate: Gate, tolerated_drop: float | None = None) -> Verdict:
    """Pass only if a drop larger than tolerated can be ruled out. `tolerated_drop` replaces the one of the gate.

    "No significant difference" is not enough. With few test cases almost nothing is significant, so that rule would
    let real damage through. When the interval is too wide to tell, the honest result is "inconclusive".

    The same goes for cases that had a result before and have none now. Ignoring them would reward a change that makes
    the hardest questions crash.
    """
    if comparison.after.kind == "benchmark":
        raise InvalidRequest("benchmarks have no quality gate")
    rule: Rule = getattr(gate, comparison.after.kind)
    change = next((change for change in comparison.changes if change.metric == rule.metric), None)
    if change is None:
        raise InvalidRequest(f"the runs do not contain the metric {rule.metric!r}")
    tolerated = rule.tolerated_drop if tolerated_drop is None else tolerated_drop

    moved = f"{rule.metric} went from {change.before:.1%} to {change.after:.1%}"
    low, high = change.difference.low, change.difference.high
    if change.after < rule.minimum:
        return Verdict(outcome="regression", reason=f"{moved}, below the minimum of {rule.minimum:.0%}")
    if high < 0 and change.difference.value < -tolerated:
        return Verdict(outcome="regression", reason=f"{moved}, and the drop is larger than chance explains")
    if change.lost:
        lost = f"{change.lost} cases with a result before have none now, because they ended in an error"
        return Verdict(outcome="inconclusive", reason=f"{moved}, but {lost}")
    if low >= -tolerated:
        return Verdict(outcome="pass", reason=f"{moved}; a drop of more than {tolerated:.0%} is ruled out")
    return Verdict(
        outcome="inconclusive",
        reason=f"{moved}; the true change could be anywhere from {low:+.1%} to {high:+.1%}, so check the changed cases",
    )
