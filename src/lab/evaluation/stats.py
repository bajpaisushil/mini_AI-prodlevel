"""How much of a difference is real?

With 60 test cases, a pass rate moves by several points through luck alone. Every number in a report therefore comes
with an interval, and two runs are compared case by case instead of average against average.
"""

import math
from collections.abc import Sequence

import numpy as np

from lab.core.types import Value

_RESAMPLES = 10_000
_Z = 1.959964  # 95 % of a normal distribution lie within this many standard deviations


class Interval(Value):
    """A measured value with the range that plausibly contains the true one."""

    value: float
    low: float
    high: float


def mean(values: Sequence[float]) -> Interval:
    """The mean with a 95 % interval.

    If every value is 0 or 1, the mean is a share and gets a share's interval. The bootstrap would fail there: however
    often one draws from twelve successes, the result is always twelve successes, as if that proved perfection.
    """
    if values and set(values) <= {0, 1}:
        return proportion(int(sum(values)), len(values))
    return _bootstrap(values)


def paired_difference(before: Sequence[float], after: Sequence[float]) -> Interval:
    """Mean change per case, with a 95 % interval. If the interval excludes 0, the change is unlikely to be luck.

    Pairing matters. Some questions are simply harder than others, and comparing each question with itself removes that
    variation, so much smaller changes become visible than when comparing two separate averages.

    Between two versions of a pipeline most results stay the same, and that is where the bootstrap fails: if none of
    five cases changed, it reports 0 to 0, as if five cases could prove that nothing got worse. So this calculates as if
    there were two more cases, one that got entirely better and one that got entirely worse. That is the interval of
    Bonett and Price (2012) for pairs of pass and fail, applied to every metric between 0 and 1.
    """
    if len(before) != len(after):
        raise ValueError("a paired comparison needs the same cases on both sides")
    if not before:
        raise ValueError("no cases")
    changes = [b - a for a, b in zip(before, after, strict=True)]
    n = len(changes) + 2
    centre = sum(changes) / n
    variance = (sum(change**2 for change in changes) + 2) / n - centre**2
    margin = _Z * math.sqrt(variance / n)
    return Interval(value=sum(changes) / len(changes), low=max(-1.0, centre - margin), high=min(1.0, centre + margin))


def proportion(successes: int, total: int) -> Interval:
    """A share with its 95 % Wilson interval.

    The textbook formula p ± 1.96 * sqrt(p(1-p)/n) gives an interval of zero width at 100 %, as if 10 out of 10 proved
    perfection. Wilson's version says 72 % to 100 % instead.
    """
    if total == 0:
        raise ValueError("no cases")
    p = successes / total
    centre = (p + _Z**2 / (2 * total)) / (1 + _Z**2 / total)
    margin = _Z / (1 + _Z**2 / total) * math.sqrt(p * (1 - p) / total + _Z**2 / (4 * total**2))
    return Interval(value=p, low=max(0.0, centre - margin), high=min(1.0, centre + margin))


def kappa(first: Sequence[bool], second: Sequence[bool]) -> float:
    """Cohen's kappa: agreement beyond what chance would produce. 1 is perfect, 0 is no better than guessing.

    Plain agreement misleads when one answer is common. If 90 % of all answers are good, a judge that always says
    "good" agrees with a person 90 % of the time and is still useless. Its kappa is 0.
    """
    if len(first) != len(second) or not first:
        raise ValueError("kappa needs two verdicts for each case")
    observed = sum(a == b for a, b in zip(first, second, strict=True)) / len(first)
    p, q = sum(first) / len(first), sum(second) / len(second)
    by_chance = p * q + (1 - p) * (1 - q)
    return 1.0 if by_chance == 1 else (observed - by_chance) / (1 - by_chance)


def mcnemar(broken: int, fixed: int) -> float:
    """The exact McNemar test for two pass/fail runs over the same cases.

    Cases with the same result in both runs say nothing about which run is better. Among the others, if the runs were
    equally good, each case would be as likely to be fixed as broken, like a coin toss. The result is the probability
    of a split at least this uneven.
    """
    changed = broken + fixed
    if changed == 0:
        return 1.0
    tail = sum(math.comb(changed, i) for i in range(min(broken, fixed) + 1)) / 2**changed
    return min(1.0, 2 * tail)


def _bootstrap(values: Sequence[float]) -> Interval:
    """Had we happened to pick other questions of the same kind, how different could the mean be?

    The bootstrap imitates that by drawing new sets of the same size from the questions we have, again and again.
    """
    data = np.asarray(values, dtype=float)
    low, high = np.percentile(_resampled_means(data), [2.5, 97.5])
    return Interval(value=float(data.mean()), low=float(low), high=float(high))


def _resampled_means(data: np.ndarray) -> np.ndarray:
    if data.size == 0:
        raise ValueError("no cases")
    # A fixed seed: the same results must always give the same report.
    picks = np.random.default_rng(0).integers(0, data.size, size=(_RESAMPLES, data.size))
    means: np.ndarray = data[picks].mean(axis=1)
    return means
