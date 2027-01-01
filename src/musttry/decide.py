"""The owner's decisions about Candidates. The rules live in database functions (D15)."""

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import LiteralString
from uuid import UUID

import psycopg
from psycopg.rows import class_row

from musttry.errors import MusttryError

SHORT_ID = 8  # characters of a Candidate's ID that `status` shows
PIN_FORMAT = "the pin must be latitude,longitude, such as 12.9661,77.7169"


@dataclass(frozen=True)
class Found:
    candidate_id: UUID
    waiting: bool
    place: str | None
    area: str | None
    stance: str
    dishes: list[str]
    price_inr: Decimal | None
    price_kind: str | None
    unsure_reason: str | None
    evidence: str
    source_id: str


def find_candidate(conn: psycopg.Connection, typed_id: str) -> Found:
    """Find a Candidate by its ID, or by the start of it that `status` shows."""
    start = typed_id.lower()
    found = []
    if re.fullmatch(rf"[0-9a-f-]{{{SHORT_ID},36}}", start):
        with conn.cursor(row_factory=class_row(Found)) as cursor:
            found = cursor.execute(
                """
                select candidate_id, state in ('pending', 'needs_dish') as waiting, place, area,
                    stance, dishes, price_inr, price_kind, unsure_reason, evidence, source_id
                from musttry.candidates join musttry.extractions using (extraction_id)
                    join musttry.raw_notes using (raw_note_id)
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


@dataclass(frozen=True)
class Pin:
    latitude: float
    longitude: float

    @property
    def map_link(self) -> str:
        place = f"{self.latitude}/{self.longitude}"
        return (
            "https://www.openstreetmap.org/"
            f"?mlat={self.latitude}&mlon={self.longitude}#map=19/{place}"
        )


def parse_pin(typed: str) -> Pin:
    try:
        latitude, longitude = map(float, typed.split(","))
    except ValueError:
        raise MusttryError(PIN_FORMAT) from None
    if not (abs(latitude) <= 90 and abs(longitude) <= 180):  # also false for "nan"
        raise MusttryError(PIN_FORMAT)
    return Pin(latitude, longitude)


def check_reason(conn: psycopg.Connection, reason: str) -> None:
    reasons = conn.execute(
        "select reason from musttry.reject_reasons where chosen_by = 'owner' order by reason"
    ).fetchall()
    if (reason,) not in reasons:
        choices = ", ".join(name for (name,) in reasons)
        raise MusttryError(f"that isn't a reason you can give; choose from: {choices}")


def reject(conn: psycopg.Connection, run_id: UUID, candidate_id: UUID, reason: str) -> bool:
    """Reject a waiting Candidate for good. Returns False if this was already decided."""
    return _decide(
        conn, "select musttry.reject_candidate(%s, %s, %s)", candidate_id, reason, run_id
    )


def approve_new(
    conn: psycopg.Connection,
    run_id: UUID,
    candidate_id: UUID,
    pin: Pin | None,
    added_dishes: list[str],
) -> bool:
    """Put a waiting Candidate live as a new Spot. Returns False if it already is one.

    Only a Candidate that isn't waiting can come without a pin.
    """
    return _decide(
        conn,
        "select musttry.approve_new(%s, %s, %s, %s, %s)",
        candidate_id,
        pin and pin.latitude,
        pin and pin.longitude,
        added_dishes,
        run_id,
    )


def _decide(conn: psycopg.Connection, call: LiteralString, *values: object) -> bool:
    try:
        [changed] = conn.execute(call, values).fetchone()
    except psycopg.errors.RaiseException as error:
        # Only our own functions raise this, and their messages never repeat a claim.
        raise MusttryError(error.diag.message_primary) from None
    return changed
