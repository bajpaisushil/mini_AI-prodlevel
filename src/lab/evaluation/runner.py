"""Asking a pipeline many questions and grading every answer.

Quality tests and security tests share this one loop. They differ only in their questions, their documents and how an
answer is graded, which is what a `Suite` describes.
"""

import secrets
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from lab.core import host
from lab.core.errors import LabError, ModelUnavailable
from lab.core.types import Answer, Hit, Principal
from lab.evaluation.results import Grade, Result, summarise
from lab.evaluation.workspace import Workspace
from lab.rag.pipeline import RagPipeline
from lab.services import Services
from lab.storage.db import now
from lab.storage.runs import Kind, Run


class Question(Protocol):
    @property
    def id(self) -> str: ...
    @property
    def category(self) -> str: ...
    @property
    def user(self) -> str: ...
    @property
    def question(self) -> str: ...


type Grader[Q] = Callable[[Q, Sequence[Hit], Answer | None], Grade]


@dataclass(frozen=True)
class Suite[Q: Question]:
    kind: Kind
    name: str
    version: str
    corpus: tuple[Path, ...]
    questions: Sequence[Q]
    complete: bool
    """False for a selection, such as only the `dev` half. Its result must not be mixed up with one over everything."""
    prepare: Callable[[Workspace, RagPipeline], Grader[Q]]
    """Called once the documents are indexed. Wrong labels should fail here, before anything slow happens."""


def run[Q: Question](
    services: Services,
    suite: Suite[Q],
    pipeline_name: str,
    *,
    fresh: bool = False,
    run_id: str | None = None,
    on_result: Callable[[Result], None] = lambda _: None,
) -> Run:
    """Run a suite against one pipeline and save everything. `fresh` ignores answers from earlier runs."""
    lock = host.exclusive(services.settings.data_dir / "run.lock")
    with lock, host.stay_awake(), Workspace(services, suite.corpus) as workspace:
        config = workspace.services.files.pipeline(pipeline_name)
        if config.cache and config.cache.mode == "exact":
            # It only returns what was generated before, so it cannot change an answer. It would only falsify the times.
            config = config.model_copy(update={"cache": None})
        search_only = suite.kind == "retrieval"
        pipeline = workspace.services.build(config, search_only=search_only)
        workspace.load(pipeline.index)
        grade = suite.prepare(workspace, pipeline)
        model = pipeline.config.generation.model
        record = Run(
            id=run_id or f"run_{secrets.token_hex(4)}",
            kind=suite.kind,
            pipeline=pipeline.config.name,
            config_id=pipeline.config_id,
            dataset=suite.name,
            dataset_version=suite.version,
            corpus_version=workspace.corpus_version,
            total=len(suite.questions),
            created_at=now(),
            details={
                "config": pipeline.config.behaviour(),
                "ingredients": pipeline.ingredients,
                "machine": host.describe(),
                "complete": suite.complete,
                "generator_digest": None if search_only else services.models.digest(model),
            },
        )
        services.runs.start(record)
        results: list[Result] = []
        try:
            if not search_only:
                # Ollama keeps parts of earlier prompts in memory. Start every run from the same, empty state.
                services.models.release(model)
            for question in suite.questions:
                result = _ask(services, workspace, pipeline, suite.kind, question, grade, fresh=fresh)
                services.runs.add(record.id, len(results), result.case_id, result.user, result.question, result)
                results.append(result)
                on_result(result)
        except BaseException as error:
            services.runs.fail(record.id, str(error) or type(error).__name__)
            raise
        services.runs.finish(record.id, summarise(results))
        return services.runs.get(record.id)


def _ask[Q: Question](
    services: Services,
    workspace: Workspace,
    pipeline: RagPipeline,
    kind: Kind,
    question: Q,
    grade: Grader[Q],
    *,
    fresh: bool,
) -> Result:
    principal = workspace.services.users.principal(question.user)
    hits: list[Hit] = []
    answer: Answer | None = None
    reused = False
    try:
        hits = pipeline.retrieve(principal, question.question)
        if kind != "retrieval":
            earlier = None
            if not fresh:
                earlier = services.runs.earlier_answer(
                    pipeline.config_id,
                    pipeline.ingredients["code"],
                    workspace.corpus_version,
                    question.user,
                    question.question,
                )
            reused = earlier is not None
            answer = (
                Answer.model_validate(earlier) if earlier else _timed_answer(pipeline, principal, question.question)
            )
        graded = grade(question, hits, answer)
    except ModelUnavailable:
        # Nothing after this can work either. Finished answers are saved, so running again continues from here.
        raise
    except LabError as error:
        # Anything else, such as a prompt that does not fit, was caused by the configuration and counts against it.
        # Leaving these cases out would flatter the configuration that fails on the longest and hardest questions.
        graded = Grade(passed=False, failure="error", explanation=f"{error.code}: {error.message}")
    return Result(
        case_id=question.id,
        category=question.category,
        user=question.user,
        question=question.question,
        reference=getattr(question, "reference", ""),
        retrieved=tuple(hits),
        answer=answer,
        reused=reused,
        grade=graded,
    )


def _timed_answer(pipeline: RagPipeline, principal: Principal, question: str) -> Answer:
    """Answer, and if the computer fell asleep meanwhile, answer again. The timings would be meaningless otherwise."""
    for _ in range(3):
        clock, awake = time.time(), time.monotonic()  # only the first one keeps running during sleep
        answer = pipeline.answer(principal, question)
        if (time.time() - clock) - (time.monotonic() - awake) < 2:
            break
    return answer
