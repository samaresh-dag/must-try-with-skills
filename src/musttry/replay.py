"""Replays: a newer answer about a note takes over from an older one (D16).

It replaces every Candidate the owner hasn't decided. Decided ones stay as they are, and
where the newest reading differs from one, the owner is told.
"""

from collections import defaultdict
from dataclasses import dataclass, fields
from decimal import Decimal
from itertools import groupby
from typing import Self
from uuid import UUID

import psycopg
from psycopg.rows import class_row

from musttry.load import Answer, Claim
from musttry.names import plain


@dataclass(frozen=True)
class Reading:
    """What an answer says one person claims about one place.

    The quote and the landmark aren't compared: other words for them aren't a new claim (D119).
    """

    person: str | None
    place: str | None
    area: str | None
    stance: str
    strength: str | None
    dishes: list[str]
    price_inr: int | Decimal | None
    price_kind: str | None
    unsure: bool

    @classmethod
    def of(cls, claim: Claim) -> Self:
        return cls(**{field.name: getattr(claim, field.name) for field in fields(cls)})

    def is_about_the_same(self, other: Reading) -> bool:
        return self.person == other.person and plain(self.place) == plain(other.place)

    def differing_fields(self, other: Reading) -> list[str]:
        """The fields that differ, ignoring how names are typed and the order of dishes."""
        return [
            field.name
            for field in fields(Reading)
            if _comparable(getattr(self, field.name)) != _comparable(getattr(other, field.name))
        ]


def _comparable(value: object) -> object:
    if isinstance(value, str):
        return plain(value)
    if isinstance(value, list):
        return {plain(name) for name in value}
    return value


@dataclass(frozen=True)
class Claimed:
    """A Candidate, as far as replays care."""

    candidate_id: UUID
    reading: Reading
    state: str
    decided: bool
    reject_reason: str | None


@dataclass(frozen=True)
class Difference:
    decided: Claimed
    newest: Reading | None  # None if the newest answer has no such claim
    changed: list[str]


def lock_note(conn: psycopg.Connection, raw_note_id: UUID) -> None:
    """Make loads of the same note take turns, or each would miss the other's Candidates."""
    conn.execute(
        "select from musttry.raw_notes where raw_note_id = %s for no key update", (raw_note_id,)
    )


def about_to_supersede(conn: psycopg.Connection, answer: Answer) -> list[tuple[str, int]]:
    """Which versions' undecided Candidates this answer would replace, and how many."""
    return conn.execute(
        """
        select extractor_version, count(*)
        from musttry.candidates join musttry.extractions using (extraction_id)
        where raw_note_id = %(note)s and decided_at is null and state <> 'superseded'
            and not exists (
                select from musttry.extractions
                where raw_note_id = %(note)s and extractor_version = %(version)s
            )
        group by extractor_version
        order by extractor_version
        """,
        {"note": answer.raw_note_id, "version": answer.extractor_version},
    ).fetchall()


def supersede_undecided(conn: psycopg.Connection, run_id: UUID, raw_note_id: UUID) -> int:
    """Leave only the note's newest answer with undecided Candidates. Returns how many changed.

    It looks at what is saved, not at what was just loaded, so running it again does nothing.
    """
    return conn.execute(
        """
        with newest as (
            select extraction_id from musttry.extractions
            where raw_note_id = %(note)s
            order by loaded_at desc, extraction_id desc
            limit 1
        )
        update musttry.candidates c
        set state = 'superseded', superseded_by = newest.extraction_id, changed_by_run = %(run)s
        from newest, musttry.extractions e
        where e.extraction_id = c.extraction_id and e.raw_note_id = %(note)s
            and c.extraction_id <> newest.extraction_id
            and c.decided_at is null and c.state <> 'superseded'
        """,
        {"note": raw_note_id, "run": run_id},
    ).rowcount


def earlier_decisions(
    conn: psycopg.Connection, extraction_id: UUID, readings: list[Reading]
) -> list[Reading | None]:
    """For each claim in an answer, what the owner decided about it earlier, if anything.

    An identical claim counts however long ago it was decided, and however often it is repeated.
    """
    [(raw_note_id,)] = conn.execute(
        "select raw_note_id from musttry.extractions where extraction_id = %s", (extraction_id,)
    ).fetchall()
    [answers] = _answers_by_note(conn, raw_note_id)
    ids = [answer_id for answer_id, _ in answers]
    earlier = [claims for _, claims in answers[: ids.index(extraction_id)]]
    decided = _decided(earlier)
    partners = _pair_up(readings, _standing_decisions(earlier))
    return [
        reading if _is_among(reading, decided) else partner and partner.reading
        for reading, partner in zip(readings, partners, strict=True)
    ]


def differences(conn: psycopg.Connection, raw_note_id: UUID | None = None) -> list[Difference]:
    """Where a note's newest answer differs from what the owner decided. For one note, or all.

    A difference is settled once the owner decides the newest reading too, or if the owner
    decided that very reading before.
    """
    found = []
    for answers in _answers_by_note(conn, raw_note_id):
        *earlier, newest = [claims for _, claims in answers]
        decided = _decided(earlier)
        standing = _standing_decisions(earlier)
        partners = _pair_up([claim.reading for claim in newest], standing)
        now = {old.candidate_id: new for new, old in zip(newest, partners, strict=True) if old}
        for old in standing:
            new = now.get(old.candidate_id)
            if new is None:
                found.append(Difference(old, None, []))
            elif not new.decided and not _is_among(new.reading, decided):
                changed = old.reading.differing_fields(new.reading)
                found.append(Difference(old, new.reading, changed))
    return found


def _decided(answers: list[list[Claimed]]) -> list[Claimed]:
    return [claim for claims in answers for claim in claims if claim.decided]


def _is_among(reading: Reading, decisions: list[Claimed]) -> bool:
    return any(not reading.differing_fields(decision.reading) for decision in decisions)


def _standing_decisions(answers: list[list[Claimed]]) -> list[Claimed]:
    """The owner's latest decision about each claim, going through the answers oldest first."""
    standing: list[Claimed] = []
    for claims in answers:
        partners = _pair_up([claim.reading for claim in claims], standing)
        for claim, old in zip(claims, partners, strict=True):
            if claim.decided:
                standing = [kept for kept in standing if kept is not old] + [claim]
    return standing


def _pair_up(readings: list[Reading], decisions: list[Claimed]) -> list[Claimed | None]:
    """Match each claim to the decision about the same person and place, each used only once.

    Identical claims choose first, then those in the same area. Two different areas are two
    branches, so they only match if one of the areas is unknown.
    """
    paired: dict[int, Claimed] = {}
    unused = list(decisions)
    for fits in (
        lambda new, old: not new.differing_fields(old),
        lambda new, old: plain(new.area) == plain(old.area),
        lambda new, old: new.area is None or old.area is None,
    ):
        for position, reading in enumerate(readings):
            if position in paired:
                continue
            for decision in unused:
                if reading.is_about_the_same(decision.reading) and fits(reading, decision.reading):
                    paired[position] = decision
                    unused = [other for other in unused if other is not decision]
                    break
    return [paired.get(position) for position in range(len(readings))]


@dataclass(frozen=True)
class _Row(Reading):
    raw_note_id: UUID
    extraction_id: UUID
    candidate_id: UUID | None  # NULL means the answer has no claims
    state: str | None
    decided: bool
    reject_reason: str | None


type _Answers = list[tuple[UUID, list[Claimed]]]


def _answers_by_note(conn: psycopg.Connection, raw_note_id: UUID | None) -> list[_Answers]:
    """Every answer about a note with its Candidates, oldest first.

    Without a note, all notes that have a decision: the others can't have a difference.
    """
    with conn.cursor(row_factory=class_row(_Row)) as cursor:
        rows = cursor.execute(
            """
            select raw_note_id, extraction_id, candidate_id, state,
                decided_at is not null as decided, reject_reason, stand_in as person,
                place, area, stance, strength, dishes, price_inr, price_kind,
                unsure_reason is not null as unsure
            from musttry.extractions left join musttry.candidates using (extraction_id)
            where raw_note_id = %(note)s
                or %(note)s::uuid is null and raw_note_id in (
                    select raw_note_id
                    from musttry.extractions join musttry.candidates using (extraction_id)
                    where decided_at is not null
                )
            order by loaded_at, extraction_id, item_number
            """,
            {"note": raw_note_id},
        ).fetchall()
    notes: dict[UUID, list[_Row]] = defaultdict(list)
    for row in rows:
        notes[row.raw_note_id].append(row)
    return [
        [
            (extraction_id, [_claimed(row) for row in group if row.candidate_id is not None])
            for extraction_id, group in groupby(note_rows, key=lambda row: row.extraction_id)
        ]
        for note_rows in notes.values()
    ]


def _claimed(row: _Row) -> Claimed:
    reading = Reading(**{field.name: getattr(row, field.name) for field in fields(Reading)})
    return Claimed(row.candidate_id, reading, row.state, row.decided, row.reject_reason)
