"""Serving the built web interface from web/dist, so that one command starts everything."""

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse, HTMLResponse, Response

from lab.core.config import WEBSITE
from lab.core.errors import NotFound

# The browser may only load code, images and data from this server. Even if text from a document or a model ended up on
# the page as HTML, it could neither run a script nor send anything away.
POLICY = (
    "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
    "object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
_NOT_BUILT = """<!doctype html><title>LocalAI Reliability Lab</title>
<p>The API is running. The web interface has not been built yet:</p>
<pre>cd web && npm ci && npm run build</pre>
<p>The command line works without it: <code>lab --help</code></p>"""

router = APIRouter(include_in_schema=False)


@router.get("/{path:path}")
def website(path: str) -> Response:
    if path.startswith("api/"):
        raise NotFound(f"no such address: /{path}")
    if not (WEBSITE / "index.html").is_file():
        return HTMLResponse(_NOT_BUILT)
    # Pages such as /security exist only inside the browser, so every unknown address gets the start page.
    file = _file_inside(WEBSITE, path) or WEBSITE / "index.html"
    cache = "public, max-age=31536000, immutable" if file.parent.name == "assets" else "no-cache"
    headers = {"Content-Security-Policy": POLICY, "X-Content-Type-Options": "nosniff", "Cache-Control": cache}
    return FileResponse(file, headers=headers)


def _file_inside(folder: Path, path: str) -> Path | None:
    """The file, or None if there is none or if the path leads out of the folder."""
    try:
        file = (folder / path).resolve()
        return file if file.is_relative_to(folder.resolve()) and file.is_file() else None
    except (OSError, ValueError):  # a name that is too long, or that contains a null byte
        return None
