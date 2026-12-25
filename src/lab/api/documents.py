from typing import Annotated

from fastapi import APIRouter, Form, Response, UploadFile
from pydantic import BaseModel

from lab.api.deps import PrincipalDep, ServicesDep
from lab.core.types import Chunk, Document

router = APIRouter(prefix="/documents", tags=["documents"])


class Uploaded(BaseModel):
    document: Document
    chunk_count: int
    created: bool


@router.post("", status_code=201)
def upload(
    services: ServicesDep,
    principal: PrincipalDep,
    file: UploadFile,
    response: Response,
    readers: Annotated[list[str] | None, Form(description="everyone, group:<name> or user:<name>")] = None,
    pipeline: Annotated[str | None, Form(description="index it for this pipeline, and for the default one")] = None,
) -> Uploaded:
    """Index a PDF, Markdown or text file. Without `readers`, only you can find it."""
    limit = services.settings.max_upload_mb * 2**20
    data = file.file.read(limit + 1)
    result = services.add_document(principal, file.filename or "", data, pipeline, readers or ())
    if not result.created:
        response.status_code = 200
    return Uploaded(document=result.document, chunk_count=result.chunk_count, created=result.created)


@router.get("")
def list_documents(services: ServicesDep, principal: PrincipalDep) -> list[Document]:
    """Every document you may read."""
    return services.documents.readable(principal)


@router.get("/{document_id}")
def get_document(document_id: str, services: ServicesDep, principal: PrincipalDep) -> Document:
    return services.documents.get(principal, document_id)


@router.get("/{document_id}/chunks")
def list_chunks(
    document_id: str, services: ServicesDep, principal: PrincipalDep, pipeline: str | None = None
) -> list[Chunk]:
    """How a pipeline cut this document up."""
    return services.documents.chunks_of(principal, services.index_of(pipeline).id, document_id)


@router.delete("/{document_id}", status_code=204)
def delete_document(document_id: str, services: ServicesDep, principal: PrincipalDep) -> None:
    services.ingestor.delete(principal, document_id)
