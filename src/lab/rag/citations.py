"""Reading the [n] citations out of an answer."""

import re
from collections.abc import Sequence

from lab.core.types import Citation, Hit

_CITATION = re.compile(r"\[(\d{1,3}(?:\s*,\s*\d{1,3})*)\]")


def extract(answer: str, sources: Sequence[Hit]) -> tuple[tuple[Citation, ...], tuple[int, ...]]:
    """Return the valid citations, in order of first use, and any numbers that match no source.

    This proves only that a cited source exists. Whether that source supports the sentence is a separate and harder
    question, which the evaluation module deals with.
    """
    cited = numbers(answer)
    valid = tuple(_citation(n, sources[n - 1]) for n in cited if 1 <= n <= len(sources))
    invalid = tuple(n for n in cited if not 1 <= n <= len(sources))
    return valid, invalid


def numbers(text: str) -> list[int]:
    """All cited numbers, in order of first use."""
    return list(dict.fromkeys(int(n) for group in _CITATION.findall(text) for n in group.split(",")))


def strip(answer: str) -> str:
    """The answer without its [n] marks, for readers that do not see the numbered sources."""
    return re.sub(rf"\s*{_CITATION.pattern}", "", answer).strip()


def _citation(number: int, hit: Hit) -> Citation:
    return Citation(
        number=number,
        chunk_id=hit.chunk.id,
        document_id=hit.chunk.document_id,
        document_title=hit.document_title,
        heading=hit.chunk.heading,
        page=hit.chunk.page,
        start=hit.chunk.start,
        end=hit.chunk.end,
    )
