"""The quality gate: turn every claim in a saved answer into exactly one Candidate."""

from collections import Counter
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

import psycopg
from psycopg.rows import class_row

from musttry.decide import similar_spots
from musttry.load import Answer, Claim
from musttry.people import STAND_IN
from musttry.replay import Reading, earlier_decisions
from musttry.settings import settings


@dataclass(frozen=True)
class Check:
    name: str
    outcome: Literal["passed", "failed", "skipped"]
    observed: str | None
    allowed: str
    reject_reason: str  # used only if the check failed


def make_candidates(conn: psycopg.Connection, run_id: UUID, answer: Answer) -> Counter[str]:
    """Check every claim and save it as a Candidate. Returns how many new ones got each state.

    A claim that already has a Candidate is left alone, so loading an answer again only
    fills in what is missing.
    """
    [extraction_id, note_text, people] = conn.execute(
        """
        select extraction_id, cleaned_text,
            array(
                select stand_in from musttry.note_people p
                where p.raw_note_id = n.raw_note_id and stand_in is not null
                order by length(stand_in), stand_in
            )
        from musttry.extractions join musttry.raw_notes n using (raw_note_id)
        where raw_note_id = %s and extractor_version = %s
        """,
        (answer.raw_note_id, answer.extractor_version),
    ).fetchone()
    prices = _price_range()
    decisions = earlier_decisions(
        conn, extraction_id, [Reading.of(claim) for claim in answer.items]
    )
    states: Counter[str] = Counter()
    for item_number, claim in enumerate(answer.items, start=1):
        decision = decisions[item_number - 1]
        checks = [
            *check_claim(claim, note_text, people, prices, _criticised_spots(conn, claim)),
            _check_not_decided_before(claim, decision),
        ]
        state, reject_reason = _decide(claim, checks)
        inserted = conn.execute(
            """
            insert into musttry.candidates
                (extraction_id, item_number, state, reject_reason, stand_in, place, area, stance,
                 strength, dishes, price_inr, price_kind, unsure_reason, evidence, landmark,
                 run_id)
            values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            on conflict on constraint one_candidate_per_claim do nothing
            returning candidate_id
            """,
            (
                extraction_id,
                item_number,
                state,
                reject_reason,
                claim.person,
                claim.place,
                claim.area,
                claim.stance,
                claim.strength,
                claim.dishes,
                claim.price_inr,
                claim.price_kind,
                claim.unsure_reason,
                claim.evidence,
                claim.landmark,
                run_id,
            ),
        ).fetchone()
        if inserted is None:
            continue
        states[state] += 1
        with conn.cursor() as cursor:
            cursor.executemany(
                """
                insert into musttry.check_results
                    (candidate_id, check_name, outcome, observed, allowed)
                values (%s, %s, %s, %s, %s)
                """,
                [(inserted[0], c.name, c.outcome, c.observed, c.allowed) for c in checks],
            )
    return states


def _criticised_spots(conn: psycopg.Connection, claim: Claim) -> list[str]:
    """Names of the live Spots that clear Criticism may be about. The owner says which one it is.

    A claim has no pin yet, so only the names are compared.
    """
    if claim.stance != "criticism" or claim.unsure:
        return []
    return [spot.name for spot in similar_spots(conn, claim.place)]


def check_claim(
    claim: Claim, note_text: str, people: list[str], prices: range, criticised: list[str]
) -> list[Check]:
    """Every check on the claim itself runs, so the owner sees all that is wrong.

    The first failure is the reason.
    """
    found = claim.evidence in note_text
    return [
        Check(
            "place_is_named",
            _outcome(claim.place is not None),
            claim.place,
            "any name",
            "no_place_name",
        ),
        Check(
            "evidence_in_note",
            _outcome(found),
            "found" if found else "not found",
            "found",
            "evidence_not_found",
        ),
        Check(
            "person_in_note",
            "skipped" if claim.person is None else _outcome(claim.person in people),
            claim.person,
            ", ".join(people) or "nobody is named",
            "unknown_person",
        ),
        Check(
            "price_in_range",
            "skipped" if claim.price_inr is None else _outcome(claim.price_inr in prices),
            None if claim.price_inr is None else str(claim.price_inr),
            f"{prices.start} to {prices.stop - 1}",
            "price_out_of_range",
        ),
        Check(  # its name is older than letting Criticism of a live Spot pass too (D12)
            "is_a_vouch",
            "skipped" if claim.unsure else _outcome(claim.stance == "vouch" or bool(criticised)),
            f"criticism; live Spots named alike: {', '.join(criticised)}"
            if criticised
            else claim.stance,
            "vouch, or criticism of a place named like a live Spot"
            f" ({settings('match')['least_name_score']} or more)",
            "not_a_vouch",
        ),
        Check(
            "praise_is_strong",
            "skipped"
            if claim.unsure or claim.stance != "vouch"
            else _outcome(claim.strength == "strong"),
            claim.strength,
            "strong",
            "praise_too_weak",
        ),
        Check(  # a Spot is public, and a person's home isn't a landmark
            "landmark_names_nobody",
            "skipped" if claim.landmark is None else _outcome(not STAND_IN.search(claim.landmark)),
            claim.landmark,
            "no person's stand-in",
            "landmark_names_a_person",
        ),
    ]


def _check_not_decided_before(claim: Claim, decided: Reading | None) -> Check:
    """An identical claim doesn't come back to the owner. A different reading does."""
    differs = decided.differing_fields(Reading.of(claim)) if decided else []
    observed = f"differs in {', '.join(differs)}" if differs else "same as the decision"
    return Check(
        "not_decided_before",
        _outcome(bool(differs)) if decided else "skipped",
        observed if decided else None,
        "a new claim, or a different reading",
        "already_decided",
    )


def _outcome(passed: bool) -> Literal["passed", "failed"]:
    return "passed" if passed else "failed"


def _decide(claim: Claim, checks: list[Check]) -> tuple[str, str | None]:
    for check in checks:
        if check.outcome == "failed":
            return "rejected", check.reject_reason
    if claim.stance == "vouch" and not claim.dishes:
        return "needs_dish", None
    return "pending", None


def _price_range() -> range:
    limits = settings("price_inr")
    return range(limits["min"], limits["max"] + 1)


@dataclass(frozen=True)
class Waiting:
    candidate_id: UUID
    state: str
    place: str
    area: str | None
    stance: str
    unsure_reason: str | None


def waiting_candidates(conn: psycopg.Connection) -> list[Waiting]:
    """Every Candidate the owner still has to look at, oldest first."""
    with conn.cursor(row_factory=class_row(Waiting)) as cursor:
        return cursor.execute(
            """
            select candidate_id, state, place, area, stance, unsure_reason
            from musttry.candidates
            where state in ('pending', 'needs_dish')
            order by created_at, extraction_id, item_number
            """
        ).fetchall()


@dataclass(frozen=True)
class Rejected:
    count: int
    reason: str
    description: str


def rejected_counts(conn: psycopg.Connection) -> list[Rejected]:
    """How many Candidates each reason rejected, with the reason in plain words."""
    with conn.cursor(row_factory=class_row(Rejected)) as cursor:
        return cursor.execute(
            """
            select count(*), reason, description
            from musttry.candidates join musttry.reject_reasons on reason = reject_reason
            where state = 'rejected'
            group by reason, description
            order by count(*) desc, reason
            """
        ).fetchall()


def superseded_count(conn: psycopg.Connection) -> int:
    [count] = conn.execute(
        "select count(*) from musttry.candidates where state = 'superseded'"
    ).fetchone()
    return count
