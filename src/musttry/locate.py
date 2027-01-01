"""Suggest pins for a place by asking Nominatim, OpenStreetMap's search. The owner decides.

The public server's rules are in docs/design.md, section 7. Two of them live here: a question is
sent only once, and requests are at least a second apart.
"""

import os
import time
import tomllib
from typing import Annotated
from uuid import UUID

import httpx
import psycopg
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, TypeAdapter

from musttry.decide import Pin, parse_pin
from musttry.errors import MusttryError
from musttry.gate import CONFIG

CREDIT = "Suggestions © OpenStreetMap contributors, https://www.openstreetmap.org/copyright"
SECONDS_BETWEEN_REQUESTS = 1  # Nominatim's rule, so it isn't a setting
ONE_AT_A_TIME = 7_011  # the lock's number; any fixed one will do
UNREADABLE = "the place search gave a reply that can't be read"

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
    settings = tomllib.loads(CONFIG.read_text(encoding="utf-8"))["nominatim"]
    service = (os.environ.get("MUSTTRY_NOMINATIM_URL") or settings["url"]).rstrip("/")
    question = _question(conn, settings, place, area)
    # Searches take turns until the commit, so two terminals can't ask at once.
    conn.execute("select pg_advisory_xact_lock(%s)", (ONE_AT_A_TIME,))
    saved = conn.execute(
        "select answer from musttry.place_lookups where service = %s and question = %s",
        (service, Jsonb(question)),
    ).fetchone()
    if saved:
        return SUGGESTIONS.validate_python(saved[0]), False
    answer, suggestions = _ask_nominatim(service, settings, question)
    try:
        conn.execute(
            "insert into musttry.place_lookups (service, question, answer, run_id)"
            " values (%s, %s, %s, %s)",
            (service, Jsonb(question), Jsonb(answer), run_id),
        )
    except psycopg.DataError:  # Postgres can't hold some characters that JSON allows
        raise MusttryError(UNREADABLE) from None
    return suggestions, True


def _question(conn: psycopg.Connection, settings: dict, place: str, area: str | None) -> Question:
    """Only the place, its area and the city. A quote or a person must never be sent."""
    region = settings["region"]
    [box] = conn.execute(
        """
        select concat_ws(',', extensions.st_xmin(bounds), extensions.st_ymin(bounds),
            extensions.st_xmax(bounds), extensions.st_ymax(bounds))
        from musttry.regions where region = %s
        """,
        (region,),
    ).fetchone()
    words = [place, area, region.replace("_", " ")]
    return {
        "q": ", ".join(" ".join(part.split()).lower() for part in words if part),
        "viewbox": box,
        "bounded": 1,  # nothing outside the box
        "limit": settings["suggestions"],
        "accept-language": "en",
        "format": "jsonv2",
    }


def _ask_nominatim(
    service: str, settings: dict, question: Question
) -> tuple[list, list[Suggestion]]:
    # Waiting before each request, and not after, holds even if the last run was killed.
    time.sleep(SECONDS_BETWEEN_REQUESTS)
    try:
        reply = httpx.get(
            f"{service}/search",
            params=question,
            headers={"User-Agent": settings["user_agent"]},
            timeout=settings["timeout_seconds"],
        )
    except httpx.HTTPError, httpx.InvalidURL:
        raise MusttryError("the place search can't be reached") from None
    if reply.status_code != httpx.codes.OK:
        raise MusttryError(f"the place search refused, with HTTP status {reply.status_code}")
    try:
        answer = reply.json()
        return answer, SUGGESTIONS.validate_python(answer)
    except ValueError:  # not JSON, or not in the documented shape
        raise MusttryError(UNREADABLE) from None


def choose_pin(typed: str, suggestions: list[Suggestion]) -> Pin:
    """The owner types a suggestion's number, or a pin of their own."""
    if typed.isdecimal() and 1 <= int(typed) <= len(suggestions):
        return suggestions[int(typed) - 1].pin
    return parse_pin(typed)
