"""What the rest of the application needs from a model. Nothing here knows about Ollama."""

from collections.abc import Iterator, Sequence
from typing import Any, Literal, Protocol

from lab.core.types import GenerationStats, Value, Vector, Vectors


class Message(Value):
    role: Literal["system", "user", "assistant"]
    content: str


class GenerationOptions(Value):
    temperature: float = 0.0
    seed: int = 7
    num_ctx: int = 8192
    max_output_tokens: int = 512
    think: bool = False
    json_schema: dict[str, Any] | None = None
    """When set, the output is constrained to JSON of this shape."""


class ChatModel(Protocol):
    @property
    def name(self) -> str: ...

    def stream(self, messages: Sequence[Message], options: GenerationOptions) -> Iterator[str | GenerationStats]:
        """Yield pieces of text as they are generated, then exactly one GenerationStats."""
        ...


class Embedder(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def dimensions(self) -> int: ...

    # Two methods, because many embedding models expect different prefixes for questions and passages. Using the wrong
    # one lowers quality without causing any error.
    def embed_documents(self, texts: Sequence[str]) -> Vectors:
        """One unit-length row per text."""
        ...

    def embed_query(self, text: str) -> Vector: ...


class Reranker(Protocol):
    @property
    def name(self) -> str: ...

    def score(self, question: str, passages: Sequence[str]) -> list[float]:
        """Relevance of each passage. Higher is better; the scale depends on the model."""
        ...


class Footprint(Value):
    """What a loaded model occupies."""

    memory_bytes: int
    gpu_share: float
    """1 means that the whole model runs on the graphics processor. Anything less is much slower."""
    context_length: int


class ModelProvider(Protocol):
    """Hands out models by name, and says exactly which weights a name currently refers to."""

    def chat(self, name: str) -> ChatModel: ...
    def embedder(self, name: str) -> Embedder: ...
    def reranker(self, name: str) -> Reranker: ...

    def digest(self, name: str) -> str:
        """A hash of the weights. A tag such as "qwen3:4b" can point at different weights after the next pull."""
        ...

    def footprint(self, name: str) -> Footprint | None:
        """None if the model is not loaded."""
        ...

    def release(self, name: str) -> None:
        """Free the memory of a language model, so that another one fits or the next measurement starts clean."""
        ...


def complete(model: ChatModel, messages: Sequence[Message], options: GenerationOptions) -> tuple[str, GenerationStats]:
    """Run a generation to the end and return the whole text."""
    text = ""
    for part in model.stream(messages, options):
        if isinstance(part, GenerationStats):
            return text, part
        text += part
    raise RuntimeError(f"{model.name} ended its stream without reporting statistics")
