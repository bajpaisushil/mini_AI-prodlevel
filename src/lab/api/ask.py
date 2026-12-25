import json
import logging
from collections.abc import Iterator

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from lab.api.deps import PrincipalDep, ServicesDep
from lab.core.errors import LabError
from lab.core.types import Answer, Hit
from lab.rag.pipeline import MAX_QUESTION_CHARS, Event

router = APIRouter(tags=["ask"])
logger = logging.getLogger(__name__)


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=MAX_QUESTION_CHARS)
    pipeline: str | None = Field(default=None, description="a file name from config/pipelines, without .yaml")


@router.post("/ask")
def ask(body: Question, services: ServicesDep, principal: PrincipalDep) -> Answer:
    """Answer a question from the documents you may read, with citations."""
    return services.pipeline_for(principal, body.question, body.pipeline).answer(principal, body.question)


@router.post("/ask/stream")
def ask_stream(body: Question, services: ServicesDep, principal: PrincipalDep) -> StreamingResponse:
    """The same as /ask, sent as server-sent events: retrieved, then text many times, then completed or error."""
    events = services.pipeline_for(principal, body.question, body.pipeline).stream(principal, body.question)
    # Run retrieval before responding. Its failures, such as an unreachable model, can then still become a normal
    # HTTP error. Once streaming has begun the status is already 200, and an error can only be sent as an event.
    first = next(events)
    return StreamingResponse(
        _server_sent(first, events), media_type="text/event-stream", headers={"Cache-Control": "no-store"}
    )


@router.post("/retrieve")
def retrieve(body: Question, services: ServicesDep, principal: PrincipalDep) -> list[Hit]:
    """Only the search results, with the rank and score each method gave them. No language model is involved."""
    return services.search(body.pipeline).retrieve(principal, body.question)


def _server_sent(first: Event, rest: Iterator[Event]) -> Iterator[str]:
    try:
        yield _format(first.type, first.model_dump_json())
        for event in rest:
            yield _format(event.type, event.model_dump_json())
    except LabError as error:
        yield _format("error", json.dumps({"code": error.code, "message": error.message, **error.details}))
    except Exception:
        logger.exception("streaming failed")
        yield _format("error", json.dumps({"code": "internal_error", "message": "something went wrong"}))


def _format(name: str, data: str) -> str:
    return f"event: {name}\ndata: {data}\n\n"
