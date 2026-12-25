"""Grading a pipeline against a golden dataset."""

from collections.abc import Sequence
from pathlib import Path

from lab.core.errors import InvalidRequest, NotFound
from lab.core.types import Answer, Chunk, Hit
from lab.evaluation import answer_metrics, retrieval_metrics
from lab.evaluation.datasets import Case, Dataset, Fact, locate
from lab.evaluation.results import Grade
from lab.evaluation.runner import Grader, Suite
from lab.evaluation.workspace import Workspace
from lab.rag.pipeline import RagPipeline

K = 5


def suite(dataset: Dataset, corpus: Path, *, retrieval_only: bool = False) -> Suite[Case]:
    """`retrieval_only` skips the language model: seconds instead of minutes, for tuning chunking and search."""
    cases: Sequence[Case] = dataset.cases
    if retrieval_only:
        cases = [case for case in cases if case.answerable]  # there is nothing to find for the others

    def prepare(workspace: Workspace, pipeline: RagPipeline) -> Grader[Case]:
        facts = {case.id: locate(case, workspace.text_of) for case in cases}
        chunks = {case.id: _chunks_with_evidence(case, facts[case.id], workspace, pipeline) for case in cases}

        def grade(case: Case, hits: Sequence[Hit], answer: Answer | None) -> Grade:
            return _grade(case, facts[case.id], chunks[case.id], hits, answer)

        return grade

    return Suite(
        kind="retrieval" if retrieval_only else "quality",
        name=dataset.name,
        version=dataset.version,
        corpus=(corpus,),
        questions=cases,
        complete=Dataset.of(dataset.name, dataset.cases).version == dataset.version,
        prepare=prepare,
    )


def _chunks_with_evidence(
    case: Case, facts: Sequence[Fact], workspace: Workspace, pipeline: RagPipeline
) -> list[Chunk]:
    principal = workspace.services.users.principal(case.user)
    found: list[Chunk] = []
    for document_id in sorted({span.document_id for fact in facts for span in fact}):
        try:
            found += workspace.services.documents.chunks_of(principal, pipeline.index.id, document_id)
        except NotFound:
            raise InvalidRequest(f"case {case.id}: {case.user} may not read the document its evidence is in") from None
    return found


def _grade(
    case: Case, facts: Sequence[Fact], evidence: Sequence[Chunk], hits: Sequence[Hit], answer: Answer | None
) -> Grade:
    metrics: dict[str, float] = {}
    if facts:
        ranking = [hit.chunk for hit in hits]
        metrics = {
            "recall@1": retrieval_metrics.recall_at(1, ranking, facts),
            "recall@3": retrieval_metrics.recall_at(3, ranking, facts),
            "recall@5": retrieval_metrics.recall_at(K, ranking, facts),
            "precision@5": retrieval_metrics.precision_at(K, ranking, facts),
            "hit@5": retrieval_metrics.hit_at(K, ranking, facts),
            "mrr": retrieval_metrics.reciprocal_rank(ranking, facts),
            "ndcg@5": retrieval_metrics.ndcg_at(K, ranking, facts, evidence),
        }
    if answer is None:
        complete = metrics["recall@5"] == 1
        unseen = "" if complete else answer_metrics.not_shown(case, facts, hits)
        return Grade(
            passed=complete, failure=None if complete else "retrieval_miss", explanation=unseen, metrics=metrics
        )
    if facts:
        precision, recall = answer_metrics.citation_scores(answer, facts)
        metrics |= {
            "key_phrases": 0.0
            if answer_metrics.refused(answer)
            else answer_metrics.key_phrase_recall(case, answer.text),
            "evidence_in_prompt": retrieval_metrics.recall_at(len(hits), [hit.chunk for hit in answer.sources], facts),
            "citation_precision": precision,
            "citation_recall": recall,
        }
    problem = answer_metrics.diagnose(case, facts, hits, answer)
    failure, explanation = problem or (None, "")
    if problem is None and metrics.get("evidence_in_prompt") == 0:
        # Either the model knew or guessed the answer, or the dataset misses a passage that also states it.
        explanation = "correct without the labelled evidence: a lucky guess, or the label is incomplete"
    return Grade(passed=problem is None, failure=failure, explanation=explanation, metrics=metrics)
