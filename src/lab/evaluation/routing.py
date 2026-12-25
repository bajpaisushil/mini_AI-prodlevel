"""Was the routing any good? Answered with real results instead of opinions.

Take two finished runs over the same questions, one per model. For every question it is then known whether each model
gets it right and how long it takes. A routing policy only picks one of the two answers, so any policy can be scored
in a fraction of a second and without running a model again.

A good-looking average proves little, so four reference points stand beside it: always the small model, always the
large one, a coin that picks the small one equally often, and the best that any policy could have done.
"""

from collections.abc import Container, Sequence

from lab.core.config import ModelRegistry
from lab.core.errors import InvalidRequest
from lab.core.types import Value
from lab.evaluation import stats
from lab.evaluation.compare import require_same_dataset
from lab.evaluation.results import Result
from lab.evaluation.stats import Interval
from lab.rag.context import assemble
from lab.routing.policy import RoutingPolicy
from lab.routing.router import decide
from lab.services import Services


class Strategy(Value):
    name: str
    passed: float
    """For the coin, the average over all possible throws."""
    total: int
    mean_ms: float
    small_share: float


class RoutingReport(Value):
    small: str
    large: str
    strategies: tuple[Strategy, ...]
    decisive: int
    """Questions that exactly one of the two models answers correctly. Only here does the choice matter for quality."""
    decided_right: int
    accuracy: Interval | None
    """Share of the decisive questions sent to the model that gets them right."""
    wrongly_small: tuple[str, ...]
    """Decisive questions that the small model failed although the large one was available."""
    rules: dict[str, int]
    """How often each rule decided."""


def evaluate_runs(
    services: Services, policy: RoutingPolicy, small: str, large: str, wanted: Container[str] | None = None
) -> RoutingReport:
    """Score a policy with the latest quality runs of two pipelines, over all their questions or only `wanted`."""
    runs = [services.runs.find(name, "quality") for name in (small, large)]
    require_same_dataset(*runs)
    if runs[0].corpus_version != runs[1].corpus_version:
        raise InvalidRequest("the two runs used different documents; run the older one again")
    if runs[0].imported != runs[1].imported:
        raise InvalidRequest("one of the two runs was measured on another computer, so its times mean something else")
    small_results, large_results = (map(Result.model_validate, services.runs.results(run.id)) for run in runs)
    chosen = [result for result in small_results if wanted is None or result.case_id in wanted]
    return evaluate(policy, services.registry, chosen, list(large_results))


def evaluate(
    policy: RoutingPolicy,
    registry: ModelRegistry,
    small_results: Sequence[Result],
    large_results: Sequence[Result],
    prompt_overhead: int = 1200,
) -> RoutingReport:
    """`prompt_overhead` is the length of the instructions around the sources, for estimating waiting times."""
    small_by_id = {result.case_id: result for result in small_results if result.answer and result.answer.stats}
    pairs = [(small_by_id[r.case_id], r) for r in large_results if r.case_id in small_by_id and r.answer]
    if not pairs:
        raise InvalidRequest("the two runs have no answered question in common")
    models = {_model(small) for small, _ in pairs}, {_model(large) for _, large in pairs}
    if any(len(names) != 1 for names in models) or models[0] == models[1]:
        raise InvalidRequest("routing is evaluated with one run per model, and these runs do not fit")
    small_model, large_model = models[0].pop(), models[1].pop()

    chosen: list[Result] = []
    rules: dict[str, int] = {}
    for small, large in pairs:
        assert large.answer is not None  # noqa: S101 - filtered above
        context = assemble(large.answer.sources, 10**9)
        length = prompt_overhead + len(context.text)
        route = decide(policy, large_model, registry, large.question, large.answer.sources, length)
        chosen.append(small if route.model == small_model else large)
        rules[route.rule or "no rule"] = rules.get(route.rule or "no rule", 0) + 1

    share = sum(result is small for result, (small, _) in zip(chosen, pairs, strict=True)) / len(pairs)
    best = [small if small.grade.passed or not large.grade.passed else large for small, large in pairs]
    always_small, always_large = [small for small, _ in pairs], [large for _, large in pairs]
    coin = [(share * p(small) + (1 - share) * p(large)) for small, large in pairs for p in (_passed,)]
    coin_ms = [(share * _ms(small) + (1 - share) * _ms(large)) for small, large in pairs]
    decisive = [
        (result, small, large)
        for result, (small, large) in zip(chosen, pairs, strict=True)
        if _passed(small) != _passed(large)
    ]
    right = sum(_passed(result) for result, _, _ in decisive)
    return RoutingReport(
        small=small_model,
        large=large_model,
        strategies=(
            _strategy("always the large model", always_large, 0.0),
            _strategy("always the small model", always_small, 1.0),
            _strategy("this policy", chosen, share),
            Strategy(
                name="a coin with the same share",
                passed=sum(coin),
                total=len(pairs),
                mean_ms=sum(coin_ms) / len(pairs),
                small_share=share,
            ),
            _strategy(
                "the best possible choice",
                best,
                sum(b is s for b, (s, _) in zip(best, pairs, strict=True)) / len(pairs),
            ),
        ),
        decisive=len(decisive),
        decided_right=right,
        accuracy=stats.proportion(right, len(decisive)) if decisive else None,
        wrongly_small=tuple(small.case_id for result, small, large in decisive if result is small and _passed(large)),
        rules=rules,
    )


def _strategy(name: str, results: Sequence[Result], share: float) -> Strategy:
    return Strategy(
        name=name,
        passed=sum(_passed(result) for result in results),
        total=len(results),
        mean_ms=sum(_ms(result) for result in results) / len(results),
        small_share=share,
    )


def _passed(result: Result) -> bool:
    return result.grade.passed is True


def _ms(result: Result) -> float:
    return result.answer.stats.total_ms if result.answer and result.answer.stats else 0.0


def _model(result: Result) -> str:
    assert result.answer is not None  # noqa: S101 - callers filter
    return result.answer.stats.model if result.answer.stats else ""
