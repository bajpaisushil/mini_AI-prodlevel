"""Typed failures.

Each class is a failure the caller can act on, with a stable `code`. Evaluation will depend on the distinction: "the
model was unreachable" is an infrastructure problem and "the model answered badly" is a quality problem. A test run
that mixes them up reports nonsense.
"""


class LabError(Exception):
    code = "internal_error"
    http_status = 500

    def __init__(self, message: str, **details: object) -> None:
        super().__init__(message)
        self.message = message
        self.details = details


class InvalidRequest(LabError):
    code = "invalid_request"
    http_status = 422


class UnknownUser(LabError):
    code = "unknown_user"
    http_status = 401


class NotFound(LabError):
    """Also raised for things that exist but the caller may not see, so a refusal never confirms they exist."""

    code = "not_found"
    http_status = 404


class DocumentRejected(LabError):
    code = "document_rejected"
    http_status = 422


class DocumentTooLarge(DocumentRejected):
    code = "document_too_large"
    http_status = 413


class Forbidden(LabError):
    code = "forbidden"
    http_status = 403


class Busy(LabError):
    code = "busy"
    http_status = 409


class IndexNotReady(LabError):
    code = "index_not_ready"
    http_status = 409


class ModelUnavailable(LabError):
    code = "model_unavailable"
    http_status = 503


class ModelNotInstalled(ModelUnavailable):
    code = "model_not_installed"


class ContextOverflow(LabError):
    """The prompt does not fit the context window. Ollama would drop part of it silently if we let it."""

    code = "context_overflow"
    http_status = 422


class InferenceFailed(LabError):
    code = "inference_failed"
    http_status = 502
