"""Shared by all commands."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Annotated

import typer
from rich.console import Console
from rich.markup import escape
from rich.table import Column

from lab.core.config import read_settings
from lab.core.errors import LabError
from lab.services import Services

console = Console()

Pipeline = Annotated[str | None, typer.Option("--pipeline", "-p", help="A file in config/pipelines, without .yaml.")]
User = Annotated[str | None, typer.Option("--user", "-u", help="Act as this user from config/users.yaml.")]


def whole(header: str) -> Column:
    """A column that a narrow window does not shorten, because people copy its content into the next command."""
    return Column(header, no_wrap=True)


def local_time(stored: str) -> str:
    """The database holds UTC. This is the time on the clock of the user, as in the web interface."""
    return datetime.fromisoformat(stored).astimezone().strftime("%d %b, %H:%M")


@contextmanager
def open_services() -> Iterator[Services]:
    """Build the application, and turn expected failures into one readable line instead of a stack trace."""
    try:
        yield Services(read_settings())
    except LabError as error:
        console.print(f"[red]{error.code}[/]: {escape(error.message)}")
        raise typer.Exit(1) from error
