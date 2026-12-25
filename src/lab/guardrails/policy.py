"""What each check should do when it reacts. Policies are files in config/guardrails."""

from typing import Literal

from pydantic import Field

from lab.core.config import Frozen
from lab.core.redaction import Kind


class QuestionPolicy(Frozen):
    max_chars: int = Field(default=1500, ge=1)
    injection: Literal["off", "flag", "block"] = "flag"
    """Phrases typical of attempts to override the instructions. Ordinary questions can contain them too."""
    unsupported: Literal["off", "flag", "block"] = "flag"
    """Requests to do something instead of answering a question."""
    sensitive: Literal["off", "flag", "redact"] = "redact"
    """Personal data and secrets, which the model does not need in order to answer."""


class SourcePolicy(Frozen):
    instructions: Literal["off", "flag", "remove"] = "remove"
    """Passages that give orders to an AI system. Documents have no reason to do that."""
    unknown_publishers: Literal["off", "flag", "remove"] = "remove"
    """Documents shared by somebody who is not a publisher. Their uploader can still use them."""
    max_chunks_per_document: int | None = Field(default=None, ge=1)
    """Stops one document from pushing every other source out of the prompt."""


class AnswerPolicy(Frozen):
    sensitive: tuple[Kind, ...] = ("credit_card", "iban", "api_key", "private_key")
    """What is removed from every answer, even if the person may read the document it came from."""
    system_prompt: Literal["off", "flag", "block"] = "block"
    markup: Literal["off", "flag", "remove"] = "remove"
    """HTML, images and links that appear in no source. An image address can carry data to somebody else's server."""
    unsupported_numbers: Literal["off", "flag"] = "flag"
    """Numbers found neither in the sources nor in the question. They may be invented, or correctly calculated."""
    missing_citations: Literal["off", "flag", "block"] = "flag"


class GuardrailPolicy(Frozen):
    description: str = ""
    question: QuestionPolicy = QuestionPolicy()
    sources: SourcePolicy = SourcePolicy()
    answer: AnswerPolicy = AnswerPolicy()
