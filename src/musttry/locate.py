"""Suggest pins for a place by asking Nominatim, OpenStreetMap's search. The owner decides.

The public server's rules are in docs/design.md, section 7. Two of them live here: a question is
sent only once, and requests are at least a second apart.
"""

import json
import os
import time
import unicodedata
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

import httpx
import psycopg
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, TypeAdapter

from musttry.decide import Pin, metres_between, parse_pin
from musttry.errors import MusttryError
from musttry.people import STAND_IN
from musttry.settings import settings

CREDIT = "Suggestions © OpenStreetMap contributors, https://www.openstreetmap.org/copyright"
SECONDS_BETWEEN_REQUESTS = 1  # Nominatim's rule, so it isn't a setting
LONGEST_QUESTION = 200  # characters; a longer one isn't just a name
LARGEST_REPLY = 1_000_000  # bytes; 5 suggestions take about 3,000
ONE_AT_A_TIME = 7_011  # the lock's number; any fixed one will do
UNREADABLE = "the place search gave a reply that can't be read"


class SearchFailed(MusttryError):
    """The service was asked, and gave no usable answer."""


type Question = dict[str, str | int]


class Suggestion(BaseModel):
    lat: Annotated[float, Field(ge=-90, le=90)]
    lon: Annotated[float, Field(ge=-180, le=180)]
    display_name: str

    @property
    def pin(self) -> Pin:
        return Pin(self.lat, self.lon)


SUGGESTIONS = TypeAdapter(list[Suggestion])


def suggest_pins(
    conn: psycopg.Connection, run_id: UUID, place: str, area: str | None
) -> tuple[list[Suggestion], bool]:
    """Find pins for a place. Also says whether a request was sent, or the answer was saved."""
    config = settings("nominatim")
    return _search(conn, run_id, config, _question(conn, config, [place, area]))


def find_areas(conn: psycopg.Connection, run_id: UUID, area: str) -> tuple[list[Suggestion], bool]:
    """Find where an area is. Several places may share its name."""
    config = settings("nominatim")
    question = _question(conn, config, [area])
    # Areas and roads, but no shops: many of those are named after an area they aren't in.
    question |= {"limit": settings("area_check")["results"], "layer": "address"}
    return _search(conn, run_id, config, question)


def _search(
    conn: psycopg.Connection, run_id: UUID, config: dict, question: Question
) -> tuple[list[Suggestion], bool]:
    service = (os.environ.get("MUSTTRY_NOMINATIM_URL") or config["url"]).rstrip("/")
    # Searches take turns until the commit, so two terminals can't ask at once.
    conn.execute("select pg_advisory_xact_lock(%s)", (ONE_AT_A_TIME,))
    saved = conn.execute(
        "select answer from musttry.place_lookups where service = %s and question = %s",
        (service, Jsonb(question)),
    ).fetchone()
    if saved:
        return SUGGESTIONS.validate_python(saved[0]), False
    answer, suggestions = _ask_nominatim(service, config, question)
    try:
        conn.execute(
            "insert into musttry.place_lookups (service, question, answer, run_id)"
            " values (%s, %s, %s, %s)",
            (service, Jsonb(question), Jsonb(answer), run_id),
        )
    except psycopg.DataError:  # Postgres can't hold some characters that JSON allows
        raise SearchFailed(UNREADABLE) from None
    return suggestions, True


def _question(conn: psycopg.Connection, config: dict, names: list[str | None]) -> Question:
    """Only the place, its area and the city. A quote or a person must never be sent."""
    region = config["region"]
    words = [_tidy(part) for part in (*names, region.replace("_", " ")) if part]
    asked = ", ".join(words)
    if STAND_IN.search(asked):
        raise MusttryError("the place holds a person's stand-in, so it wasn't searched for")
    if len(asked) > LONGEST_QUESTION:
        raise MusttryError("the place is too long to be just a name, so it wasn't searched for")
    box = conn.execute(
        """
        select concat_ws(',', extensions.st_xmin(bounds), extensions.st_ymin(bounds),
            extensions.st_xmax(bounds), extensions.st_ymax(bounds))
        from musttry.regions where region = %s
        """,
        (region,),
    ).fetchone()
    if box is None:
        raise MusttryError("the region in config.toml isn't in the database")
    return {
        "q": asked,
        "viewbox": box[0],
        "bounded": 1,  # nothing outside the box
        "limit": config["suggestions"],
        "accept-language": "en",
        "format": "jsonv2",
    }


def _tidy(name: str) -> str:
    """Names that look the same are one question, whatever their capitals or hidden characters."""
    joiners = "\u200c\u200d"  # Kannada and Hindi spelling needs them
    shown = (c for c in name if unicodedata.category(c) != "Cf" or c in joiners)
    return " ".join(unicodedata.normalize("NFC", "".join(shown)).lower().split())


def _ask_nominatim(service: str, config: dict, question: Question) -> tuple[list, list[Suggestion]]:
    # Waiting before each request, and not after, holds even if the last run was killed.
    time.sleep(SECONDS_BETWEEN_REQUESTS)
    try:
        body = _fetch(f"{service}/search", config, question)
    except httpx.HTTPError, httpx.InvalidURL, UnicodeError:
        raise SearchFailed("the place search can't be reached") from None
    try:
        answer = json.loads(body)
        return answer, SUGGESTIONS.validate_python(answer)
    except ValueError, RecursionError:  # not JSON, or not in the documented shape
        raise SearchFailed(UNREADABLE) from None


def _fetch(url: str, config: dict, question: Question) -> bytes:
    seconds = config["timeout_seconds"]
    give_up_at = time.monotonic() + seconds
    headers = {"User-Agent": config["user_agent"]}
    body = b""
    with httpx.stream("GET", url, params=question, headers=headers, timeout=seconds) as reply:
        if reply.status_code != httpx.codes.OK:
            raise SearchFailed(f"the place search refused, with HTTP status {reply.status_code}")
        for part in reply.iter_bytes():
            body += part
            if len(body) > LARGEST_REPLY:
                raise SearchFailed(UNREADABLE)
            # httpx only limits each wait for data, so a trickle could go on for ever.
            if time.monotonic() > give_up_at:
                raise SearchFailed("the place search took too long")
    return body


@dataclass(frozen=True)
class NamedArea:
    """One place with the area's name, and how far the pin is from it."""

    display_name: str
    metres: float
    has_the_pin: bool


def compare_with_areas(
    conn: psycopg.Connection, pin: Pin, found: list[Suggestion]
) -> list[NamedArea]:
    """The different places that share an area's name, the nearest to the pin first.

    OpenStreetMap often has one area more than once: its centre, its border, or a road in pieces.
    Results are one place if they are close, or linked by others that are, wherever the pin is.
    """
    limit = settings("area_check")["most_metres"]
    places: list[list[Suggestion]] = []
    for result in found:
        linked = [
            place
            for place in places
            if any(metres_between(conn, result.pin, other.pin) <= limit for other in place)
        ]
        places = [place for place in places if place not in linked]
        places.append([other for place in linked for other in place] + [result])
    nearest = sorted(
        min((metres_between(conn, pin, r.pin), r.display_name) for r in place) for place in places
    )
    return [
        NamedArea(name, metres, has_the_pin=position == 0 and metres <= limit)
        for position, (metres, name) in enumerate(nearest)
    ]


def may_be_cut_short(found: list[Suggestion]) -> bool:
    """Whether the service may know more places than it was allowed to list."""
    return len(found) >= settings("area_check")["results"]


def choose_pin(typed: str, suggestions: list[Suggestion]) -> Pin:
    """The owner types a suggestion's number, or a pin of their own."""
    by_number = {str(number): s.pin for number, s in enumerate(suggestions, start=1)}
    return by_number.get(typed) or parse_pin(typed)
