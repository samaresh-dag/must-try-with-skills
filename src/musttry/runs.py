"""The run log: one row per run, including the ones that fail. A `review` that searches has two."""

import subprocess
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from uuid import UUID

import psycopg
from psycopg.rows import class_row
from psycopg.types.json import Jsonb

from musttry.errors import MusttryError, safe_message

type Counts = dict[str, int]


@contextmanager
def logged_run(conn: psycopg.Connection, command: str) -> Iterator[tuple[UUID, Counts]]:
    """Log a run around the work done inside the `with` block.

    The 'running' row is committed first, so a failed run still leaves a trace. The
    work and the 'succeeded' status are then committed together: both or neither.
    Needs an autocommit connection, so that these really are separate transactions.
    """
    run_id = uuid.uuid4()
    counts: Counts = {}
    try:
        conn.execute(
            "insert into musttry.pipeline_runs (run_id, command, code_version) values (%s, %s, %s)",
            (run_id, command, code_version()),
        )
        with conn.transaction():
            yield run_id, counts
            conn.execute(
                """
                update musttry.pipeline_runs
                set status = 'succeeded', finished_at = clock_timestamp(), counts = %s
                where run_id = %s
                """,
                (Jsonb(counts), run_id),
            )
    except BaseException as error:  # Ctrl-C isn't an Exception, and it must be logged too
        _log_failure(conn, run_id, safe_message(error))
        raise


def _log_failure(conn: psycopg.Connection, run_id: UUID, message: str) -> None:
    try:
        # A stop signal can land just after the commit. That run did succeed, so leave it.
        conn.execute(
            """
            update musttry.pipeline_runs
            set status = 'failed', finished_at = clock_timestamp(), error_message = %s
            where run_id = %s and status = 'running'
            """,
            (message, run_id),
        )
    except psycopg.Error as error:
        raise MusttryError(f"{message} (and the run log couldn't be updated)") from error


@dataclass(frozen=True)
class Run:
    command: str
    status: str
    started_at: datetime
    counts: Counts | None
    code_version: str
    error_message: str | None

    @property
    def result(self) -> str:
        if self.status == "running":
            return "still going, or was killed before it could finish"
        if self.error_message is not None:
            return self.error_message
        return ", ".join(f"{name} {count}" for name, count in (self.counts or {}).items())


def recent_runs(conn: psycopg.Connection, limit: int = 10) -> list[Run]:
    """The latest runs, newest first."""
    with conn.cursor(row_factory=class_row(Run)) as cursor:
        return cursor.execute(
            """
            select command, status, started_at, counts, code_version, error_message
            from musttry.pipeline_runs
            order by started_at desc
            limit %s
            """,
            (limit,),
        ).fetchall()


def code_version() -> str:
    """The git commit this code came from, plus '-dirty' if it has uncommitted changes."""
    try:
        commit = _git("rev-parse", "--short=12", "HEAD")
        return f"{commit}-dirty" if _git("status", "--porcelain") else commit
    except OSError, subprocess.CalledProcessError:
        return "unknown"


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=Path(__file__).parent, capture_output=True, text=True, check=True
    ).stdout.strip()
