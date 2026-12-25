"""The HTTP application. Start it with `lab serve`. The machine-readable description of it is at /openapi.json.

Handlers are plain functions rather than coroutines. The machine runs one generation at a time, so async code would
not answer anyone sooner, and synchronous code is easier to follow, debug and share with the command line. FastAPI
runs such handlers on a thread pool, so a slow answer does not block other requests.
"""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from lab import __version__
from lab.api import ask, datasets, documents, evaluation, operations, system, website
from lab.api.jobs import Jobs
from lab.api.middleware import RequestGuard
from lab.core.config import read_settings
from lab.core.errors import LabError
from lab.observability.logs import configure_logging
from lab.services import Services


def create_app(services: Services | None = None) -> FastAPI:
    services = services or Services(read_settings())
    configure_logging(services.settings.log_level)
    docs = "/docs" if services.settings.api_docs else None
    app = FastAPI(title="LocalAI Reliability Lab", version=__version__, docs_url=docs, redoc_url=None)
    app.state.services = services
    app.state.jobs = Jobs(services.settings)

    # Refusing unknown host names stops DNS rebinding, where a website points its own domain at 127.0.0.1 so that the
    # browser treats this API as part of that site.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])
    app.add_middleware(RequestGuard, max_upload_bytes=services.settings.max_upload_mb * 2**20)
    app.add_exception_handler(LabError, _lab_error)
    app.add_exception_handler(RequestValidationError, _invalid_request)

    for module in (ask, documents, system, evaluation, datasets, operations):
        app.include_router(module.router, prefix="/api")
    app.include_router(website.router)  # last, because it answers every address that nothing else claims
    return app


def _invalid_request(_: Request, error: Exception) -> JSONResponse:
    """FastAPI's own version repeats the rejected input, which fails if that contains half of a Unicode pair."""
    assert isinstance(error, RequestValidationError)  # noqa: S101 - guaranteed by the registration above
    problems = [{key: problem[key] for key in ("type", "loc", "msg")} for problem in error.errors()]
    return JSONResponse({"detail": problems}, status_code=422)


def _lab_error(_: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, LabError)  # noqa: S101 - guaranteed by the registration above
    details = {"details": error.details} if error.details else {}
    body = {"error": {"code": error.code, "message": error.message, **details}}
    return JSONResponse(body, status_code=error.http_status)
