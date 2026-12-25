"""Did the search find the evidence, and how high did it rank?

Everything here rests on one definition: a chunk *shows* a fact if it contains at least half of one of the quotes that
prove it. Half, because a chunk boundary can cut through a quote, and then the larger part should still count.

Neighbouring chunks overlap, so two of them can show the same fact. Counting it twice would reward redundant results,
so every metric credits a fact only once.
"""

import math
from collections.abc import Sequence

from lab.core.types import Chunk
from lab.evaluation.datasets import Fact

_SHARE_OF_QUOTE = 0.5


def shown(chunk: Chunk, facts: Sequence[Fact]) -> frozenset[int]:
    """The positions in `facts` of everything this chunk shows."""

    def shows(fact: Fact) -> bool:
        return any(
            span.document_id == chunk.document_id
            and min(chunk.end, span.end) - max(chunk.start, span.start) >= _SHARE_OF_QUOTE * (span.end - span.start)
            for span in fact
        )

    return frozenset(number for number, fact in enumerate(facts) if shows(fact))


def precision_at(k: int, ranking: Sequence[Chunk], facts: Sequence[Fact]) -> float:
    """Share of the top k results that show a needed fact for the first time.

    Repeats count as misses. Otherwise a larger chunk overlap, which only duplicates text, would look like a better
    search. With one needed fact and k = 5 the best possible value is 0.2, so use it to compare, not as a grade.
    """
    useful = 0
    seen: frozenset[int] = frozenset()
    for chunk in ranking[:k]:
        now = shown(chunk, facts)
        useful += bool(now - seen)
        seen |= now
    return useful / k


def recall_at(k: int, ranking: Sequence[Chunk], facts: Sequence[Fact]) -> float:
    """Share of the needed facts that appear in the top k. A model cannot use what is missing here."""
    found = frozenset[int]().union(*(shown(chunk, facts) for chunk in ranking[:k]))
    return len(found) / len(facts)


def hit_at(k: int, ranking: Sequence[Chunk], facts: Sequence[Fact]) -> float:
    """1 if the top k shows at least one needed fact, otherwise 0."""
    return float(any(shown(chunk, facts) for chunk in ranking[:k]))


def reciprocal_rank(ranking: Sequence[Chunk], facts: Sequence[Fact]) -> float:
    """1 / position of the first useful result. Its mean over all questions is called MRR."""
    for position, chunk in enumerate(ranking, start=1):
        if shown(chunk, facts):
            return 1 / position
    return 0.0


def ndcg_at(k: int, ranking: Sequence[Chunk], facts: Sequence[Fact], every_chunk: Sequence[Chunk]) -> float:
    """How close the order is to the best possible one, where 1 means perfect.

    A fact found at position p is worth 1 / log2(p + 1): full value in first place, 0.63 in second, 0.39 in fifth.
    Dividing by the value of an ideal ranking makes questions with one and with three facts comparable.
    """
    ideal = _discounted_gain(_ideal_ranking(k, facts, every_chunk), facts)
    return _discounted_gain(ranking[:k], facts) / ideal if ideal else 0.0


def _discounted_gain(ranking: Sequence[Chunk], facts: Sequence[Fact]) -> float:
    seen: frozenset[int] = frozenset()
    total = 0.0
    for position, chunk in enumerate(ranking, start=1):
        now = shown(chunk, facts)
        total += len(now - seen) / math.log2(position + 1)
        seen |= now
    return total


def _ideal_ranking(k: int, facts: Sequence[Fact], every_chunk: Sequence[Chunk]) -> list[Chunk]:
    """Always pick the chunk that adds the most facts not seen yet."""
    useful = [(chunk, facts_shown) for chunk in every_chunk if (facts_shown := shown(chunk, facts))]
    ranking: list[Chunk] = []
    seen: frozenset[int] = frozenset()
    while useful and len(ranking) < k:
        chunk, best = max(useful, key=lambda entry: len(entry[1] - seen))
        if not best - seen:
            break
        ranking.append(chunk)
        seen |= best
    return ranking
