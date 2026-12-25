"""Every expected value here can be checked on paper. A metric that is wrong by a little is worse than none."""

import math

import pytest

from lab.core.types import Chunk
from lab.evaluation.datasets import Span
from lab.evaluation.retrieval_metrics import hit_at, ndcg_at, precision_at, recall_at, reciprocal_rank, shown


def chunk(start: int, end: int, document: str = "d") -> Chunk:
    return Chunk(id=f"{document}:{start}", document_id=document, ordinal=0, start=start, end=end, text="")


def fact(*places: tuple[int, int]) -> tuple[Span, ...]:
    return tuple(Span(document_id="d", start=start, end=end) for start, end in places)


A, B = fact((100, 140)), fact((500, 540))
HAS_A, HAS_B, HAS_BOTH, NOTHING = chunk(0, 200), chunk(450, 600), chunk(90, 560), chunk(700, 900)


@pytest.mark.parametrize(
    ("where", "expected"),
    [
        (chunk(100, 140), True),
        (chunk(0, 120), True),  # exactly half of the quote
        (chunk(0, 119), False),
        (chunk(120, 300), True),
        (chunk(100, 140, document="other"), False),
    ],
)
def test_a_chunk_shows_a_fact_if_it_holds_half_of_the_quote(where, expected):
    assert bool(shown(where, [A])) is expected


def test_a_fact_stated_in_two_places_needs_only_one_of_them():
    assert shown(HAS_B, [fact((100, 140), (500, 540))]) == {0}


def test_perfect_ranking():
    ranking = [HAS_BOTH, NOTHING, NOTHING]
    assert recall_at(1, ranking, [A, B]) == 1
    assert ndcg_at(5, ranking, [A, B], [HAS_A, HAS_B, HAS_BOTH]) == 1
    assert precision_at(5, ranking, [A, B]) == pytest.approx(1 / 5)


def test_a_useful_result_in_second_place():
    ranking = [NOTHING, HAS_A, HAS_B]
    assert hit_at(1, ranking, [A, B]) == 0 and hit_at(2, ranking, [A, B]) == 1
    assert recall_at(2, ranking, [A, B]) == 0.5
    assert reciprocal_rank(ranking, [A, B]) == 0.5
    assert precision_at(3, ranking, [A, B]) == pytest.approx(2 / 3)
    # Gain 1 at position 2 and at position 3. The best order would have had both in one chunk at position 1.
    gain = 1 / math.log2(3) + 1 / math.log2(4)
    assert ndcg_at(5, ranking, [A, B], [HAS_A, HAS_B, HAS_BOTH]) == pytest.approx(gain / 2)
    # Without that chunk, the best possible order is A then B.
    assert ndcg_at(5, ranking, [A, B], [HAS_A, HAS_B]) == pytest.approx(gain / (1 + 1 / math.log2(3)))


def test_overlapping_chunks_do_not_inflate_anything():
    """Three chunks that all show the same fact are one useful result and two repeats."""
    ranking = [chunk(80, 200), chunk(90, 210), chunk(100, 220)]
    assert precision_at(3, ranking, [A]) == pytest.approx(1 / 3)
    assert ndcg_at(3, ranking, [A], ranking) == 1
    assert recall_at(3, ranking, [A]) == 1


def test_nothing_found():
    for metric in (precision_at, recall_at, hit_at):
        assert metric(5, [NOTHING], [A]) == 0 == metric(5, [], [A])
    assert reciprocal_rank([NOTHING], [A]) == 0 == ndcg_at(5, [NOTHING], [A], [HAS_A])
