"""The command line. It calls the same services as the HTTP API, so everything works without a server."""

from lab.cli.main import app

__all__ = ["app"]
