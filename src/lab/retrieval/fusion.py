"""Combining rankings from different searches."""

from collections import defaultdict
from collections.abc import Sequence


def reciprocal_rank_fusion(rankings: Sequence[Sequence[str]], k: int = 60) -> list[tuple[str, float]]:
    """Merge rankings by position: each list gives an item 1 / (k + rank) points.

    Cosine similarities and BM25 scores live on unrelated scales, and any formula that adds them needs weights tuned to
    one corpus. Ranks are always comparable. A larger k flattens the gap between first and tenth place, so agreement
    between the lists counts for more than one list's favourite. The value 60 comes from the original paper (Cormack,
    Clarke and Buettcher, 2009).
    """
    scores: defaultdict[str, float] = defaultdict(float)
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            scores[item] += 1 / (k + rank)
    # Break ties by id, so that equal scores do not make results differ between runs.
    return sorted(scores.items(), key=lambda entry: (-entry[1], entry[0]))
