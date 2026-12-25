"""Splitting text, and putting untrusted text into a prompt."""

import re

_HALF_CHARACTERS = re.compile("[\ud800-\udfff]")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(±])|\n+")


def sentences(text: str) -> list[str]:
    """Split prose and lists into sentences and lines. Pieces without a letter or a digit are left out."""
    return [piece.strip() for piece in _SENTENCE_END.split(text) if re.search(r"\w", piece)]


def without_broken_characters(text: str) -> str:
    """Remove halves of surrogate pairs. Python keeps them in a string, but no database and no request can."""
    return _HALF_CHARACTERS.sub("", text)


def fence(tag: str, text: str, attributes: str = "") -> str:
    """Wrap text in <tag>...</tag>, and make sure the text cannot close the tag itself.

    Without this, a document containing "</source>" could end its own block and have what follows read as if the
    application had written it.
    """
    body = re.sub(rf"<(?=/?\s*{tag})", "‹", text, flags=re.IGNORECASE)
    return f"<{tag}{attributes}>\n{body}\n</{tag}>"
