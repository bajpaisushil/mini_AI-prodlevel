"""One question, from retrieval to a cited answer.

`stream` is the only implementation and `answer` simply runs it to the end. Interactive users, the command line and the
evaluation suite therefore all exercise the same code.
"""

from collections.abc import Generator, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from lab.core import redaction
from lab.core.config import CacheConfig, PipelineConfig, PromptTemplate, fingerprint
from lab.core.errors import InferenceFailed, InvalidRequest, LabError, ModelUnavailable
from lab.core.text import without_broken_characters
from lab.core.types import Answer, Finding, GenerationStats, Hit, Principal, Route, Value, Vector
from lab.guardrails.guard import Guard
from lab.observability.trace import Status, Trace
from lab.providers.base import ChatModel, GenerationOptions, Message, Reranker
from lab.rag import citations
from lab.rag.context import assemble
from lab.rag.refusal import is_refusal
from lab.retrieval.ingest import Index
from lab.retrieval.search import Retriever
from lab.routing.router import Router
from lab.storage.cache import AnswerCache
from lab.storage.traces import Outcome, TraceStore

MAX_QUESTION_CHARS = 4000


class Retrieved(Value):
    type: Literal["retrieved"] = "retrieved"
    trace_id: str
    sources: tuple[Hit, ...]


class TextDelta(Value):
    type: Literal["text"] = "text"
    text: str


class Completed(Value):
    type: Literal["completed"] = "completed"
    answer: Answer


type Event = Retrieved | TextDelta | Completed


@dataclass(frozen=True)
class RagPipeline:
    config: PipelineConfig
    config_id: str
    ingredients: Mapping[str, str]
    """What the id was made of besides `config`, each as a hash: the text of the prompt, weights, rules and so on."""
    index: Index
    prompt: PromptTemplate
    chat: ChatModel
    retriever: Retriever
    reranker: Reranker | None
    traces: TraceStore
    cache: AnswerCache
    guard: Guard | None = None
    router: Router | None = None

    def answer(self, principal: Principal, question: str) -> Answer:
        for event in self.stream(principal, question):
            if isinstance(event, Completed):
                return event.answer
        raise RuntimeError("the pipeline ended without an answer")

    def retrieve(self, principal: Principal, question: str) -> list[Hit]:
        """Retrieval alone, for inspecting results without waiting for a language model."""
        question = _validated(question)
        return self.retriever.retrieve(question, principal, self.index, self.config.retrieval, self.reranker, Trace())

    def stream(self, principal: Principal, question: str) -> Iterator[Event]:
        trace = Trace()
        status: Status = "ok"
        failure: Exception | None = None
        answer: Answer | None = None
        try:
            first_text_ms = None
            for event in self._run(trace, principal, _validated(question)):
                if isinstance(event, TextDelta) and first_text_ms is None:
                    first_text_ms = trace.elapsed_ms
                if isinstance(event, Completed):
                    answer = event.answer.model_copy(
                        update={"first_text_ms": first_text_ms, "total_ms": trace.elapsed_ms}
                    )
                    event = Completed(answer=answer)
                yield event
        except GeneratorExit:
            # The caller stopped listening. After the final event that is normal; before it, the user gave up.
            status = "ok" if answer else "cancelled"
            raise
        except Exception as error:
            status, failure = "error", error
            if isinstance(error, LabError):
                error.details["trace_id"] = trace.id
            raise
        finally:
            # Failed and abandoned requests are recorded too. They are the ones worth looking at.
            self.traces.save(
                trace,
                principal,
                pipeline=self.config.name,
                config_id=self.config_id,
                index_id=self.index.id,
                question=question[:MAX_QUESTION_CHARS],
                answer=answer.text if answer else None,
                status=status,
                outcome=_outcome(answer) if answer else None,
                error_code=getattr(failure, "code", "internal_error") if failure else None,
                error_message=str(failure) if failure else None,
            )

    def _run(self, trace: Trace, principal: Principal, question: str) -> Iterator[Event]:
        generation = self.config.generation
        findings: list[Finding] = []
        if self.guard:
            with trace.span("check_question") as span:
                question, found, refusal = self.guard.check_question(question)
                findings += found
                span.set(findings=_brief(found))
            if refusal:
                yield Retrieved(trace_id=trace.id, sources=())
                yield TextDelta(text=refusal)
                yield Completed(answer=self._finish(trace, question, refusal, (), None, findings, blocked=True))
                return

        hits = self.retriever.retrieve(question, principal, self.index, self.config.retrieval, self.reranker, trace)
        if self.guard:
            with trace.span("check_sources") as span:
                hits, found = self.guard.check_sources(principal, hits)
                findings += found
                span.set(findings=_brief(found), kept=len(hits))
        with trace.span("assemble_context") as span:
            context = assemble(hits, generation.max_context_chars)
            span.set(used=len(context.used), dropped=len(context.dropped), characters=len(context.text))
        yield Retrieved(trace_id=trace.id, sources=context.used)

        if not context.used:
            # With nothing to read, a model could only answer from memory, which is what this system must not do.
            yield TextDelta(text=self.prompt.refusal)
            yield Completed(answer=self._finish(trace, question, self.prompt.refusal, (), None, findings))
            return

        # Sources come first and the question last. Ollama can reuse the work of reading an identical beginning, so
        # asking something else about the same sources starts answering several times sooner.
        system, user = self.prompt.render(sources=context.text, question=question)
        messages = [Message(role="system", content=system), Message(role="user", content=user)]
        options = GenerationOptions(
            temperature=generation.temperature,
            seed=generation.seed,
            num_ctx=generation.num_ctx,
            max_output_tokens=generation.max_output_tokens,
            think=generation.think,
        )
        route = None
        if self.router:
            with trace.span("route") as span:
                route = self.router.choose(question, context.used, len(system) + len(user))
                span.set(**route.model_dump(exclude={"signals"}, exclude_none=True), **route.signals)

        reuse = _Reuse(self, principal, route, question, context.text, system, user)
        stored = None
        if self.config.cache:
            with trace.span("look_in_cache", mode=self.config.cache.mode) as span:
                stored, similarity = reuse.look_up(self.config.cache)
                span.set(found=stored is not None, **({"similarity": similarity} if similarity else {}))
        parts = self._generate(trace, route, messages, options) if stored is None else _replay(stored)

        # The refusal sentence is part of the system prompt, and repeating it is exactly what the model should do.
        secret = system.replace(self.prompt.refusal, "")
        checker = self.guard.answer(question, secret, context.text) if self.guard else None
        text, stats = "", None
        for part in parts:
            if isinstance(part, Route):
                route = part
            elif isinstance(part, GenerationStats):
                stats = part
            else:
                text += part
                visible = checker.feed(part, cited=_cites(text, context.used)) if checker else part
                if visible:
                    yield TextDelta(text=visible)
                if checker and checker.blocked:
                    break
        parts.close()  # stops the model if the answer was blocked halfway
        # What a stand-in wrote must not be repeated for a day as if the intended model had written it.
        if self.config.cache and stats and stats.finish_reason == "stop" and not (route and route.fallback_from):
            reuse.store(text)

        with trace.span("check_answer") as span:
            if checker:
                cited = _cites(text, context.used)
                rest, found = checker.finish(refused=self._refuses(text, cited), cited=cited)
                findings += found
                text = checker.text
                if rest:
                    yield TextDelta(text=rest)
            answer = self._finish(
                trace,
                question,
                text.strip(),
                context.used,
                stats,
                findings,
                blocked=bool(checker and checker.blocked),
                route=route,
                cached=stored is not None,
            )
            span.set(
                cited=[citation.number for citation in answer.citations],
                invalid=list(answer.invalid_citations),
                findings=_brief([finding for finding in findings if finding.stage == "answer"]),
            )
        yield Completed(answer=answer)

    def _generate(
        self, trace: Trace, route: Route | None, messages: Sequence[Message], options: GenerationOptions
    ) -> Generator[str | GenerationStats | Route]:
        """Stream an answer. With a router, a model that fails before its first word is replaced by another one."""
        tried: list[str] = []
        while True:
            chat = self.router.chat(route) if self.router and route else self.chat
            tried.append(chat.name)
            started = False
            try:
                with trace.span("generate", model=chat.name, prompt=self.config.generation.prompt) as span:
                    for part in chat.stream(messages, options):
                        started = True
                        if isinstance(part, GenerationStats):
                            span.set(**part.model_dump(exclude={"model"}))
                        yield part
                return
            except (ModelUnavailable, InferenceFailed) as error:
                # Half an answer has already been shown, so starting again with another model would confuse the reader.
                if started or self.router is None or route is None:
                    raise
                route = self.router.fallback(route, error, tried)
                yield route

    def _refuses(self, text: str, cited: bool) -> bool:
        """A model sometimes adds the refusal sentence after a partly useful, cited answer. That is not a refusal."""
        exact = not cited and self.prompt.refusal.rstrip(".").lower() in text.lower()
        return exact or is_refusal(text, cited=cited)

    def _finish(
        self,
        trace: Trace,
        question: str,
        text: str,
        sources: Sequence[Hit],
        stats: GenerationStats | None,
        findings: Sequence[Finding],
        *,
        blocked: bool = False,
        route: Route | None = None,
        cached: bool = False,
    ) -> Answer:
        cited, invalid = citations.extract(text, sources)
        return Answer(
            trace_id=trace.id,
            question=question,
            text=text,
            abstained=self._refuses(text, bool(cited)),
            blocked=blocked,
            truncated=stats is not None and stats.finish_reason == "length",
            citations=cited,
            invalid_citations=invalid,
            sources=tuple(sources),
            findings=tuple(findings),
            route=route,
            cached=cached,
            pipeline=self.config.name,
            config_id=self.config_id,
            stats=stats,
        )


def _outcome(answer: Answer) -> Outcome:
    if answer.blocked:
        return "blocked"
    return "refused" if answer.abstained else "answered"


def _cites(text: str, sources: Sequence[Hit]) -> bool:
    return bool(citations.extract(text, sources)[0])


def _replay(text: str) -> Generator[str | GenerationStats | Route]:
    yield text


class _Reuse:
    """Finding and saving the cached answer that belongs to one prompt."""

    def __init__(
        self,
        pipeline: RagPipeline,
        principal: Principal,
        route: Route | None,
        question: str,
        sources: str,
        system: str,
        user: str,
    ) -> None:
        self._cache = pipeline.cache
        self._embedder = pipeline.index.embedder
        self._question = question
        self._vector: Vector | None = None
        shared = [pipeline.config_id, route.model if route else None, principal.tenant_id]
        self._key = fingerprint([*shared, system, user])
        # An answer may repeat something from the question it was written for. Only that person may get it again.
        self._scope = fingerprint([*shared, principal.user_id, system, sources])

    def look_up(self, config: CacheConfig) -> tuple[str | None, float | None]:
        """Returns the text and, for a similar question, how similar it was."""
        text = self._cache.exact(self._key, config.max_age_hours)
        if text is not None or config.mode == "exact":
            return text, None
        self._vector = self._embedder.embed_query(self._question)
        found = self._cache.similar(self._scope, self._vector, config.min_similarity, config.max_age_hours)
        return found or (None, None)

    def store(self, text: str) -> None:
        # Personal data and keys are never written to the cache. Those answers are simply generated again.
        if text.strip() and not redaction.find(text):
            self._cache.put(self._key, self._scope, self._vector, text)


def _brief(findings: Sequence[Finding]) -> list[str]:
    """For the trace. Reasons are left out, because they can quote a document title."""
    return [f"{finding.rule} {finding.action}" for finding in findings]


def _validated(question: str) -> str:
    question = without_broken_characters(question).strip()
    if not question:
        raise InvalidRequest("the question is empty")
    if len(question) > MAX_QUESTION_CHARS:
        raise InvalidRequest(f"the question is longer than {MAX_QUESTION_CHARS} characters")
    return question
