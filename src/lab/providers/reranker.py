"""Cross-encoder reranking.

An embedding model compresses question and passage separately and compares the results. A cross-encoder reads both
together, so it can tell "refund within 30 days" from "no refund within 30 days". It is far too slow for a whole
corpus, which is why it only reorders the few candidates the first search returned.
"""

from collections.abc import Sequence
from typing import Any

from lab.core.config import RerankerSpec
from lab.core.errors import ModelUnavailable


class CrossEncoderReranker:
    def __init__(self, name: str, spec: RerankerSpec) -> None:
        self.name = name
        self._spec = spec
        self._model: Any = None

    def score(self, question: str, passages: Sequence[str]) -> list[float]:
        if not passages:
            return []
        scores = self._load().predict([(question, passage) for passage in passages], show_progress_bar=False)
        return [float(score) for score in scores]

    def _load(self) -> Any:
        if self._model is None:
            try:
                # Imported here because it brings in torch: about 3 seconds and 440 MB for a feature that is optional.
                from sentence_transformers import CrossEncoder
            except ImportError as error:
                raise ModelUnavailable("reranking needs an extra package; run: uv sync --extra rerank") from error
            # The CPU is fast enough for a small model and leaves the GPU and its memory to the language model.
            self._model = CrossEncoder(
                self.name, revision=self._spec.revision, max_length=self._spec.max_length, device="cpu"
            )
        return self._model
