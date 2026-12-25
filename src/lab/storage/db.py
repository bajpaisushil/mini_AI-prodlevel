"""SQLite access: one short-lived connection per operation.

Opening a connection is cheap, and never sharing one removes a whole class of threading bugs. FastAPI runs handlers on
a thread pool, and evaluation jobs will use the same file from another process.
"""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


class Database:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._migrate()

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        """Several queries against one consistent snapshot."""
        connection = self._connect()
        try:
            connection.execute("BEGIN")
            yield connection
        finally:
            connection.close()

    @contextmanager
    def write(self) -> Iterator[sqlite3.Connection]:
        """One transaction: everything inside is saved, or nothing is.

        BEGIN IMMEDIATE takes the write lock at the start, so a competing writer waits here rather than failing halfway
        through. That makes this the one machine-wide write lock, which the vector index relies on as well.
        """
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            try:
                yield connection
            except BaseException:
                connection.execute("ROLLBACK")
                raise
            connection.execute("COMMIT")
        finally:
            connection.close()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA synchronous = NORMAL")
        return connection

    def _migrate(self) -> None:
        """Apply the numbered scripts in migrations/ that this file has not seen yet."""
        connection = self._connect()
        # WAL lets readers continue while someone writes. The setting is stored in the database file.
        connection.execute("PRAGMA journal_mode = WAL")
        connection.close()

        folder = resources.files("lab.storage") / "migrations"
        scripts = sorted((f for f in folder.iterdir() if f.name.endswith(".sql")), key=lambda f: f.name)
        with self.write() as tx:
            applied = tx.execute("PRAGMA user_version").fetchone()[0]
            for script in scripts:
                number = int(script.name.split("_")[0])
                if number > applied:
                    for statement in _statements(script.read_text("utf-8")):
                        tx.execute(statement)
                    tx.execute(f"PRAGMA user_version = {number}")


def _statements(script: str) -> Iterator[str]:
    # sqlite3.executescript() commits first, which would break the all-or-nothing guarantee, so split by hand.
    buffer = ""
    for line in script.splitlines(keepends=True):
        buffer += line
        if sqlite3.complete_statement(buffer):
            yield buffer
            buffer = ""
