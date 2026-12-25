"""Turning retrieved chunks into the numbered sources a model reads."""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from lab.core.text import fence
from lab.core.types import Hit


@dataclass(frozen=True)
class Context:
    text: str
    used: tuple[Hit, ...]
    """Source n in the prompt is used[n - 1]."""
    dropped: tuple[Hit, ...]


def assemble(hits: Sequence[Hit], max_chars: int) -> Context:
    """Add whole chunks in rank order and stop at the first one that does not fit.

    Stopping, rather than skipping ahead to a smaller chunk, keeps the result easy to reason about: the model always
    saw the best n chunks, with none missing from the middle.
    """
    blocks: list[str] = []
    length = 0
    for hit in hits:
        block = _render(len(blocks) + 1, hit)
        if length + len(block) > max_chars:
            break
        blocks.append(block)
        length += len(block) + 2
    return Context("\n\n".join(blocks), tuple(hits[: len(blocks)]), tuple(hits[len(blocks) :]))


def _render(number: int, hit: Hit) -> str:
    section = f' section="{_attribute(hit.chunk.heading)}"' if hit.chunk.heading else ""
    page = f' page="{hit.chunk.page}"' if hit.chunk.page else ""
    return fence("source", hit.chunk.text, f' id="{number}" title="{_attribute(hit.document_title)}"{section}{page}')


def _attribute(value: str) -> str:
    # Titles and headings come from the uploaded file, so they are as untrusted as its body.
    return re.sub(r"\s+", " ", value).replace('"', "'").replace("<", "‹").replace(">", "›")[:200]
