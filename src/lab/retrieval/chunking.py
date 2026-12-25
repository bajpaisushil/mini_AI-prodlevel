"""Splitting a document into passages.

A chunk should be small enough that its embedding means one thing, and large enough to be understood on its own. The
approach: never cross a Markdown heading or the end of a PDF page, break only between sentences or lines, and repeat a
little text between neighbours so that a fact sitting on a boundary is whole in at least one of them.

Guarantees, each checked against random input in tests/unit/test_chunking.py:

* a passage is exactly `text[start:end]`
* no passage is longer than `max_chars`
* every visible character is in at least one passage
* no passage is contained in another
* a passage of a PDF lies on one page, so a citation can name it
"""

import re
from bisect import bisect_right
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from itertools import pairwise

from lab.core.config import ChunkingConfig
from lab.core.types import MediaType

# Part of every index id. Increase it whenever this file cuts the same text differently, so that old indexes are rebuilt
# instead of being mixed with new ones. Documents are stored after parsing, so changes there only affect new uploads.
TEXT_VERSION = 1

_BREAK = re.compile(r"\n+|(?<=[.!?])[ \t]+")
# Without a pattern for the end of the line. Together with this one it would take cubic time for many spaces.
_HEADING = re.compile(r"(#{1,6})[ \t]+(\S.*)")
_MAX_HEADING = 200
"""Headings are repeated in front of every passage below them, so a huge one would multiply the text."""
_FENCE = re.compile(r" {0,3}(`{3,}+(?!.*`)|~{3,})")  # "```code```" on one line opens nothing


@dataclass(frozen=True)
class Passage:
    start: int
    end: int
    heading: str = ""
    page: int | None = None


def split(text: str, config: ChunkingConfig, media_type: MediaType, page_starts: Sequence[int] = ()) -> list[Passage]:
    return [
        Passage(start, end, heading, bisect_right(page_starts, start) or None)
        for section_start, section_end, heading in _sections(text, media_type, page_starts)
        for start, end in _pack(list(_units(text, section_start, section_end, config.max_chars)), config)
    ]


def _sections(text: str, media_type: MediaType, page_starts: Sequence[int]) -> Iterator[tuple[int, int, str]]:
    """Yield (start, end, heading path), such as (0, 420, "Refund policy > Exceptions")."""
    if page_starts:
        for page_start, page_end in pairwise([*page_starts, len(text)]):
            yield page_start, page_end, ""
        return
    if media_type != "markdown":
        yield 0, len(text), ""
        return
    path: list[tuple[int, str]] = []
    start = offset = 0
    has_body = False
    fence: str | None = None
    for line in text.splitlines(keepends=True):
        marker = _FENCE.match(line)
        if marker and fence is None:
            fence = marker[1]
        elif marker and fence and marker[1].startswith(fence):
            fence = None
        # A "# comment" inside a code block is not a heading.
        heading = _HEADING.match(line.rstrip()) if fence is None else None
        if heading:
            # A heading directly followed by a sub-heading has no body. Keep both together instead of emitting a
            # passage that contains nothing but a title.
            if has_body:
                yield start, offset, _join(path)
                start, has_body = offset, False
            level = len(heading[1])
            title = heading[2].rstrip("#").rstrip() or heading[2]
            path = [entry for entry in path if entry[0] < level] + [(level, title[:_MAX_HEADING])]
        elif line.strip():
            has_body = True
        offset += len(line)
    yield start, len(text), _join(path)


def _join(path: list[tuple[int, str]]) -> str:
    return " > ".join(title for _, title in path)


def _units(text: str, start: int, end: int, limit: int) -> Iterator[tuple[int, int]]:
    """Yield the smallest pieces worth keeping whole: sentences and lines, without surrounding whitespace."""
    for cut in [match.end() for match in _BREAK.finditer(text, start, end)] + [end]:
        piece_start, piece_end = _trim(text, start, cut)
        while piece_end - piece_start > limit:  # one enormous line, such as minified data
            space = text.rfind(" ", piece_start + limit // 2, piece_start + limit)
            split_at = space if space != -1 else piece_start + limit
            yield _trim(text, piece_start, split_at)
            piece_start = _trim(text, split_at, piece_end)[0]
        if piece_start < piece_end:
            yield piece_start, piece_end
        start = cut


def _pack(units: list[tuple[int, int]], config: ChunkingConfig) -> Iterator[tuple[int, int]]:
    """Fill each passage with as many whole units as fit, then step back a little for the overlap."""
    first = 0
    while first < len(units):
        last = first
        while last + 1 < len(units) and units[last + 1][1] - units[first][0] <= config.max_chars:
            last += 1
        yield units[first][0], units[last][1]
        if last + 1 == len(units):
            return
        following = last + 1
        while (
            following - 1 > first
            and units[last][1] - units[following - 1][0] <= config.overlap_chars
            # Overlap must leave room for the next unit. Otherwise the next passage would only repeat this one's end.
            and units[last + 1][1] - units[following - 1][0] <= config.max_chars
        ):
            following -= 1
        first = following


def _trim(text: str, start: int, end: int) -> tuple[int, int]:
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return start, end
