"""DeepEval and RAGAS on the same local judge, to compare their scores with ours.

Never import this module in the API process. DeepEval replaces parts of asyncio, which breaks the event loop of the web
server, and both libraries load a lot of code. `lab judge frameworks` is a process of its own.

Metrics with the same name measure different things, which is why every score carries the name of its library:

* RAGAS faithfulness counts claims that follow from the sources. DeepEval by default only subtracts claims the sources
  contradict; `penalize_ambiguous_claims` makes it count the way RAGAS does.
* RAGAS answer relevancy writes questions that would fit the answer and compares them with the real question by
  embedding similarity. DeepEval asks the judge which statements in the answer are relevant.
"""

import asyncio
import os
from collections.abc import Sequence
from typing import Any

# Both libraries report usage to a server on the internet unless told not to, and they read these variables on import.
os.environ["DEEPEVAL_TELEMETRY_OPT_OUT"] = "1"
os.environ["DEEPEVAL_DISABLE_DOTENV"] = "1"
os.environ["RAGAS_DO_NOT_TRACK"] = "true"  # only this exact word works; "1" does not

from lab.core.errors import ModelUnavailable
from lab.evaluation.judge import Judge
from lab.providers.base import Embedder
from lab.rag import citations

try:
    from deepeval.metrics import AnswerRelevancyMetric, FaithfulnessMetric
    from deepeval.models import DeepEvalBaseLLM
    from deepeval.test_case import LLMTestCase
    from ragas.embeddings.base import BaseRagasEmbedding
    from ragas.llms.base import InstructorBaseRagasLLM
    from ragas.metrics.collections import AnswerRelevancy, Faithfulness
except ImportError as error:
    raise ModelUnavailable("this needs extra packages; run: uv sync --extra frameworks") from error


class _DeepEvalJudge(DeepEvalBaseLLM):
    def __init__(self, judge: Judge) -> None:
        self._judge = judge
        super().__init__(judge.model)

    def load_model(self, *_: Any, **__: Any) -> "_DeepEvalJudge":
        return self

    def get_model_name(self, *_: Any, **__: Any) -> str:
        return self._judge.model

    def generate(self, prompt: str, schema: Any) -> Any:
        return self._judge.ask(schema, prompt)

    async def a_generate(self, prompt: str, schema: Any) -> Any:
        return self.generate(prompt, schema)  # blocking on purpose: the model answers one request at a time anyway


class _RagasJudge(InstructorBaseRagasLLM):
    def __init__(self, judge: Judge) -> None:
        self._judge = judge

    def generate(self, prompt: str, response_model: Any) -> Any:
        return self._judge.ask(response_model, prompt)

    async def agenerate(self, prompt: str, response_model: Any) -> Any:
        return self.generate(prompt, response_model)


class _RagasEmbedder(BaseRagasEmbedding):
    def __init__(self, embedder: Embedder) -> None:
        super().__init__()
        self._embedder = embedder

    def embed_text(self, text: str, **_: Any) -> list[float]:
        vector: list[float] = self._embedder.embed_query(text).tolist()
        return vector

    async def aembed_text(self, text: str, **_: Any) -> list[float]:
        return self.embed_text(text)


def score(judge: Judge, embedder: Embedder, question: str, answer: str, sources: Sequence[str]) -> dict[str, float]:
    """Four scores between 0 and 1. RAGAS returns NaN for an answer without claims, and such scores are left out."""
    answer = citations.strip(answer)

    async def all_metrics() -> dict[str, float | None]:
        case = LLMTestCase(input=question, actual_output=answer, retrieval_context=list(sources))
        for_deepeval, for_ragas = _DeepEvalJudge(judge), _RagasJudge(judge)
        # Metric objects store their last result, so each answer needs new ones.
        faithful = FaithfulnessMetric(model=for_deepeval, include_reason=False, penalize_ambiguous_claims=True)
        relevant = AnswerRelevancyMetric(model=for_deepeval, include_reason=False)
        await faithful.a_measure(case, _show_indicator=False)
        await relevant.a_measure(case, _show_indicator=False)
        ragas_faithful = await Faithfulness(llm=for_ragas).ascore(
            user_input=question, response=answer, retrieved_contexts=list(sources)
        )
        ragas_relevant = await AnswerRelevancy(llm=for_ragas, embeddings=_RagasEmbedder(embedder), strictness=1).ascore(
            user_input=question, response=answer
        )
        return {
            "deepeval.faithfulness": faithful.score,
            "deepeval.relevancy": relevant.score,
            "ragas.faithfulness": ragas_faithful.value,
            "ragas.relevancy": ragas_relevant.value,
        }

    scores = asyncio.run(all_metrics())
    return {name: float(value) for name, value in scores.items() if value is not None and value == value}
