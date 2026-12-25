"""Recognising an answer that says "the documents do not contain this".

The prompt asks for one exact sentence, but models do not always keep to it. In the first evaluation, comparing with
that sentence alone counted nine proper refusals as mistakes.
"""

import re

from lab.rag.citations import strip

_NOT_FOUND = re.compile(
    r"""
    (?: (?:therefore|however|unfortunately|sorry|so|but|thus),? \s )*
    (?:
        i \s (?:could \s not|couldn't|can \s?not|can't|did \s not|didn't|(?:was|am) \s unable \s to) \s find \b
      | (?:the|these|your) \s (?:(?:provided|given|available) \s)? (?:documents|sources) \s
        (?:do \s not|don't) \s (?:explicitly \s)?
        (?:contain|mention|state|say|specify|include|provide|cover|describe|give|explain|define) \b
      | none \s of \s the \s (?:(?:provided|given|available) \s)? (?:documents|sources) \b
      | there \s is \s no \s (?:information|mention) \b
      | there \s (?:is|are) \s no \s [^.!?\n]{1,80} \s
        (?:defined|mentioned|specified|listed|described|stated|given) \s
        in \s (?:the|these|your) \s (?:(?:provided|given|available) \s)? (?:documents|sources) \b
      | (?:this|that|it) \s is \s not \s (?:mentioned|stated|specified|covered|contained|described) \s in \b
    )
    """,
    re.IGNORECASE | re.VERBOSE,
)


def says_not_found(text: str) -> bool:
    """Whether a sentence begins with such a statement.

    Only the beginning counts. In "You cannot go back, because the documents do not describe a way" the same words are
    a side remark in an answer.
    """
    return any(_statements(text))


def is_refusal(text: str, *, cited: bool) -> bool:
    """Whether the answer as a whole says that nothing was found.

    With a source, it has to say nothing else. "The oldest are overwritten [1]. I could not find how many" is an answer
    with a remark, while "There is no information about this [2]" is a refusal that happens to name a source.
    """
    found = _statements(text)
    return bool(found) and (all(found) if cited else any(found))


def _statements(text: str) -> list[bool]:
    """For each sentence, whether it says that something was not found."""
    sentences = re.split(r"(?<=[.!?])\s+|\n+", strip(text).replace("’", "'"))
    return [_NOT_FOUND.match(sentence.strip()) is not None for sentence in sentences if sentence.strip()]
