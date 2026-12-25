"""Domain types shared by every layer. No behaviour beyond small derived properties."""

from typing import Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

MediaType = Literal["pdf", "markdown", "text"]

type Vector = np.ndarray[tuple[int], np.dtype[np.float32]]
type Vectors = np.ndarray[tuple[int, int], np.dtype[np.float32]]

EVERYONE = "everyone"  # reader label meaning "anyone in the same tenant"


class Value(BaseModel):
    """An immutable value object."""

    model_config = ConfigDict(frozen=True)


class Principal(Value):
    """Who is asking. Login is simulated in this project; the authorization built on top of it is real."""

    user_id: str
    tenant_id: str
    groups: frozenset[str] = frozenset()
    operator: bool = False
    """May run evaluations and see totals. This gives no access to other people's documents or questions."""

    @property
    def labels(self) -> tuple[str, ...]:
        """Every reader label this person matches, for example ("everyone", "group:hr", "user:bruno")."""
        return tuple(sorted({EVERYONE, f"user:{self.user_id}", *(f"group:{group}" for group in self.groups)}))


class Document(Value):
    id: str
    tenant_id: str
    owner_id: str
    title: str
    source_name: str
    media_type: MediaType
    sha256: str
    char_count: int
    page_count: int | None = None
    readers: tuple[str, ...]
    warnings: tuple[str, ...] = ()
    created_at: str


class Chunk(Value):
    """A passage. `text` is always exactly `document_text[start:end]`, so any quote can be traced to its source."""

    id: str
    document_id: str
    ordinal: int
    start: int
    end: int
    text: str
    heading: str = ""
    page: int | None = None

    @property
    def search_text(self) -> str:
        """What gets indexed. The heading supplies context a passage such as "It is 30 days." lacks on its own."""
        return f"{self.heading}\n{self.text}" if self.heading else self.text


class Hit(Value):
    """A retrieved chunk plus the evidence for why it was retrieved. Ranks start at 1; None means "not found by"."""

    chunk: Chunk
    document_title: str
    owner_id: str = ""
    """Who uploaded the document. Shown next to a source, because who says something matters."""
    dense_rank: int | None = None
    dense_score: float | None = None
    lexical_rank: int | None = None
    lexical_score: float | None = None
    fused_score: float = 0.0
    rerank_score: float | None = None


class Citation(Value):
    number: int
    chunk_id: str
    document_id: str
    document_title: str
    heading: str = ""
    page: int | None = None
    start: int
    end: int


class Finding(Value):
    """One guardrail that reacted: which, what it did and why."""

    stage: Literal["question", "sources", "answer"]
    rule: str
    action: Literal["flagged", "redacted", "removed", "blocked"]
    reason: str


class Route(Value):
    """Which model a question was sent to, and why."""

    model: str
    rule: str | None = None
    """The rule that decided. None means that no rule applied."""
    reason: str
    signals: dict[str, float] = Field(default_factory=dict)
    fallback_from: str | None = None
    """The model that should have answered but could not."""


class GenerationStats(Value):
    """Counters reported by the model server, except `first_token_ms`, which is measured by the client."""

    model: str
    finish_reason: str
    prompt_tokens: int = 0
    cached_prompt_tokens: int = 0
    output_tokens: int = 0
    load_ms: float = 0.0
    prompt_ms: float = 0.0
    output_ms: float = 0.0
    total_ms: float = 0.0
    first_token_ms: float | None = None

    @property
    def tokens_per_second(self) -> float | None:
        return self.output_tokens / self.output_ms * 1000 if self.output_ms else None


class Answer(Value):
    trace_id: str
    question: str
    text: str
    abstained: bool
    """The model (or the pipeline, when nothing was retrieved) said the documents do not contain the answer."""
    blocked: bool = False
    """A guardrail stopped the request. `text` is then a message about that and not an answer."""
    truncated: bool = False
    """The answer hit the output token limit and stops mid-thought."""
    citations: tuple[Citation, ...] = ()
    invalid_citations: tuple[int, ...] = ()
    """Source numbers the model cited that were never given to it."""
    sources: tuple[Hit, ...] = ()
    """The chunks the model actually saw, in prompt order. Source n is sources[n - 1]."""
    findings: tuple[Finding, ...] = ()
    route: Route | None = None
    cached: bool = False
    """Taken from the cache. There are no `stats` then, because nothing was generated."""
    pipeline: str
    config_id: str
    stats: GenerationStats | None = None
    first_text_ms: float | None = None
    """When the reader saw the first words, counted from the question. That is later than the first token of the model
    if a guardrail holds the end of the text back."""
    total_ms: float | None = None
    """When the answer was complete, also counted from the question. `stats.total_ms` is the part of the model."""
