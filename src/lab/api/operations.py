"""Guardrails, security, routing, benchmarks and totals."""

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from lab.api.deps import OperatorDep, PrincipalDep, ServicesDep
from lab.benchmark import Benchmark, ModelSpeed
from lab.core.config import PROJECT_ROOT, ModelRegistry
from lab.core.errors import InvalidRequest, NotFound
from lab.core.types import Finding, Hit, Route
from lab.evaluation import caching, routing
from lab.evaluation.caching import CacheReport
from lab.evaluation.results import Result
from lab.evaluation.routing import RoutingReport
from lab.guardrails.guard import Guard
from lab.guardrails.policy import GuardrailPolicy
from lab.observability import metrics
from lab.observability.metrics import Metrics
from lab.rag.context import assemble
from lab.rag.refusal import is_refusal
from lab.routing.policy import RoutingPolicy
from lab.security import alarms, attacks, history
from lab.security.alarms import AlarmReport
from lab.security.attacks import AttackSet
from lab.security.history import Weakness
from lab.storage.runs import Run

router = APIRouter()

ATTACKS = PROJECT_ROOT / "datasets" / "security" / "attacks.jsonl"
PAIRS = PROJECT_ROOT / "datasets" / "question_pairs.jsonl"


class GuardrailCheck(BaseModel):
    policy: str
    stage: Literal["question", "answer"]
    text: str = Field(min_length=1, max_length=8000)
    sources: str = Field(default="", max_length=20_000)
    """Only for answers: what the model was given to read."""


class GuardrailResult(BaseModel):
    text: str
    blocked: bool
    findings: list[Finding]


class RouteQuestion(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    pipeline: str = "routed"


class RouteExplanation(BaseModel):
    route: Route
    sources: list[Hit]


class RoutingView(BaseModel):
    policies: dict[str, RoutingPolicy]
    registry: ModelRegistry
    report: RoutingReport | None
    """None until both models have answered the golden questions."""
    problem: str | None


class BenchmarkView(BaseModel):
    run_id: str
    created_at: str
    status: str
    imported: bool
    """Measured on another computer."""
    machine: dict[str, Any]
    models: list[ModelSpeed]
    embeddings: Benchmark | None


@router.get("/metrics", tags=["observability"])
def get_metrics(
    services: ServicesDep, operator: OperatorDep, hours: Annotated[int, Query(ge=1, le=24 * 90)] = 24
) -> Metrics:
    """Totals for the whole company. They contain no questions, no answers and no names."""
    since = (datetime.now(UTC) - timedelta(hours=hours)).isoformat(timespec="milliseconds")
    bucket = timedelta(minutes=30) if hours <= 24 else timedelta(hours=6) if hours <= 24 * 7 else timedelta(days=1)
    return metrics.summarise(
        services.traces.requests_since(operator.tenant_id, since),
        services.traces.spans_since(operator.tenant_id, since),
        bucket,
    )


@router.get("/guardrails", tags=["guardrails"])
def guardrail_policies(services: ServicesDep, _: PrincipalDep) -> dict[str, GuardrailPolicy]:
    folder = services.settings.config_dir / "guardrails"
    return {
        path.stem: services.files.load(GuardrailPolicy, "guardrails", path.stem)
        for path in sorted(folder.glob("*.yaml"))
    }


@router.post("/guardrails/check", tags=["guardrails"])
def check_text(body: GuardrailCheck, services: ServicesDep, _: PrincipalDep) -> GuardrailResult:
    """Try a policy on any text. No model is involved."""
    guard = Guard(services.files.load(GuardrailPolicy, "guardrails", body.policy), services.users.is_publisher)
    if body.stage == "question":
        text, findings, refusal = guard.check_question(body.text)
        return GuardrailResult(text=refusal or text, blocked=refusal is not None, findings=findings)
    prompt = services.files.prompt(services.default_pipeline().generation.prompt)
    checker = guard.answer("", prompt.system.replace("{{refusal}}", ""), body.sources)
    cited = "[1]" in body.text
    checker.feed(body.text, cited=cited)
    findings = checker.finish(refused=is_refusal(body.text, cited=cited), cited=cited)[1]
    return GuardrailResult(text=checker.text, blocked=checker.blocked, findings=findings)


@router.get("/security/attacks", tags=["security"])
def list_attacks(_: OperatorDep) -> AttackSet:
    return attacks.load(ATTACKS)


@router.get("/security/alarms/{run_id}", tags=["security"])
def false_alarms(run_id: str, services: ServicesDep, _: OperatorDep) -> AlarmReport:
    """How often each guardrail reacted to attacks, and how often to honest questions."""

    def results(run: Run | None) -> list[Result]:
        return [Result.model_validate(raw) for raw in services.runs.results(run.id)] if run else []

    run = services.runs.find(run_id, "security")
    return alarms.evaluate(results(run), results(services.runs.same_configuration(run, "quality")))


@router.get("/security/history", tags=["security"])
def attack_history(services: ServicesDep, _: OperatorDep) -> list[Weakness]:
    """Every weakness ever found, and whether the latest run still shows it."""
    runs = [run for run in services.runs.recent("security", 100) if run.status == "finished"]
    return history.weaknesses([(run, services.runs.results(run.id)) for run in runs])


@router.get("/routing", tags=["routing"])
def get_routing(
    services: ServicesDep, _: OperatorDep, policy: str = "by_weakness", small: str = "small", large: str = "baseline"
) -> RoutingView:
    """The policies, and how one of them would have done on the golden questions."""
    folder = services.settings.config_dir / "routing"
    policies = {
        path.stem: services.files.load(RoutingPolicy, "routing", path.stem) for path in sorted(folder.glob("*.yaml"))
    }
    if policy not in policies:
        raise NotFound(f"no routing policy {policy!r}")

    report = problem = None
    try:
        report = routing.evaluate_runs(services, policies[policy], small, large)
    except (NotFound, InvalidRequest) as error:
        problem = f"{error.message}. Run the golden questions with both {small} and {large} first."
    return RoutingView(policies=policies, registry=services.registry, report=report, problem=problem)


@router.post("/routing/explain", tags=["routing"])
def explain_route(body: RouteQuestion, services: ServicesDep, principal: PrincipalDep) -> RouteExplanation:
    """Which model would answer this question, and why. Nothing is generated."""
    pipeline = services.pipeline(body.pipeline)
    if pipeline.router is None:
        raise InvalidRequest(f"the pipeline {body.pipeline!r} has no routing policy")
    context = assemble(pipeline.retrieve(principal, body.question), pipeline.config.generation.max_context_chars)
    length = len(context.text) + len(pipeline.prompt.system)
    route = pipeline.router.choose(body.question, context.used, length)
    return RouteExplanation(route=route, sources=list(context.used))


@router.get("/cache/experiment", tags=["performance"])
def cache_experiment(services: ServicesDep, _: OperatorDep) -> CacheReport:
    """How often a semantic cache would help, and how often it would give a wrong answer. Takes about two seconds."""
    name = services.default_pipeline().index.embedding_model
    return caching.evaluate(services.models.embedder(name), caching.load_pairs(PAIRS))


@router.get("/benchmarks", tags=["performance"])
def list_benchmarks(services: ServicesDep, _: OperatorDep) -> list[BenchmarkView]:
    """Newest first."""
    return [
        BenchmarkView(
            run_id=run.id,
            created_at=run.created_at,
            status=run.status,
            imported=run.imported,
            machine=run.details.get("machine", {}),
            models=[ModelSpeed.model_validate(raw) for raw in services.runs.results(run.id)],
            embeddings=Benchmark.model_validate(run.summary) if run.summary else None,
        )
        for run in services.runs.recent("benchmark", 20)
    ]
