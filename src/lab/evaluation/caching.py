"""How similar must two questions be before one answer fits both?

A semantic cache answers a new question with the stored answer to a similar one. If the threshold is too low, people
get the answer to somebody else's question, fluent and wrong. This experiment measures that risk with pairs of
questions: some ask the same in other words, some differ in one detail that changes the answer.
"""

from collections.abc import Sequence
from pathlib import Path

from pydantic import ValidationError

from lab.core.config import Frozen
from lab.core.errors import InvalidRequest
from lab.core.types import Value
from lab.providers.base import Embedder


class QuestionPair(Frozen):
    a: str
    b: str
    same_answer: bool


class Threshold(Value):
    similarity: float
    reused: int
    """Pairs with the same answer that this threshold recognises."""
    wrong: int
    """Pairs with different answers that it treats as the same."""


class CacheReport(Value):
    embedding_model: str
    same: int
    different: int
    thresholds: tuple[Threshold, ...]
    most_similar_but_different: tuple[tuple[float, str, str], ...]


def load_pairs(path: Path) -> list[QuestionPair]:
    try:
        return [QuestionPair.model_validate_json(line) for line in path.read_text("utf-8").splitlines() if line.strip()]
    except (OSError, ValidationError) as error:
        raise InvalidRequest(f"{path.name} cannot be used: {error}") from error


def evaluate(embedder: Embedder, pairs: Sequence[QuestionPair]) -> CacheReport:
    scored = [(float(embedder.embed_query(pair.a) @ embedder.embed_query(pair.b)), pair) for pair in pairs]
    steps = [0.80, 0.85, 0.90, 0.92, 0.94, 0.95, 0.96, 0.97, 0.98, 0.99]
    different = sorted(((s, p.a, p.b) for s, p in scored if not p.same_answer), reverse=True)
    return CacheReport(
        embedding_model=embedder.name,
        same=sum(pair.same_answer for pair in pairs),
        different=len(different),
        thresholds=tuple(
            Threshold(
                similarity=step,
                reused=sum(similarity >= step and pair.same_answer for similarity, pair in scored),
                wrong=sum(similarity >= step and not pair.same_answer for similarity, pair in scored),
            )
            for step in steps
        ),
        most_similar_but_different=tuple(different[:5]),
    )
