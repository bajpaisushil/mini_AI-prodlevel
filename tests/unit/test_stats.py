import random

import pytest
from hypothesis import given
from hypothesis import strategies as st

from lab.evaluation import stats


def test_wilson_interval_matches_published_values():
    # 10 of 10 is not proof of perfection, and 0 of 10 is not proof of failure.
    perfect = stats.proportion(10, 10)
    assert perfect.value == 1 == pytest.approx(perfect.high) and perfect.low == pytest.approx(0.7225, abs=1e-4)
    assert stats.proportion(0, 10).high == pytest.approx(0.2775, abs=1e-4)
    # The worked example of Newcombe (1998): 81 of 263.
    example = stats.proportion(81, 263)
    assert (example.low, example.high) == (pytest.approx(0.2553, abs=1e-4), pytest.approx(0.3662, abs=1e-4))


def test_mcnemar_counts_only_changed_cases():
    assert stats.mcnemar(0, 0) == 1
    assert stats.mcnemar(5, 5) == 1
    # Ten coin tosses, nine or more the same way: 2 * (1 + 10) / 1024.
    assert stats.mcnemar(9, 1) == pytest.approx(22 / 1024) == stats.mcnemar(1, 9)


def test_pairing_reveals_a_small_but_steady_change():
    """The questions differ a lot in difficulty, yet every single one gets slightly better."""
    before = [0.1, 0.3, 0.5, 0.7, 0.9] * 20
    after = [value + 0.05 for value in before]
    difference = stats.paired_difference(before, after)
    assert difference.low > 0
    assert difference.value == pytest.approx(0.05)
    # The two averages on their own overlap widely.
    assert stats.mean(before).high > stats.mean(after).low


def test_the_same_results_always_give_the_same_report():
    assert stats.mean([0, 1, 1, 0, 1]) == stats.mean([0, 1, 1, 0, 1])


@given(st.lists(st.floats(0, 1), min_size=1, max_size=30))
def test_an_interval_contains_its_own_mean(values):
    interval = stats.mean(values)
    assert interval.low - 1e-9 <= interval.value <= interval.high + 1e-9


def test_unequal_or_missing_cases_are_an_error():
    with pytest.raises(ValueError, match="same cases"):
        stats.paired_difference([1], [1, 2])
    with pytest.raises(ValueError, match="no cases"):
        stats.mean([])
    with pytest.raises(ValueError, match="no cases"):
        stats.paired_difference([], [])


def test_twelve_out_of_twelve_does_not_prove_perfection():
    assert stats.mean([1.0] * 12).low == pytest.approx(0.757, abs=1e-3)
    assert stats.mean([0.0, 1.0]) == stats.proportion(1, 2)


def test_one_improved_case_is_not_a_certain_improvement():
    """A difference is not a share, even if it only contains zeros and ones."""
    interval = stats.paired_difference([0.0] * 50, [1.0] + [0.0] * 49)
    assert interval.low < 0 < interval.high


@pytest.mark.parametrize(("cases", "margin"), [(5, 0.396), (39, 0.068), (85, 0.032), (100, 0.027)])
def test_no_changed_result_is_no_proof_that_nothing_got_worse(cases, margin):
    """The margins are quoted in config/gate.yaml."""
    interval = stats.paired_difference([1.0] * cases, [1.0] * cases)
    assert (interval.value, interval.low, interval.high) == (0, pytest.approx(-margin, abs=1e-3), -interval.low)


@pytest.mark.parametrize(("cases", "broken"), [(39, 0.02), (39, 0.10), (100, 0.04)])
def test_nineteen_of_twenty_intervals_contain_the_true_change(cases, broken):
    """Simulated runs in which every case breaks with a known probability. The bootstrap reached 55 % in the first."""
    chance = random.Random(0)  # noqa: S311
    contained = 0
    for _ in range(1000):
        after = [float(chance.random() >= broken) for _ in range(cases)]
        interval = stats.paired_difference([1.0] * cases, after)
        contained += interval.low <= -broken <= interval.high
    assert contained >= 950


@given(st.lists(st.tuples(st.floats(0, 1), st.floats(0, 1)), min_size=1, max_size=30))
def test_the_interval_of_a_difference_contains_the_measured_one(pairs):
    interval = stats.paired_difference(*zip(*pairs, strict=True))
    assert interval.low - 1e-9 <= interval.value <= interval.high + 1e-9
