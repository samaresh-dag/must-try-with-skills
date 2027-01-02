"""Looking after live Spots. The rules live in database functions (D15)."""

from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID

import psycopg
from psycopg.rows import class_row

from musttry.decide import Pin, call_function, find_by_id
from musttry.errors import MusttryError

FAME_LABELS = ("famous", "hidden_gem")
VALUE_LABELS = ("best_value", "pricey")


@dataclass(frozen=True)
class Labels:
    """NULL means unknown. Each field holds one of two opposites."""

    fame: str | None
    value: str | None

    def __str__(self) -> str:
        return ", ".join(label for label in (self.fame, self.value) if label) or "unknown"


@dataclass(frozen=True)
class Spot:
    spot_id: UUID
    name: str
    area: str | None
    landmark: str | None
    latitude: float
    longitude: float
    fame_label: str | None
    value_label: str | None
    closed_at: datetime | None
    dishes: list[str]
    price_inr: int | None
    price_kind: str | None
    vouchers: int
    criticisms: list[str]  # private: the quotes the owner kept as reasons to re-check

    @property
    def pin(self) -> Pin:
        return Pin(self.latitude, self.longitude)

    @property
    def labels(self) -> Labels:
        return Labels(self.fame_label, self.value_label)


SPOTS = """
    select s.spot_id, s.name, s.area, s.landmark,
        extensions.st_y(s.pin::extensions.geometry) as latitude,
        extensions.st_x(s.pin::extensions.geometry) as longitude,
        s.fame_label, s.value_label, s.closed_at,
        array(select d.dish from musttry.spot_dishes d where d.spot_id = s.spot_id
            order by d.dish) as dishes,
        s.price_inr, s.price_kind,
        (select count(distinct v.voucher_id) from musttry.vouches v
            where v.spot_id = s.spot_id) as vouchers,
        array(select c.evidence from musttry.candidates c
            where c.spot_id = s.spot_id and c.state = 'flagged'
            order by c.decided_at) as criticisms
    from musttry.spots s
"""


def find_spot(conn: psycopg.Connection, typed_id: str) -> Spot:
    """Find a Spot by its ID, or by the start of it that `musttry spots` shows."""
    return find_by_id(
        conn,
        Spot,
        SPOTS + "where starts_with(s.spot_id::text, %s) limit 2",
        typed_id,
        "no Spot has that ID; `musttry spots` shows the live ones",
    )


def live_spots(conn: psycopg.Connection) -> list[Spot]:
    with conn.cursor(row_factory=class_row(Spot)) as cursor:
        return cursor.execute(
            SPOTS + "join musttry.live_spots using (spot_id) order by s.name, s.area, s.spot_id"
        ).fetchall()


def change_labels(labels: Labels, added: list[str], removed: list[str]) -> Labels:
    """Each added Label replaces its opposite. What isn't mentioned stays."""
    for typed in (*added, *removed):
        if typed not in (*FAME_LABELS, *VALUE_LABELS):
            choices = ", ".join((*FAME_LABELS, *VALUE_LABELS))
            raise MusttryError(f"that isn't a Label; choose from: {choices}")
    if set(added) & set(removed):
        raise MusttryError("a Label can't be set and removed at once")
    for field, pair in (("fame", FAME_LABELS), ("value", VALUE_LABELS)):
        if set(pair) <= set(added):
            raise MusttryError(f"a Spot can't be both {pair[0]} and {pair[1]}")
        if getattr(labels, field) in removed:
            labels = replace(labels, **{field: None})
        for label in set(pair) & set(added):
            labels = replace(labels, **{field: label})
    return labels


def set_labels(conn: psycopg.Connection, run_id: UUID, spot: Spot, labels: Labels) -> bool:
    """Give a live Spot exactly these Labels. Returns False if it has them already.

    Refused if its Labels are no longer the ones the owner was shown.
    """
    return call_function(
        conn,
        "select musttry.set_labels(%s, %s, %s, %s, %s, %s)",
        spot.spot_id,
        spot.fame_label,
        spot.value_label,
        labels.fame,
        labels.value,
        run_id,
    )


def metres_between(conn: psycopg.Connection, one: Pin, other: Pin) -> float:
    [metres] = conn.execute(
        """
        select extensions.st_distance(
            extensions.st_setsrid(extensions.st_makepoint(%s, %s), 4326)::extensions.geography,
            extensions.st_setsrid(extensions.st_makepoint(%s, %s), 4326)::extensions.geography)
        """,
        (one.longitude, one.latitude, other.longitude, other.latitude),
    ).fetchone()
    return metres


def move_pin(conn: psycopg.Connection, run_id: UUID, spot: Spot, pin: Pin) -> bool:
    """Correct where a live Spot is. Returns False if its pin is already there.

    Refused if its pin is no longer the one the owner was shown.
    """
    return call_function(
        conn,
        "select musttry.move_pin(%s, %s, %s, %s, %s, %s)",
        spot.spot_id,
        spot.latitude,
        spot.longitude,
        pin.latitude,
        pin.longitude,
        run_id,
    )


def close_spot(conn: psycopg.Connection, run_id: UUID, spot_id: UUID) -> bool:
    """Take a Spot off the map for good. Returns False if it was closed already."""
    return call_function(conn, "select musttry.close_spot(%s, %s)", spot_id, run_id)
