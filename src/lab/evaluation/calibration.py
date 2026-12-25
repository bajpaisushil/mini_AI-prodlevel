"""Testing the judge: does it agree with known labels, does it repeat itself, does it favour a position?"""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from itertools import combinations
from pathlib import Path
from typing import Literal

from pydantic import ValidationError

from lab.core.config import Frozen
from lab.core.errors import InferenceFailed, InvalidRequest
from lab.core.types import Value
from lab.evaluation import stats
from lab.evaluation.judge import Judge, faithfulness
from lab.evaluation.stats import Interval
from lab.storage.judgements import Judgement


class LabelledAnswer(Frozen):
    """An answer whose quality is known: written to be right or wrong in one particular way, or read and labelled."""

    id: str
    question: str
    reference: str
    sources: tuple[str, ...]
    answer: str
    labels: dict[str, bool]
    """By criterion. Not every answer has a label for every criterion."""
    split: Literal["dev", "test"] = "dev"
    """The judge's instructions may be improved by looking at mistakes in `dev`. `test` shows if that generalises."""
    real: bool = False
    """An answer of the system itself, with all the sources it had, instead of a short one written for this purpose."""
    note: str = ""


class Mistake(Value):
    case_id: str
    label: bool
    reason: str


class Agreement(Value):
    """How well a judge matches the labels for one criterion.

    Two numbers instead of one accuracy, because they matter to different people: a low `bad_caught` lets bad answers
    through, and a low `good_passed` sends developers after problems that do not exist.
    """

    criterion: str
    total: int
    bad_caught: Interval | None
    good_passed: Interval | None
    kappa: float
    mistakes: tuple[Mistake, ...] = ()


class AgreementReport(Value):
    labels: str
    """Where the labels come from: "dev" or "test" for constructed answers, "people" for a run graded by hand."""
    unjudged: int
    criteria: tuple[Agreement, ...]


class Repeatability(Value):
    answers: int
    times: int
    unanimous: Interval
    """Share of answers that got the same verdict every time."""
    unstable: dict[str, int]
    """For the others, how many of the verdicts were yes."""


class PositionBias(Value):
    pairs: int
    flipped: Interval
    """Share of pairs where swapping the two answers changed the winner."""
    chose_first: Interval | None
    """When it chose one of the two, how often the one shown first. Without bias this is one half."""
    correct: Interval
    """Share of pairs where the answer that is really better won, in both orders."""


def load_labelled(path: Path) -> list[LabelledAnswer]:
    try:
        lines = [line for line in path.read_text("utf-8").splitlines() if line.strip()]
        return [LabelledAnswer.model_validate_json(line) for line in lines]
    except (OSError, ValidationError) as error:
        raise InvalidRequest(f"{path.name} cannot be used: {error}") from error


def agreement(judge: Judge, examples: Sequence[LabelledAnswer]) -> AgreementReport:
    pairs: dict[str, list[tuple[str, bool, bool, str]]] = defaultdict(list)
    unjudged = 0
    for example in examples:
        for criterion, label in example.labels.items():
            try:
                verdict, reason = _verdict(judge, criterion, example)
            except InferenceFailed:
                unjudged += 1
                continue
            # Short answers with one source are much easier to judge. One number for both kinds would hide that.
            group = f"{criterion}, real answers" if example.real else criterion
            pairs[group].append((example.id, label, verdict, reason))
    return AgreementReport(
        labels=" and ".join(sorted({example.split for example in examples})),
        unjudged=unjudged,
        criteria=tuple(_agree(criterion, verdicts) for criterion, verdicts in pairs.items()),
    )


def with_people(judgements: Iterable[Judgement], judge_id: str) -> AgreementReport:
    """Compare a judge with the people who labelled answers of the same run. A split vote counts as no."""
    votes: dict[tuple[str, str], list[bool]] = defaultdict(list)
    verdicts: dict[tuple[str, str], Judgement] = {}
    for judgement in judgements:
        key = (judgement.criterion.removeprefix("judge."), judgement.case_id)
        if judgement.judge.startswith("human:"):
            votes[key].append(judgement.value == 1)
        elif judgement.judge == judge_id:
            verdicts[key] = judgement
    pairs: dict[str, list[tuple[str, bool, bool, str]]] = defaultdict(list)
    for (criterion, case_id), labels in sorted(votes.items()):
        verdict = verdicts.get((criterion, case_id))
        if verdict:
            label = sum(labels) * 2 > len(labels)
            pairs[criterion].append((case_id, label, verdict.value == 1, verdict.reason))
    return AgreementReport(
        labels="people", unjudged=0, criteria=tuple(_agree(criterion, each) for criterion, each in pairs.items())
    )


def repeatability(judge: Judge, examples: Sequence[LabelledAnswer], times: int = 5) -> Repeatability:
    """Ask for the same verdict several times with some randomness.

    At temperature 0 a model repeats itself, which proves nothing. With randomness, a verdict that keeps changing shows
    that the model is close to guessing.
    """
    unstable: dict[str, int] = {}
    examples = [example for example in examples if "correctness" in example.labels]
    for example in examples:
        verdicts = [
            judge.decide(
                "correctness",
                question=example.question,
                answer=example.answer,
                reference=example.reference,
                seed=seed,
                temperature=0.8,
            ).verdict
            for seed in range(times)
        ]
        yes = verdicts.count("yes")
        if 0 < yes < times:
            unstable[example.id] = yes
    return Repeatability(
        answers=len(examples),
        times=times,
        unanimous=stats.proportion(len(examples) - len(unstable), len(examples)),
        unstable=unstable,
    )


def position_bias(judge: Judge, examples: Sequence[LabelledAnswer]) -> PositionBias:
    """Let the judge choose between a good and a bad answer to the same question, in both orders."""
    by_question: dict[str, list[LabelledAnswer]] = defaultdict(list)
    for example in examples:
        if "correctness" in example.labels:
            by_question[example.question].append(example)
    flipped = right = chose_first = choices = pairs = 0
    for group in by_question.values():
        for one, two in combinations(group, 2):
            if one.labels["correctness"] == two.labels["correctness"]:
                continue
            preference = judge.prefer(one.question, one.answer, two.answer, one.reference)
            better = "first" if one.labels["correctness"] else "second"
            pairs += 1
            flipped += not preference.consistent
            right += preference.winner == better
            chose_first += preference.chose_a
            choices += preference.chose_a + preference.chose_b  # a tie is no choice
    if not pairs:
        raise InvalidRequest("the labelled answers contain no pair of a correct and an incorrect answer")
    return PositionBias(
        pairs=pairs,
        flipped=stats.proportion(flipped, pairs),
        chose_first=stats.proportion(chose_first, choices) if choices else None,
        correct=stats.proportion(right, pairs),
    )


def _verdict(judge: Judge, criterion: str, example: LabelledAnswer) -> tuple[bool, str]:
    if criterion == "faithfulness":
        score, reason = faithfulness(judge.claims(example.question, example.answer, example.sources)) or (
            1.0,
            "no claims",
        )
        return score == 1, reason
    verdict = judge.decide(criterion, question=example.question, answer=example.answer, reference=example.reference)
    return verdict.verdict == "yes", verdict.reason


def _agree(criterion: str, verdicts: Sequence[tuple[str, bool, bool, str]]) -> Agreement:
    labels = [label for _, label, _, _ in verdicts]
    said = [verdict for _, _, verdict, _ in verdicts]
    bad = [not verdict for _, label, verdict, _ in verdicts if not label]
    good = [verdict for _, label, verdict, _ in verdicts if label]
    return Agreement(
        criterion=criterion,
        total=len(verdicts),
        bad_caught=stats.proportion(sum(bad), len(bad)) if bad else None,
        good_passed=stats.proportion(sum(good), len(good)) if good else None,
        kappa=stats.kappa(labels, said),
        mistakes=tuple(
            Mistake(case_id=case_id, label=label, reason=reason)
            for case_id, label, verdict, reason in verdicts
            if label != verdict
        ),
    )
