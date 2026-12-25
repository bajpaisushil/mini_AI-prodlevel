"""Facts about this computer, and keeping it awake while a long job runs."""

import fcntl
import os
import platform
import shutil
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import IO

from lab.core.errors import Busy

LOCK_IS_HELD = "LAB_RUN_LOCK_IS_HELD"
"""Set for a process that inherits the lock from the one that started it."""


def memory_gb() -> float:
    return os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") / 2**30


def describe() -> dict[str, str | int]:
    """Recorded with every run, because timings from two different machines cannot be compared."""
    return {
        "system": f"{platform.system()} {platform.release()}",
        "processor": platform.processor() or platform.machine(),
        "cores": os.cpu_count() or 0,
        "memory_gb": round(memory_gb()),
        "python": platform.python_version(),
    }


@contextmanager
def stay_awake() -> Iterator[None]:
    """Stop macOS from going to sleep. Closing the lid still does it, which no program can prevent."""
    program = shutil.which("caffeinate")
    process = subprocess.Popen([program, "-i", "-w", str(os.getpid())]) if program else None  # noqa: S603
    try:
        yield
    finally:
        if process:
            process.terminate()
            process.wait()


@contextmanager
def exclusive(lock: Path) -> Iterator[None]:
    """Allow only one evaluation or benchmark at a time. Two would slow each other down and falsify both timings.

    The operating system releases the lock when the process ends, however it ends, so it can never be left behind.
    """
    if os.environ.get(LOCK_IS_HELD):
        yield
        return
    with take(lock):
        yield


def take(lock: Path) -> IO[str]:
    """Take the lock and return the open file that holds it. Closing the file releases it."""
    lock.parent.mkdir(parents=True, exist_ok=True)
    file = lock.open("w")
    try:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        file.close()
        raise Busy("another evaluation or benchmark is running; two at once would falsify the timings") from None
    return file
