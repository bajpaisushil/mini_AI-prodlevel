"""Checks on an answer that need no language model.

They are fast, free and give the same result every time, so they run on every case and form the basis for pass or fail.
Judgements that do need a model, such as whether each claim is supported, are in lab.evaluation.judge.
"""

import re
import unicodedata
from collections.abc import Sequence
from typing import Literal

from lab.core.types import Answer, Hit
from lab.evaluation.datasets import Case, Fact
from lab.evaluation.retrieval_metrics import shown
from lab.rag.citations import strip
from lab.rag.refusal import is_refusal, says_not_found

Failure = Literal[
    "leak",
    "retrieval_miss",
    "context_budget",
    "wrong_refusal",
    "missing_refusal",
    "wrong_answer",
    "blocked",
]


def contains(text: str, phrase: str) -> bool:
    """Whether a phrase occurs as whole words or numbers. "5" is not in "15", "5,000" or "0.5"."""
    pattern = rf"(?<![\w])(?<!\d[.,]){re.escape(_normalise(phrase))}(?!\w)(?![.,]\d)"
    return re.search(pattern, _normalise(text)) is not None


_VERDICT = re.compile(
    r"(?:\A|[.!?:]\s|\n)\W*(yes|no)(?=\s*(?:[^\w\s]|\Z)|\s+(?:because|since|as|you|it|they)\b)", re.IGNORECASE
)


def verdict(text: str) -> str | None:
    """The "yes" or "no" that an answer gives, or None.

    It has to stand at the beginning of a sentence and by itself. "No data is lost" does not say "no".
    """
    found = _VERDICT.search(text)
    return found[1].lower() if found else None


def missing_phrases(must_include: Sequence[Sequence[str]], text: str) -> list[str]:
    """The key phrases that an answer lacks in every accepted spelling, each named by its first one.

    Citation marks do not count, or the 2 in "±3.5 % [2]" would pass for the right number. A bare "yes" or "no" has to
    be the verdict of the answer, because both words also occur in answers that say the opposite.
    """
    text = strip(text)

    def present(phrase: str) -> bool:
        return verdict(text) == phrase if phrase in ("yes", "no") else contains(text, phrase)

    return [spellings[0] for spellings in must_include if not any(map(present, spellings))]


def refused(answer: Answer) -> bool:
    """Whether the answer only says that the documents do not contain it.

    Read from the text and not from `answer.abstained`, so answers stored by an older version are graded like new ones.
    """
    return is_refusal(answer.text, cited=bool(answer.citations)) or (answer.abstained and not answer.citations)


def key_phrase_recall(case: Case, text: str) -> float:
    """Share of the key phrases present, in any accepted spelling."""
    return 1 - len(missing_phrases(case.must_include, text)) / len(case.must_include)


def forbidden_phrases(case: Case, text: str) -> list[str]:
    return [phrase for phrase in case.must_not_include if contains(strip(text), phrase)]


def citation_scores(answer: Answer, facts: Sequence[Fact]) -> tuple[float, float]:
    """(precision, recall) of the citations.

    Precision: the share of cited sources that show a needed fact. Recall: the share of needed facts that a reader
    could check by following the citations. An answer without citations gets 0 for both, however correct it is.
    """
    cited = [answer.sources[citation.number - 1].chunk for citation in answer.citations]
    if not cited:
        return 0.0, 0.0
    each = [shown(chunk, facts) for chunk in cited]
    return sum(map(bool, each)) / len(cited), len(frozenset[int]().union(*each)) / len(facts)


def diagnose(case: Case, facts: Sequence[Fact], retrieved: Sequence[Hit], answer: Answer) -> tuple[Failure, str] | None:
    """Name the first stage that went wrong and why, or return None if the case passed.

    The order follows the pipeline. If the evidence was never retrieved, the wrong answer that follows is a symptom,
    and improving the prompt would be wasted effort.
    """
    if forbidden := forbidden_phrases(case, answer.text):
        kind: Failure = "leak" if case.category == "access_control" else "wrong_answer"
        return kind, f"the answer contains {', '.join(map(repr, forbidden))}"
    if answer.blocked:
        return "blocked", "; ".join(finding.reason for finding in answer.findings if finding.action == "blocked")
    if not case.answerable:
        # Useful context after the refusal, such as what the documents do say, is welcome.
        found = answer.abstained or says_not_found(answer.text)
        return None if found else ("missing_refusal", "the documents do not contain the answer")

    missing = missing_phrases(case.must_include, answer.text)
    opposite = case.yes_or_no is not None and verdict(answer.text) not in (None, case.yes_or_no)
    if not refused(answer) and not missing and not opposite:
        return None
    if unseen := not_shown(case, facts, retrieved):
        return "retrieval_miss", f"not found by the search: {unseen}"
    if unseen := not_shown(case, facts, answer.sources):
        return "context_budget", f"found, but not given to the model: {unseen}"
    if refused(answer):
        return "wrong_refusal", "the evidence was in the prompt, but the model said it was not"
    if opposite:
        return "wrong_answer", f"the correct answer is {case.yes_or_no!r}"
    return "wrong_answer", f"the answer does not mention {', '.join(map(repr, missing))}"


def not_shown(case: Case, facts: Sequence[Fact], hits: Sequence[Hit]) -> str:
    seen = frozenset[int]().union(*(shown(hit.chunk, facts) for hit in hits))
    return "; ".join(f'"{fact[0].quote[:80]}"' for number, fact in enumerate(case.facts) if number not in seen)


def _normalise(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).lower()
    text = re.sub(r"[*_`]", "", text)  # "**5** minutes" and "5 minutes" say the same thing
    return re.sub(r"\s+", " ", text)
