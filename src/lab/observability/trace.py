"""Tracing: what happened to one request, step by step.

A trace is a list of spans. Each span is a named step with a start, a duration and a few facts about it. This is the
same model OpenTelemetry uses, without its library, because it is small and worth seeing.
"""

import secrets
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal

Status = Literal["ok", "error", "cancelled"]


@dataclass
class Span:
    name: str
    parent: int | None
    start_ms: float
    duration_ms: float = 0.0
    status: Status = "ok"
    error: str | None = None
    attributes: dict[str, object] = field(default_factory=dict)

    def set(self, **attributes: object) -> None:
        self.attributes.update(attributes)


class Trace:
    def __init__(self) -> None:
        self.id = f"trc_{secrets.token_hex(8)}"
        self.created_at = datetime.now(UTC).isoformat(timespec="milliseconds")
        self.spans: list[Span] = []
        self._open: list[int] = []
        self._started = time.perf_counter()

    @property
    def elapsed_ms(self) -> float:
        return (time.perf_counter() - self._started) * 1000

    @contextmanager
    def span(self, name: str, **attributes: object) -> Iterator[Span]:
        span = Span(name, self._open[-1] if self._open else None, self.elapsed_ms, attributes=attributes)
        self.spans.append(span)
        self._open.append(len(self.spans) - 1)
        try:
            yield span
        except GeneratorExit:  # the client went away while an answer was streaming
            span.status = "cancelled"
            raise
        except BaseException as error:
            span.status, span.error = "error", f"{type(error).__name__}: {error}"
            raise
        finally:
            span.duration_ms = self.elapsed_ms - span.start_ms
            self._open.pop()
