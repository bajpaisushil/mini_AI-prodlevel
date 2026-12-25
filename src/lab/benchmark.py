"""Measuring how fast language models are on this computer.

Speed is easy to measure wrongly. These are the usual mistakes, and what happens here instead:

* Ollama keeps earlier prompts in memory and skips the part that a new one shares with them. Repeating one prompt
  therefore measures the memory and not the model. Every prompt here starts with a different line, and each result
  shows how many tokens were reused after all.
* The first request after a pause includes loading the model. It is measured separately.
* A laptop without a fan becomes slower as it gets hot. The first and the last request are compared to show it.
* A fast model that answers wrongly is no improvement, so the quality from the latest full evaluation stands beside
  the speed.
"""

import secrets
import statistics
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Literal

from lab.core import host
from lab.core.errors import LabError
from lab.core.types import GenerationStats, Value
from lab.evaluation.results import Summary
from lab.evaluation.stats import Interval
from lab.providers.base import ChatModel, Footprint, GenerationOptions, Message, complete
from lab.services import Services
from lab.storage.db import now
from lab.storage.runs import Run

Scenario = Literal["cold start", "short prompt", "long prompt", "long prompt, same sources", "identical prompt"]

_COUNT = "Write the numbers from 1 to 40, separated by spaces, and nothing else."
_QUESTIONS = (
    "How many days of annual leave do full-time employees get?",
    "How long is parental leave?",
    "How often can employees work remotely?",
    "What happens to leave that is not used?",
)
_REPEATS = 4
_REQUESTS = 4


class Timing(Value):
    """The median of several requests, and the slowest one."""

    scenario: Scenario
    requests: int
    prompt_tokens: float
    reused_tokens: float
    output_tokens: float
    first_token_ms: float
    total_ms: float
    slowest_ms: float
    prompt_tokens_per_s: float | None
    """Only for prompts that were really read. None if nearly everything was reused."""
    output_tokens_per_s: float | None


class Load(Value):
    """The same number of requests, sent one after another or at the same time."""

    at_once: int
    requests: int
    total_ms: float
    median_ms: float
    output_tokens_per_s: float


class Quality(Value):
    run_id: str
    passed: int
    total: int
    pass_rate: Interval
    latency_ms: dict[str, float]
    """Empty if the answers were given on another computer."""
    """How long whole answers took there, with the search and a real prompt. See `Summary.latency_ms`."""


class ModelSpeed(Value):
    model: str
    footprint: Footprint | None
    load_ms: float
    timings: tuple[Timing, ...]
    load: tuple[Load, ...]
    speed_kept: float | None
    """Output speed of the last request divided by the first. Below 1 the machine became slower, usually from heat."""
    quality: Quality | None


class EmbeddingSpeed(Value):
    model: str
    texts_per_s: dict[int, float]
    """By how many texts were sent in one request."""


class Benchmark(Value):
    embeddings: tuple[EmbeddingSpeed, ...]


def run(
    services: Services,
    models: Sequence[str],
    *,
    run_id: str | None = None,
    on_model: Callable[[ModelSpeed], None] = lambda _: None,
) -> Run:
    with host.stay_awake(), host.exclusive(services.settings.data_dir / "run.lock"):
        digests = {model: services.models.digest(model) for model in models}
        record = Run(
            id=run_id or f"run_{secrets.token_hex(4)}",
            kind="benchmark",
            pipeline=", ".join(models),
            config_id="",
            dataset="inference",
            dataset_version="1",
            corpus_version="",
            total=len(models),
            created_at=now(),
            details={"machine": host.describe(), "digests": digests},
        )
        services.runs.start(record)
        try:
            for number, model in enumerate(models):
                measured = _measure(services, model, digests[model])
                services.runs.add(record.id, number, model, "", "", measured)
                on_model(measured)
            embedding_model = services.default_pipeline().index.embedding_model
            services.runs.finish(record.id, Benchmark(embeddings=(_embedding_speed(services, embedding_model),)))
        except BaseException as error:
            services.runs.fail(record.id, str(error) or type(error).__name__)
            raise
        return services.runs.get(record.id)


def _measure(services: Services, model: str, digest: str) -> ModelSpeed:
    chat = services.models.chat(model)
    for other in services.registry.generators:
        try:
            services.models.release(other)  # two large models in memory at once would disturb the measurement
        except LabError:
            continue  # it is not installed
    cold = _ask(chat, _tag(), _COUNT)
    footprint = services.models.footprint(model)

    short = [_ask(chat, _tag(), _COUNT) for _ in range(_REPEATS)]
    sources = _sources(services)
    long = [_ask(chat, _tag() + sources, question) for question in _QUESTIONS]
    same = _tag() + sources
    first, *follow_ups = [_ask(chat, same, question) for question in _QUESTIONS]
    long.append(first)
    repeated = [_ask(chat, same, _QUESTIONS[-1]) for _ in range(2)]

    load = tuple(_under_load(chat, at_once) for at_once in (1, 2, 4))
    last = _ask(chat, _tag(), _COUNT)
    speeds = (short[0].tokens_per_second, last.tokens_per_second)
    return ModelSpeed(
        model=model,
        footprint=footprint,
        load_ms=cold.load_ms,
        timings=(
            _timing("cold start", [cold]),
            _timing("short prompt", short),
            _timing("long prompt", long),
            _timing("long prompt, same sources", follow_ups),
            _timing("identical prompt", repeated),
        ),
        load=load,
        speed_kept=speeds[1] / speeds[0] if speeds[0] and speeds[1] else None,
        quality=_quality(services, digest),
    )


def _tag() -> str:
    return f"Request {secrets.token_hex(6)}\n\n"


def _sources(services: Services) -> str:
    """About 1,800 tokens, which is what a question with five retrieved chunks needs."""
    text = (services.settings.config_dir.parent / "datasets" / "corpus" / "employee-handbook.md").read_text("utf-8")
    return f"Answer from this handbook in one sentence.\n\n{(text * 3)[:7500]}\n\n"


def _ask(chat: ChatModel, beginning: str, question: str) -> GenerationStats:
    options = GenerationOptions(num_ctx=8192, max_output_tokens=96)
    return complete(chat, [Message(role="user", content=beginning + question)], options)[1]


def _timing(scenario: Scenario, samples: Sequence[GenerationStats]) -> Timing:
    def median(values: Sequence[float]) -> float:
        return float(statistics.median(values)) if values else 0.0

    reading = [
        (each.prompt_tokens - each.cached_prompt_tokens) / each.prompt_ms * 1000
        for each in samples
        if each.prompt_ms and each.cached_prompt_tokens < each.prompt_tokens / 10
    ]
    writing = [each.tokens_per_second for each in samples if each.tokens_per_second]
    return Timing(
        scenario=scenario,
        requests=len(samples),
        prompt_tokens=median([each.prompt_tokens for each in samples]),
        reused_tokens=median([each.cached_prompt_tokens for each in samples]),
        output_tokens=median([each.output_tokens for each in samples]),
        first_token_ms=median([each.first_token_ms or 0.0 for each in samples]),
        total_ms=median([each.total_ms for each in samples]),
        slowest_ms=max(each.total_ms for each in samples),
        prompt_tokens_per_s=median(reading) if reading else None,
        output_tokens_per_s=median(writing) if writing else None,
    )


def _under_load(chat: ChatModel, at_once: int) -> Load:
    def request(_: int) -> tuple[float, int]:
        started = time.perf_counter()
        stats = _ask(chat, _tag(), _COUNT)
        return (time.perf_counter() - started) * 1000, stats.output_tokens

    started = time.perf_counter()
    with ThreadPoolExecutor(at_once) as pool:
        finished = list(pool.map(request, range(_REQUESTS)))
    total_ms = (time.perf_counter() - started) * 1000
    return Load(
        at_once=at_once,
        requests=_REQUESTS,
        total_ms=total_ms,
        median_ms=statistics.median(ms for ms, _ in finished),
        output_tokens_per_s=sum(tokens for _, tokens in finished) / total_ms * 1000,
    )


def _quality(services: Services, digest: str) -> Quality | None:
    """The latest run in which these exact weights answered all golden questions."""
    for run in services.runs.recent("quality", 200):
        all_golden = run.status == "finished" and run.dataset == "golden" and run.details.get("complete", True)
        if all_golden and run.details.get("generator_digest") == digest and not run.details["config"].get("routing"):
            summary = Summary.model_validate(run.summary)
            return Quality(
                run_id=run.id,
                passed=summary.passed,
                total=summary.total,
                pass_rate=summary.pass_rate,
                latency_ms={} if run.imported else summary.latency_ms,
            )
    return None


def _embedding_speed(services: Services, model: str) -> EmbeddingSpeed:
    embedder = services.models.embedder(model)
    text = _sources(services)
    passages = [f"{number} {text[number * 100 : number * 100 + 700]}" for number in range(32)]
    embedder.embed_query("warm up")
    speeds = {}
    for size in (1, 8, 32):
        started = time.perf_counter()
        for start in range(0, len(passages), size):
            embedder.embed_documents(passages[start : start + size])
        speeds[size] = len(passages) / (time.perf_counter() - started)
    return EmbeddingSpeed(model=model, texts_per_s=speeds)
