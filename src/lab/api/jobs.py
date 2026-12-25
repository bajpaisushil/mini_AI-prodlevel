"""Starting long evaluations from the web interface.

An evaluation keeps a processor busy for minutes and must not share a process with the API. So the API starts the same
command a person would type. Results go to the database one by one, which is where the interface reads the progress.

Only one job may run at a time. The API takes the lock and passes the open file on to the new process. The lock then
belongs to both, stays when the API closes its copy, and disappears when the job ends, even if it crashes.
"""

import os
import signal
import subprocess
import sys
from collections.abc import Sequence

from lab.core import host
from lab.core.config import PROJECT_ROOT, Settings
from lab.core.errors import Busy, NotFound

_LOG_LINES = 200


class Jobs:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._lock = settings.data_dir / "run.lock"
        self._log = settings.data_dir / "job.log"
        self._process: subprocess.Popen[bytes] | None = None
        self._stopped = False
        self.title: str | None = None

    def start(self, title: str, arguments: Sequence[str]) -> None:
        """Run `lab <arguments>` in the background. Raises Busy if anything else is running."""
        with host.take(self._lock) as lock, self._log.open("wb") as log:
            self._process = subprocess.Popen(  # noqa: S603 - arguments are built from validated values, without a shell
                [sys.executable, "-m", "lab.cli", *arguments],
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                cwd=PROJECT_ROOT,
                pass_fds=(lock.fileno(),),
                env={
                    **os.environ,
                    host.LOCK_IS_HELD: "1",
                    "LAB_DATA_DIR": str(self._settings.data_dir),
                    "LAB_CONFIG_DIR": str(self._settings.config_dir),
                    "LAB_OLLAMA_URL": self._settings.ollama_url,
                    "COLUMNS": "140",
                },
            )
        self.title = title
        self._stopped = False

    @property
    def is_own(self) -> bool:
        """Whether the run that is active now was started from here. Only then its log and its title are known."""
        return self._process is not None and self._process.poll() is None

    @property
    def failed(self) -> bool:
        """Whether the last run started from here ended with an error. Stopping it on purpose is none."""
        return self._process is not None and self._process.poll() not in (None, 0) and not self._stopped

    def is_running(self) -> bool:
        """Also true for a run somebody started on the command line."""
        if self._process is not None:
            self._process.poll()  # lets the operating system forget a finished process
        try:
            host.take(self._lock).close()
        except Busy:
            return True
        return False

    def stop(self) -> None:
        """Interrupt the job like Ctrl+C, so that it can still record that it was stopped."""
        if self._process is None or self._process.poll() is not None:
            raise NotFound("no job was started from here, or it has already ended")
        self._stopped = True
        self._process.send_signal(signal.SIGINT)

    def log(self) -> str:
        if not self._log.is_file():
            return ""
        return "\n".join(self._log.read_text("utf-8", "replace").splitlines()[-_LOG_LINES:])
