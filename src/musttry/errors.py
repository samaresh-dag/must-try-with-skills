"""Failures, described without giving away what a note says."""

import traceback
from pathlib import Path

import psycopg


class MusttryError(Exception):
    """A failure the owner can act on.

    The message goes to the screen and into the run log, so it must never contain
    note text, links or file names: any of them may hold a real person's name.
    """


def safe_message(error: BaseException) -> str:
    """Describe any failure without repeating data.

    Unexpected errors are reduced to their type and place in the code, because their
    own text can quote data. Postgres, for one, prints the whole row that it refused.
    """
    if isinstance(error, MusttryError):
        return str(error)
    if isinstance(error, KeyboardInterrupt):
        return "stopped before it finished"
    if isinstance(error, psycopg.errors.UndefinedTable):
        return "the database tables are missing; run `supabase migration up`"
    here = Path(__file__).parent
    ours = [f for f in traceback.extract_tb(error.__traceback__) if Path(f.filename).parent == here]
    place = f" at {Path(ours[-1].filename).name}:{ours[-1].lineno}" if ours else ""
    return f"unexpected {type(error).__name__}{place}"
