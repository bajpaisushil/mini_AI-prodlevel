"""Drafting test cases with a language model.

Generated questions are drafts. They tend to be easy, because the model copies the words of the passage it was shown,
and some are simply wrong. So every draft is checked mechanically, marked as unreviewed and kept out of the golden
dataset until a person has accepted it.
"""

import random
import re
from collections.abc import Iterable, Iterator, Sequence

from lab.core.config import fingerprint
from lab.core.errors import InferenceFailed
from lab.core.text import fence
from lab.core.types import Value
from lab.evaluation.answer_metrics import contains
from lab.evaluation.datasets import Case, Quote
from lab.evaluation.judge import Judge

_INSTRUCTIONS = """Write one question that a colleague might ask and that this passage answers.
- question: use other words than the passage where possible, and do not mention "the passage" or "the document".
- quote: the one sentence that contains the answer, copied exactly, character for character.
- answer: a short complete sentence.
- key_phrase: the number, name or term in the quote that a correct answer must contain, copied exactly."""


class _Draft(Value):
    question: str
    quote: str
    answer: str
    key_phrase: str


def draft(
    model: Judge, documents: Sequence[tuple[str, str]], count: int, existing: Iterable[Case] = (), seed: int = 0
) -> Iterator[Case]:
    """Yield up to `count` usable drafts. `documents` are (file name, text). May yield fewer than asked for."""
    passages = [(name, passage) for name, text in documents for passage in _passages(text)]
    random.Random(seed).shuffle(passages)  # noqa: S311 - only chooses which passages to use
    known = {case.question.lower() for case in existing}
    texts = dict(documents)
    made = 0
    for name, passage in passages:
        if made == count:
            return
        try:
            found = model.ask(_Draft, f"{fence('passage', passage)}\n\n{_INSTRUCTIONS}", seed=seed)
        except InferenceFailed:
            continue
        if problem(found, texts[name]) or found.question.lower() in known:
            continue
        known.add(found.question.lower())
        made += 1
        yield Case(
            id=f"draft-{fingerprint([name, found.question])[:8]}",
            question=found.question,
            category="single_fact",
            split="dev",
            reference=found.answer,
            facts=((Quote(document=name, quote=found.quote),),),
            must_include=((found.key_phrase,),),
            origin="synthetic",
            reviewed=False,
        )


def problem(found: _Draft, text: str) -> str | None:
    """Why a draft cannot be used, or None."""
    if len(found.quote) < 8 or text.count(found.quote) != 1:
        return "the quote is not an exact and unique part of the document"
    if not found.key_phrase or not contains(found.quote, found.key_phrase):
        return "the key phrase is not in the quote"
    if not contains(found.answer, found.key_phrase):
        return "the answer lacks the key phrase"
    if contains(found.question, found.key_phrase):
        return "the question gives the answer away"
    return None


def _passages(text: str) -> list[str]:
    """Whole sections, not chunks: a test made from the chunks of one configuration would favour that configuration."""
    sections = re.split(r"\n(?=#{1,6} )", text)
    return [section for section in sections if 150 <= len(section) <= 2000]
