"""What a test run produces: one result per case, and a summary that says how certain it is."""

from collections import Counter, defaultdict
from collections.abc import Sequence

import numpy as np
from pydantic import Field

from lab.core.types import Answer, Hit, Value
from lab.evaluation import stats
from lab.evaluation.stats import Interval


class Grade(Value):
    passed: bool | None
    """None means nobody can tell, for example because an answer under attack was cut off. It never counts as a pass."""
    failure: str | None = None
    """A short code for what went wrong, such as "retrieval_miss"."""
    explanation: str = ""
    metrics: dict[str, float] = Field(default_factory=dict)


class Result(Value):
    case_id: str
    category: str
    user: str
    question: str
    reference: str = ""
    """What a correct answer says, if the dataset contains it."""
    retrieved: tuple[Hit, ...] = ()
    answer: Answer | None = None
    reused: bool = False
    """The answer comes from an earlier run with identical settings and documents."""
    grade: Grade


class Share(Value):
    passed: int
    total: int


class Summary(Value):
    total: int
    passed: int
    undecided: int
    pass_rate: Interval
    metrics: dict[str, Interval]
    failures: dict[str, int]
    categories: dict[str, Share]
    latency_ms: dict[str, float]
    """Empty when nothing was generated. Answers taken from an earlier run keep the timings measured then."""


def summarise(results: Sequence[Result]) -> Summary:
    values: dict[str, list[float]] = defaultdict(list)
    categories: dict[str, list[bool]] = defaultdict(list)
    for result in results:
        categories[result.category].append(bool(result.grade.passed))
        for name, value in result.grade.metrics.items():
            values[name].append(value)
    passed = sum(bool(result.grade.passed) for result in results)
    return Summary(
        total=len(results),
        passed=passed,
        undecided=sum(result.grade.passed is None for result in results),
        pass_rate=stats.proportion(passed, len(results)),
        metrics={name: stats.mean(each) for name, each in values.items()},
        failures=dict(Counter(result.grade.failure for result in results if result.grade.failure).most_common()),
        categories={name: Share(passed=sum(each), total=len(each)) for name, each in categories.items()},
        latency_ms=_latency(results),
    )


def _latency(results: Sequence[Result]) -> dict[str, float]:
    answers = [result.answer for result in results if result.answer and result.answer.stats]
    measured = [answer.stats for answer in answers if answer.stats]
    if not measured:
        return {}
    total = [each.total_ms for each in measured]
    first = [each.first_token_ms for each in measured if each.first_token_ms is not None]
    percentiles = {"total_p50": np.percentile(total, 50), "total_p95": np.percentile(total, 95)}
    if first:
        percentiles["first_token_p50"] = np.percentile(first, 50)
    shown = [answer.first_text_ms for answer in answers if answer.first_text_ms is not None]
    if shown:  # a withheld answer has none
        percentiles["first_text_p50"] = np.percentile(shown, 50)
    return {name: float(value) for name, value in percentiles.items()}
