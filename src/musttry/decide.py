"""The owner's decisions about Candidates. The rules live in database functions (D15)."""

import re
from dataclasses import dataclass
from uuid import UUID

import psycopg
from psycopg.rows import class_row

from musttry.errors import MusttryError

SHORT_ID = 8  # characters of a Candidate's ID that `status` shows


@dataclass(frozen=True)
class Found:
    candidate_id: UUID
    waiting: bool
    place: str | None
    area: str | None
    stance: str
    dishes: list[str]
    unsure_reason: str | None
    evidence: str


def find_candidate(conn: psycopg.Connection, typed_id: str) -> Found:
    """Find a Candidate by its ID, or by the start of it that `status` shows."""
    start = typed_id.lower()
    found = []
    if re.fullmatch(rf"[0-9a-f-]{{{SHORT_ID},36}}", start):
        with conn.cursor(row_factory=class_row(Found)) as cursor:
            found = cursor.execute(
                """
                select candidate_id, state in ('pending', 'needs_dish') as waiting, place, area,
                    stance, dishes, unsure_reason, evidence
                from musttry.candidates
                where starts_with(candidate_id::text, %s)
                limit 2
                """,
                (start,),
            ).fetchall()
    if not found:
        raise MusttryError("no Candidate has that ID; `musttry status` shows the ones waiting")
    if len(found) > 1:
        raise MusttryError("more than one Candidate's ID starts like that; type more of it")
    return found[0]


def check_reason(conn: psycopg.Connection, reason: str) -> None:
    reasons = conn.execute(
        "select reason from musttry.reject_reasons where chosen_by = 'owner' order by reason"
    ).fetchall()
    if (reason,) not in reasons:
        choices = ", ".join(name for (name,) in reasons)
        raise MusttryError(f"that isn't a reason you can give; choose from: {choices}")


def reject(conn: psycopg.Connection, run_id: UUID, candidate_id: UUID, reason: str) -> bool:
    """Reject a waiting Candidate for good. Returns False if this was already decided."""
    try:
        [changed] = conn.execute(
            "select musttry.reject_candidate(%s, %s, %s)", (candidate_id, reason, run_id)
        ).fetchone()
    except psycopg.errors.RaiseException as error:
        # Only our own function raises this, and its messages never repeat a claim.
        raise MusttryError(error.diag.message_primary) from None
    return changed
