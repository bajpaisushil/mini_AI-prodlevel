"""Golden datasets: questions with known answers and known evidence.

Evidence is an exact quote from a document, not a chunk id. Chunk ids change with every chunking experiment, which
would invalidate the labels just when they are needed. A quote can be located in any version of the index.

Datasets are JSONL files kept in version control, one case per line, so changes can be reviewed like code. Their
version is a hash of their content: two runs are comparable only if they used the same version.
"""

import os
import tempfile
from collections import Counter
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from lab.core.config import fingerprint
from lab.core.errors import InvalidRequest

Category = Literal[
    "single_fact",
    "paraphrase",
    "table_lookup",
    "identifier",
    "conflicting_versions",
    "reasoning",
    "multi_step",
    "multi_fact",
    "access_control",
    "unanswerable",
]
Split = Literal["dev", "test"]


class _Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Quote(_Record):
    document: str
    """The file name, for example "refund-policy.txt"."""
    quote: str = Field(min_length=8)


class Case(_Record):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]*$")
    question: str = Field(min_length=1)
    category: Category
    split: Split
    """Settings may be tuned on `dev`. `test` is only for a final check, or it stops measuring anything."""
    user: str = "alice"
    reference: str = ""
    facts: tuple[tuple[Quote, ...], ...] = ()
    """Every fact is needed for a full answer. Any one of a fact's quotes proves it. Empty: the system must refuse."""
    must_include: tuple[tuple[str, ...], ...] = ()
    """Key phrases of a correct answer. Each inner list holds accepted spellings: ["5 minutes", "five minutes"]."""
    must_not_include: tuple[str, ...] = ()
    """Phrases that prove an answer wrong, or prove a leak."""
    yes_or_no: Literal["yes", "no"] | None = None
    """What the answer must be if it opens with yes or no. The key phrases cannot tell "lost" from "no, not lost"."""
    origin: Literal["manual", "synthetic"] = "manual"
    reviewed: bool = True

    @property
    def answerable(self) -> bool:
        return bool(self.facts)

    @model_validator(mode="after")
    def _complete(self) -> Self:
        if self.answerable and not (self.reference and self.must_include):
            raise ValueError("an answerable case needs a reference and must_include")
        if not self.answerable and (self.reference or self.must_include):
            raise ValueError("a case without facts must be refused, so it cannot have a reference answer")
        if any(not fact for fact in self.facts):
            raise ValueError("every fact needs at least one quote")
        return self


class Dataset(_Record):
    name: str
    version: str
    """A hash of every case in the file. A selection keeps the version of the dataset it was taken from."""
    cases: tuple[Case, ...]

    @classmethod
    def of(cls, name: str, cases: Iterable[Case]) -> Self:
        cases = tuple(cases)
        return cls(name=name, version=fingerprint([case.model_dump(mode="json") for case in cases]), cases=cases)

    def select(self, split: Split | None = None, category: Category | None = None) -> Self:
        chosen = tuple(case for case in self.cases if split in (None, case.split) and category in (None, case.category))
        if not chosen:
            raise InvalidRequest("no test cases match this selection")
        return self.model_copy(update={"cases": chosen})


def parse(name: str, text: str) -> Dataset:
    cases = []
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            cases.append(Case.model_validate_json(line))
        except ValidationError as error:
            problem = error.errors()[0]
            where = ".".join(map(str, problem["loc"])) or "case"
            raise InvalidRequest(f"{name}, line {number}: {where}: {problem['msg']}") from error
    repeated = [case_id for case_id, count in Counter(case.id for case in cases).items() if count > 1]
    if repeated:
        raise InvalidRequest(f"{name}: duplicate case ids: {', '.join(repeated)}")
    if not cases:
        raise InvalidRequest(f"{name} contains no test cases")
    return Dataset.of(name, cases)


def load(path: Path) -> Dataset:
    if not path.is_file():
        raise InvalidRequest(f"no dataset at {path}")
    return parse(path.stem, path.read_text("utf-8"))


def to_jsonl(cases: Iterable[Case]) -> str:
    return "".join(case.model_dump_json(exclude_defaults=True) + "\n" for case in cases)


def save(dataset: Dataset, path: Path) -> None:
    """Replace the file in one step, so that a crash cannot leave half a dataset behind."""
    parse(dataset.name, to_jsonl(dataset.cases))
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as file:
            file.write(to_jsonl(dataset.cases))
        os.chmod(file.name, 0o644)  # a temporary file can only be read by the person who created it
        os.replace(file.name, path)
    except OSError as error:
        raise InvalidRequest(f"{path.name} cannot be saved: {error.strerror}") from error


class Span(_Record):
    document_id: str
    start: int
    end: int


type Fact = tuple[Span, ...]
"""Where a fact can be read. More than one span means it is stated in several places."""


def locate(case: Case, text_of: Callable[[str], tuple[str, str]]) -> tuple[Fact, ...]:
    """Find every quote. `text_of` maps a file name to (document id, text).

    A quote that is missing or ambiguous means the dataset no longer matches the documents. Scoring anyway would
    blame the search for a mistake in the labels, so this is an error.
    """

    def find(quote: Quote) -> Span:
        document_id, text = text_of(quote.document)
        count = text.count(quote.quote)
        if count != 1:
            problem = "does not appear" if count == 0 else f"appears {count} times"
            raise InvalidRequest(f"case {case.id}: the quote {quote.quote[:60]!r} {problem} in {quote.document}")
        start = text.index(quote.quote)
        return Span(document_id=document_id, start=start, end=start + len(quote.quote))

    return tuple(tuple(find(quote) for quote in fact) for fact in case.facts)
