from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel

from lab import __version__
from lab.api.deps import PrincipalDep, ServicesDep
from lab.core.config import PipelineConfig
from lab.core.errors import LabError
from lab.storage.traces import TraceRecord, TraceSummary

router = APIRouter()


class ModelStatus(BaseModel):
    name: str
    used_for: Literal["generation", "embedding"]
    ready: bool
    problem: str | None = None


class Health(BaseModel):
    status: Literal["ok", "degraded"]
    default_pipeline: str
    version: str
    models: list[ModelStatus]


class User(BaseModel):
    id: str
    tenant: str
    groups: list[str]
    operator: bool
    publisher: bool
    is_default: bool


@router.get("/health", tags=["system"])
def health(services: ServicesDep) -> Health:
    """Whether the default pipeline could answer a question right now, and if not, what to do about it."""
    config = services.default_pipeline()
    used: list[tuple[str, Literal["generation", "embedding"]]] = [
        (config.generation.model, "generation"),
        (config.index.embedding_model, "embedding"),
    ]
    models = []
    for name, used_for in used:
        problem = None
        try:
            services.models.digest(name)
        except LabError as error:
            problem = error.message
        models.append(ModelStatus(name=name, used_for=used_for, ready=problem is None, problem=problem))
    ready = all(model.ready for model in models)
    return Health(
        status="ok" if ready else "degraded", default_pipeline=config.name, version=__version__, models=models
    )


@router.get("/pipelines", tags=["system"])
def pipelines(services: ServicesDep) -> list[PipelineConfig]:
    return services.files.pipelines()


@router.get("/users", tags=["system"])
def users(services: ServicesDep) -> list[User]:
    """The seeded users that X-Lab-User can name."""
    return [
        User(
            id=user_id,
            tenant=user.tenant,
            groups=sorted(user.groups),
            operator=user.operator,
            publisher=user.publisher,
            is_default=user_id == services.users.default_user,
        )
        for user_id, user in services.users.users.items()
    ]


@router.get("/traces", tags=["traces"])
def list_traces(
    services: ServicesDep, principal: PrincipalDep, limit: Annotated[int, Query(ge=1, le=500)] = 50
) -> list[TraceSummary]:
    """Your recent requests, newest first."""
    return services.traces.recent(principal, limit)


@router.get("/traces/{trace_id}", tags=["traces"])
def get_trace(trace_id: str, services: ServicesDep, principal: PrincipalDep) -> TraceRecord:
    """Every step of one request, with timings."""
    return services.traces.get(principal, trace_id)
