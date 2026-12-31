"""Save Claude's answer about a note, after checking that it has the agreed format."""

import json
from pathlib import Path
from typing import Annotated, Literal, Self
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError, model_validator

from musttry.errors import MusttryError


def _filled_in(text: str) -> str:
    if not text.strip():
        raise ValueError("an unknown value is null, never blank")
    if "\x00" in text:
        raise ValueError("Postgres can't store a NUL character")
    return text


FilledText = Annotated[str, AfterValidator(_filled_in)]
StandIn = Annotated[str, Field(pattern=r"^PERSON_[1-9][0-9]*$")]
Stance = Literal["vouch", "criticism", "neutral"]
Strength = Literal["strong", "weak"]


class Strict(BaseModel):
    """Every field must be there with the right type: a gap is written as null, not left out."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Claim(Strict):
    person: StandIn | None
    place: FilledText | None
    area: FilledText | None
    stance: Stance
    strength: Strength | None
    dishes: list[FilledText]
    price_inr: int | None
    price_kind: Literal["dish", "per_person", "for_two"] | None
    unsure: bool
    unsure_reason: FilledText | None
    evidence: FilledText

    @model_validator(mode="after")
    def _agrees_with_itself(self) -> Self:
        if (self.stance == "vouch") != (self.strength is not None):
            raise ValueError("a claim has a strength exactly when it is a vouch")
        if self.unsure != (self.unsure_reason is not None):
            raise ValueError("a claim has a reason exactly when it is unsure")
        if self.price_kind is not None and self.price_inr is None:
            raise ValueError("a price kind needs a price")
        return self


class Answer(Strict):
    raw_note_id: UUID
    extractor_version: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9.-]*@[a-z0-9][a-z0-9.-]*$")]
    items: list[Claim]

    @property
    def model(self) -> str:
        return self.extractor_version.partition("@")[0]


def read_answer(path: Path) -> Answer:
    try:
        content = path.read_bytes()
        answer = Answer.model_validate_json(content)
    except FileNotFoundError:
        raise MusttryError("the answer file doesn't exist") from None
    except OSError:
        raise MusttryError("the answer file can't be read") from None
    except ValidationError as error:
        raise MusttryError(_what_is_wrong(error)) from None
    json.loads(content, object_pairs_hook=refuse_repeats)
    if path.stem != str(answer.raw_note_id):
        raise MusttryError("the answer's raw_note_id doesn't match its file name")
    return answer


def refuse_repeats(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """JSON readers quietly keep the last copy of a repeated field, and lose the others."""
    fields = dict(pairs)
    if len(fields) < len(pairs):
        raise MusttryError("the file has the same field twice")
    return fields


def _what_is_wrong(error: ValidationError) -> str:
    """Say where the first problem is, without repeating anything from the file."""
    first = error.errors()[0]
    if first["type"] == "json_invalid":
        return "the answer file isn't valid JSON"
    ours = Answer.model_fields.keys() | Claim.model_fields.keys()
    position = []
    for part in first["loc"]:
        if isinstance(part, int):
            # Numbers count claims, then dishes within a claim.
            position.append(f"{'dish' if 'dishes' in position else 'claim'} {part + 1}")
        else:  # a field we don't know could be anything, even a person's name
            position.append(part if part in ours else "unknown field")
    where = ", ".join(position) or "the whole file"
    return f"the answer isn't in the agreed format; look at: {where}"


def save_answer(conn: psycopg.Connection, run_id: UUID, answer: Answer) -> bool:
    """Save the answer. Returns False if the same one was already there."""
    content = Jsonb(answer.model_dump(mode="json", include={"items"}))
    try:
        # The default, now(), is when the transaction began. That can be before another load
        # of this note finished, and the answer saved last has to be the newest.
        inserted = conn.execute(
            """
            insert into musttry.extractions
                (raw_note_id, extractor_version, answer, run_id, loaded_at)
            values (%s, %s, %s, %s, clock_timestamp())
            on conflict on constraint one_answer_per_version do nothing
            returning extraction_id
            """,
            (answer.raw_note_id, answer.extractor_version, content, run_id),
        ).fetchone()
    except psycopg.errors.ForeignKeyViolation:
        raise MusttryError("the note this answer is about isn't in the database") from None
    if inserted is not None:
        return True
    [same] = conn.execute(
        """
        select answer = %s from musttry.extractions
        where raw_note_id = %s and extractor_version = %s
        """,
        (content, answer.raw_note_id, answer.extractor_version),
    ).fetchone()
    if not same:
        raise MusttryError(
            "a different answer from this version is already saved for this note, and it stays. "
            "If the skill changed, give it a new version"
        )
    return False
