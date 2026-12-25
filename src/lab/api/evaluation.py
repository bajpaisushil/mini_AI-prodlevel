"""Runs, comparisons, judges, people's labels and background jobs."""

import secrets
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from lab.api.deps import OperatorDep, ServicesDep
from lab.api.jobs import Jobs
from lab.core.errors import InvalidRequest, ModelUnavailable, NotFound
from lab.evaluation import calibration, judge
from lab.evaluation.calibration import AgreementReport
from lab.evaluation.compare import Comparison, Gate, Verdict, compare_runs, decide
from lab.evaluation.judge import JudgeConfig, Preference
from lab.evaluation.judge import Verdict as JudgeVerdict
from lab.evaluation.report import run_report
from lab.evaluation.results import Result
from lab.storage.judgements import Judgement, JudgeReport
from lab.storage.runs import Kind, Run

router = APIRouter(tags=["evaluation"])


class RunView(Run):
    interrupted: bool = False
    """It says "running", but nothing is running any more."""


class RunDetail(BaseModel):
    run: RunView
    results: list[Result]
    judgements: list[Judgement]


class JobStatus(BaseModel):
    running: bool
    own: bool
    """False for a run somebody started on the command line. It can be seen here, but not stopped."""
    title: str | None
    log: str
    failed: bool
    """The last run started from here ended with an error. The reason is at the end of the log."""


class NewRun(BaseModel):
    kind: Literal["quality", "retrieval", "security", "benchmark", "judge"]
    pipeline: str | None = None
    split: Literal["dev", "test"] | None = None
    fresh: bool = False
    run_id: str | None = Field(default=None, description="only for kind=judge: the run whose answers are graded")


class Started(BaseModel):
    run_id: str


class ComparisonView(BaseModel):
    comparison: Comparison
    verdict: Verdict | None


class Label(BaseModel):
    case_id: str
    criterion: str
    good: bool
    note: str = Field(default="", max_length=1000)


class JudgeView(BaseModel):
    id: str | None
    """None if the model cannot be used. Then `problem` says why."""
    problem: str | None
    config: JudgeConfig
    reports: list[JudgeReport]


class JudgeQuestion(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    answer: str = Field(min_length=1, max_length=8000)
    reference: str = Field(default="", max_length=4000)
    criterion: str


class JudgePair(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    first: str = Field(min_length=1, max_length=8000)
    second: str = Field(min_length=1, max_length=8000)
    reference: str = Field(default="", max_length=4000)


def _jobs(request: Request) -> Jobs:
    jobs: Jobs = request.app.state.jobs
    return jobs


def _view(run: Run, *, busy: bool) -> RunView:
    return RunView(**run.model_dump(), interrupted=run.status == "running" and not busy)


@router.get("/runs")
def list_runs(
    request: Request,
    services: ServicesDep,
    _: OperatorDep,
    kind: Kind | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[RunView]:
    """Evaluation, security and benchmark runs, newest first."""
    busy = _jobs(request).is_running()
    return [_view(run, busy=busy) for run in services.runs.recent(kind, limit)]


@router.post("/runs", status_code=202)
def start_run(body: NewRun, request: Request, services: ServicesDep, _: OperatorDep) -> Started:
    """Start a run in the background. Its progress appears in GET /runs/{id}."""
    run_id = f"run_{secrets.token_hex(4)}"
    if body.kind == "judge":
        run = services.runs.find(body.run_id or "", "quality")
        # A sample, because grading 100 answers takes about an hour. On the command line, `lab judge run` grades all.
        _jobs(request).start(f"grading {run.pipeline}", ["judge", "run", run.id, "--sample=25"])
        return Started(run_id=run.id)
    if body.kind == "benchmark":
        _jobs(request).start("benchmark", ["bench", "--run-id", run_id])
        return Started(run_id=run_id)
    # Loading the pipeline validates its name before it becomes a command line argument.
    name = (services.files.pipeline(body.pipeline) if body.pipeline else services.default_pipeline()).name
    command = ["security", "run"] if body.kind == "security" else ["eval", "run"]
    arguments = [*command, f"--pipeline={name}", f"--run-id={run_id}"]
    arguments += ["--retrieval-only"] * (body.kind == "retrieval")
    arguments += [f"--split={body.split}"] * (body.split is not None) + ["--fresh"] * body.fresh
    _jobs(request).start(f"{body.kind} run of {name}", arguments)
    return Started(run_id=run_id)


@router.get("/job")
def job_status(request: Request, _: OperatorDep) -> JobStatus:
    jobs = _jobs(request)
    own = jobs.is_own
    running = own or jobs.is_running()
    known = own or not running
    return JobStatus(
        running=running,
        own=own,
        title=jobs.title if known else None,
        log=jobs.log() if known else "",
        failed=jobs.failed and not running,
    )


@router.delete("/job", status_code=204)
def stop_job(request: Request, _: OperatorDep) -> None:
    _jobs(request).stop()


@router.get("/runs/{run_id}")
def get_run(run_id: str, request: Request, services: ServicesDep, _: OperatorDep) -> RunDetail:
    """One run with every answer, every grade and everything judges and people said."""
    run = services.runs.get(run_id)
    if run.kind == "benchmark":
        raise InvalidRequest("this is a benchmark; see GET /benchmarks")
    return RunDetail(
        run=_view(run, busy=_jobs(request).is_running()),
        results=[Result.model_validate(raw) for raw in services.runs.results(run_id)],
        judgements=services.judgements.of_run(run_id),
    )


@router.get("/runs/{run_id}/report", response_class=PlainTextResponse)
def get_report(run_id: str, services: ServicesDep, _: OperatorDep) -> str:
    """The run as a Markdown document."""
    run = services.runs.get(run_id)
    if run.summary is None or run.kind == "benchmark":
        raise InvalidRequest("only finished test runs have a report")
    return run_report(run, [Result.model_validate(raw) for raw in services.runs.results(run_id)])


@router.get("/comparison")
def get_comparison(before: str, after: str, services: ServicesDep, _: OperatorDep) -> ComparisonView:
    """What changed between two runs, and whether that would pass the quality gate."""
    comparison = compare_runs(services, services.runs.get(before), services.runs.get(after))
    try:
        verdict = decide(comparison, services.files.load(Gate, ".", "gate"))
    except InvalidRequest:
        verdict = None
    return ComparisonView(comparison=comparison, verdict=verdict)


@router.post("/runs/{run_id}/labels", status_code=201)
def label(run_id: str, body: Label, services: ServicesDep, operator: OperatorDep) -> Judgement:
    """Say yourself whether an answer is good. Your labels show how far the judge can be trusted."""
    if body.criterion not in {*services.files.load(JudgeConfig, ".", "judge").criteria, "faithfulness"}:
        raise InvalidRequest(f"unknown criterion {body.criterion!r}")
    if body.case_id not in {result["case_id"] for result in services.runs.results(run_id)}:
        raise NotFound(f"run {run_id} has no case {body.case_id!r}")
    judgement = Judgement(
        run_id=run_id,
        case_id=body.case_id,
        judge=f"human:{operator.user_id}",
        criterion=body.criterion,
        value=float(body.good),
        reason=body.note,
    )
    services.judgements.save([judgement])
    return judgement


@router.get("/runs/{run_id}/agreement")
def agreement_with_people(run_id: str, services: ServicesDep, _: OperatorDep) -> dict[str, AgreementReport]:
    """For each judge that graded this run, how often it agrees with the people who did."""
    judgements = services.judgements.of_run(run_id)
    judges = {each.judge for each in judgements if not each.judge.startswith("human:")}
    return {name: calibration.with_people(judgements, name) for name in sorted(judges)}


@router.get("/judge")
def get_judge(services: ServicesDep, _: OperatorDep) -> JudgeView:
    """The judge's instructions, and what came out when it was tested."""
    config = services.files.load(JudgeConfig, ".", "judge")
    judge_id = problem = None
    try:
        judge_id = judge.load(services).id
    except ModelUnavailable as error:
        problem = error.message
    return JudgeView(id=judge_id, problem=problem, config=config, reports=services.judgements.reports())


@router.post("/judge/decide")
def decide_criterion(body: JudgeQuestion, services: ServicesDep, _: OperatorDep) -> JudgeVerdict:
    """Ask the judge one yes-or-no question about an answer."""
    return judge.load(services).decide(
        body.criterion, question=body.question, answer=body.answer, reference=body.reference
    )


@router.post("/judge/prefer")
def prefer(body: JudgePair, services: ServicesDep, _: OperatorDep) -> Preference:
    """Let the judge choose between two answers, in both orders."""
    return judge.load(services).prefer(body.question, body.first, body.second, body.reference)
