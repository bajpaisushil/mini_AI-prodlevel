"""Checks and bookkeeping applied to every request."""

import json
import logging
import secrets
import time

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from lab.observability.logs import request_id

logger = logging.getLogger("lab.http")

_MULTIPART_OVERHEAD = 64 * 1024


class RequestGuard:
    """Gives each request an id and a log line, and refuses two kinds of request outright.

    The API only listens on this machine, but every website open in the browser can still send requests to it. Browsers
    let any page post a form to localhost, which would be enough to plant a document in the knowledge base. They also
    label such requests with Sec-Fetch-Site: cross-site, so those are refused.
    """

    def __init__(self, app: ASGIApp, max_upload_bytes: int) -> None:
        self._app = app
        self._max_body = max_upload_bytes + _MULTIPART_OVERHEAD

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        current = secrets.token_hex(8)
        request_id.set(current)
        started = time.perf_counter()
        status = 500

        async def send_with_id(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                MutableHeaders(scope=message)["X-Request-ID"] = current
            await send(message)

        headers = Headers(scope=scope)
        length = headers.get("content-length", "")
        try:
            if scope["method"] not in ("GET", "HEAD", "OPTIONS") and headers.get("sec-fetch-site") == "cross-site":
                await _refuse(send_with_id, 403, "cross_site_request", "requests from other websites are refused")
            elif length.isdigit() and int(length) > self._max_body:
                # Checked before the body is read, so an oversized upload never reaches the disk.
                await _refuse(send_with_id, 413, "document_too_large", "the upload is larger than the limit")
            else:
                await self._app(scope, receive, send_with_id)
        finally:
            logger.info(
                "request",
                extra={
                    "method": scope["method"],
                    "path": scope["path"],
                    "status": status,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                },
            )


async def _refuse(send: Send, status: int, code: str, message: str) -> None:
    body = json.dumps({"error": {"code": code, "message": message}}).encode()
    headers = [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})
