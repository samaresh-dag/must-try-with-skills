"""Score an extractor version on notes the owner has labelled by hand (D17, D41).

The labelled notes and Claude's answers to them stay in files outside the repo and the
database. Only the score is saved, and `load` accepts a version once its score passes.
"""

import hashlib
import json
import math
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Self
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb
from pydantic import Field, TypeAdapter, ValidationError, model_validator

from musttry.errors import MusttryError
from musttry.load import (
    Answer,
    Claim,
    FilledText,
    Stance,
    StandIn,
    Strength,
    Strict,
    read_answer,
    refuse_repeats,
)

RUNS = 3
SMALLEST_TEST_SET = 21  # labelled mentions (D41); a pass on fewer would mean little
Z_95 = 1.96  # how many standard errors a 95% range reaches on each side

Spellings = Annotated[list[FilledText], Field(min_length=1)]


class Mention(Strict):
    """What a person says about a place, as the owner read it.

    Places and dishes list every spelling the owner accepts; a NULL place is one the note
    never names. A NULL stance means the owner hasn't labelled this mention, so finding it is
    neither right nor wrong. A Vouch with a NULL strength is one the owner couldn't call.
    """

    person: StandIn | None
    place: Spellings | None
    area: FilledText | None
    stance: Stance | None
    strength: Strength | None
    dishes: list[Spellings]
    price_inr: int | None

    @model_validator(mode="after")
    def _agrees_with_itself(self) -> Self:
        if self.strength is not None and self.stance != "vouch":
            raise ValueError("only a vouch has a strength")
        spellings = [name for dish in self.dishes for name in {_plain(s) for s in dish}]
        if len(set(spellings)) < len(spellings):
            raise ValueError("a spelling belongs to one dish, or the order would change the score")
        return self


class LabelledNote(Strict):
    note_id: UUID
    name: FilledText
    place_given: bool  # the place's name is written above the text, so finding it is easy
    mentions: list[Mention]


@dataclass(frozen=True)
class TestSet:
    __test__ = False  # not a pytest class, whatever its name suggests

    notes: list[LabelledNote]
    texts: dict[UUID, str]

    @property
    def mentions(self) -> int:
        return sum(m.stance is not None for note in self.notes for m in note.mentions)

    @property
    def without_strength(self) -> int:
        """Vouches whose strength the owner couldn't call, or forgot to."""
        return sum(
            m.stance == "vouch" and m.strength is None for note in self.notes for m in note.mentions
        )

    @property
    def test_set_hash(self) -> str:
        return _hash(
            {
                str(note.note_id): [self.texts[note.note_id], note.model_dump(mode="json")]
                for note in self.notes
            }
        )


@dataclass(frozen=True)
class Tally:
    """So many out of so many."""

    hits: int
    total: int

    @property
    def share(self) -> float | None:
        """NULL when there was nothing to measure, which is neither 0% nor 100%."""
        return self.hits / self.total if self.total else None

    @property
    def error_range(self) -> tuple[float, float] | None:
        """Where the true share plausibly lies: the 95% Wilson interval.

        Unlike the usual plus-or-minus, it still makes sense for 21 out of 21.
        """
        if self.share is None:
            return None
        spread = Z_95**2 / self.total
        middle = (self.share + spread / 2) / (1 + spread)
        reach = math.sqrt(self.share * (1 - self.share) * spread + spread**2 / 4) / (1 + spread)
        return max(0.0, middle - reach), min(1.0, middle + reach)


@dataclass(frozen=True)
class Measure:
    name: str
    title: str
    pass_mark: float | None  # NULL: reported, but doesn't decide anything
    lower_is_better: bool = False


MEASURES = [
    Measure("place_precision", "Place precision", 0.90),
    Measure("place_recall", "Place recall", 0.80),
    Measure("stance_right", "Stance is right", 0.85),
    Measure("strong_kept", "Strong Vouches not lost as weak", 0.90),
    Measure("strength_right", "Strength is right", 0.80),
    Measure("dish_precision", "Dish precision", 0.80),
    Measure("evidence_in_note", "Evidence is word for word", 1.0),
    Measure("invented_prices", "Invented prices", 0.0, lower_is_better=True),
    Measure("place_precision_not_given", "Place precision, name not given", None),
    Measure("place_recall_not_given", "Place recall, name not given", None),
]


@dataclass(frozen=True)
class Result:
    """One measure across the runs, judged by the worst of them."""

    measure: Measure
    runs: list[Tally]

    @property
    def worst(self) -> Tally:
        def badness(tally: Tally) -> tuple[float, int]:
            if tally.share is None:  # nothing to measure can't count as good
                return math.inf, 0
            share = tally.share if self.measure.lower_is_better else -tally.share
            return share, -tally.total  # equal shares: the one resting on less is worse

        return max(self.runs, key=badness)

    @property
    def spread(self) -> tuple[float, float] | None:
        shares = [tally.share for tally in self.runs if tally.share is not None]
        return (min(shares), max(shares)) if shares else None

    @property
    def passed(self) -> bool | None:
        if self.measure.pass_mark is None:
            return None
        if self.worst.share is None:
            return False
        if self.measure.lower_is_better:
            return self.worst.share <= self.measure.pass_mark
        return self.worst.share >= self.measure.pass_mark

    def as_json(self) -> dict[str, object]:
        return {
            "name": self.measure.name,
            "pass_mark": self.measure.pass_mark,
            "lower_is_better": self.measure.lower_is_better,
            "passed": self.passed,
            "runs": [{"hits": tally.hits, "total": tally.total} for tally in self.runs],
            "worst": self.worst.share,
            "error_range": self.worst.error_range,
            "spread": self.spread,
        }


@dataclass(frozen=True)
class Score:
    extractor_version: str
    mentions: int
    without_strength: int
    results: list[Result]
    disagreements: list[str]  # quotes notes and labels: for the owner's screen only
    test_set_hash: str
    answers_hash: str
    answers_by_note: dict[str, str]  # fingerprints of a note's text and of its 3 answers

    @property
    def passed(self) -> bool:
        return all(result.passed is not False for result in self.results)


def read_test_set(folder: Path) -> TestSet:
    try:
        labels = (folder / "labels.json").read_bytes()
        notes = TypeAdapter(list[LabelledNote]).validate_json(labels)
        json.loads(labels, object_pairs_hook=refuse_repeats)
        texts = {
            note.note_id: (folder / "notes" / f"{note.note_id}.txt").read_text(encoding="utf-8")
            for note in notes
        }
    except FileNotFoundError:
        raise MusttryError("the test set needs labels.json and one text file per note") from None
    except OSError, UnicodeDecodeError:
        raise MusttryError("the test set can't be read") from None
    except ValidationError as error:
        first = error.errors()[0]["loc"]
        note = f"note {first[0] + 1}" if first and isinstance(first[0], int) else "the whole file"
        raise MusttryError(f"labels.json isn't in the agreed format; look at: {note}") from None
    if len(texts) < len(notes):
        raise MusttryError("labels.json has the same note twice")
    test_set = TestSet(notes, texts)
    if test_set.mentions < SMALLEST_TEST_SET:
        raise MusttryError(
            f"the test set has {test_set.mentions} labelled mentions, and needs at least "
            f"{SMALLEST_TEST_SET}"
        )
    return test_set


def score_runs(test_set: TestSet, folders: list[Path]) -> Score:
    runs = [_read_run(test_set, folder, n) for n, folder in enumerate(folders, start=1)]
    versions = {answer.extractor_version for run in runs for answer in run.values()}
    if len(versions) > 1:
        raise MusttryError("the answers come from more than one extractor version")

    disagreements: list[str] = []
    tallies = [
        _score_run(test_set, run, f"run {n}", disagreements) for n, run in enumerate(runs, start=1)
    ]
    # Sorted, so that naming the same three runs in another order is the same score.
    answers = sorted(
        _hash({str(note_id): answer.model_dump(mode="json") for note_id, answer in run.items()})
        for run in runs
    )
    # Each claim quotes the note and explains its doubts in Claude's own words, so three real
    # runs over a whole test set don't come out the same.
    if len(set(answers)) < len(answers):
        raise MusttryError("two runs hold exactly the same answers; was one given or copied twice?")
    return Score(
        extractor_version=versions.pop(),
        mentions=test_set.mentions,
        without_strength=test_set.without_strength,
        results=[Result(m, [run[m.name] for run in tallies]) for m in MEASURES],
        disagreements=disagreements,
        test_set_hash=test_set.test_set_hash,
        answers_hash=_hash(answers),
        answers_by_note={
            _hash(text): _hash(sorted(_hash(run[note_id].model_dump(mode="json")) for run in runs))
            for note_id, text in test_set.texts.items()
        },
    )


def _read_run(test_set: TestSet, folder: Path, number: int) -> dict[UUID, Answer]:
    answers = {}
    for position, note in enumerate(test_set.notes, start=1):
        try:
            answers[note.note_id] = read_answer(folder / f"{note.note_id}.json")
        except MusttryError as error:
            raise MusttryError(f"run {number}, note {position}: {error}") from None
    return answers


def _score_run(
    test_set: TestSet, answers: dict[UUID, Answer], run: str, disagreements: list[str]
) -> dict[str, Tally]:
    hits = dict.fromkeys((measure.name for measure in MEASURES), 0)
    totals = dict(hits)

    def count(measure: str, right: bool) -> None:
        hits[measure] += right
        totals[measure] += 1

    for note in test_set.notes:

        def disagree(what: str, where: str = f"{run}, {note.name}") -> None:
            disagreements.append(f"{where}: {what}")

        def count_place(measure: str, right: bool, given: bool = note.place_given) -> None:
            count(measure, right)
            if not given:
                count(f"{measure}_not_given", right)

        claims = answers[note.note_id].items
        pairs = _pair_up(claims, note.mentions)
        for claim, mention in pairs:
            quoted = claim.evidence in test_set.texts[note.note_id]
            count("evidence_in_note", quoted)
            if not quoted:
                disagree(f"quote isn't in the note: {claim.evidence}")
            if mention is not None and mention.stance is None:
                continue  # the owner hasn't labelled it, so there is nothing to compare with

            count_place("place_precision", mention is not None)
            if mention is None:
                disagree(f"place isn't in the labels: {claim.place} ({claim.person or 'unnamed'})")
            else:
                unsure = " (unsure)" if claim.unsure else ""
                count("stance_right", claim.stance == mention.stance)
                if claim.stance != mention.stance:
                    disagree(f"{claim.place}: {claim.stance}{unsure}, labelled {mention.stance}")
                elif mention.strength is not None:  # so both are Vouches
                    right = claim.strength == mention.strength
                    count("strength_right", right)
                    if mention.strength == "strong":
                        # The owner sees an unsure claim whatever its strength, so it isn't lost.
                        count("strong_kept", right or claim.unsure)
                    if not right:
                        disagree(
                            f"{claim.place}: {claim.strength}{unsure}, labelled {mention.strength}"
                        )

            # A dish or price at a place that isn't in the labels can't be right either.
            unused = list(mention.dishes) if mention else []
            for dish in claim.dishes:
                match = next((d for d in unused if _same_name(dish, d)), None)
                if match is not None:
                    unused.remove(match)  # listing one dish twice doesn't earn two points
                else:
                    disagree(f"{claim.place}: dish isn't in the labels: {dish}")
                count("dish_precision", match is not None)
            labelled_price = mention.price_inr if mention else None
            invented = claim.price_inr is not None and claim.price_inr != labelled_price
            count("invented_prices", invented)
            if invented:
                disagree(f"{claim.place}: price {claim.price_inr}, labelled {labelled_price}")

        found = {id(mention) for _, mention in pairs}
        for mention in note.mentions:
            if mention.stance is not None:
                count_place("place_recall", id(mention) in found)
                if id(mention) not in found:
                    disagree(
                        f"missed: {(mention.place or [None])[0]} ({mention.person or 'unnamed'})"
                    )

    return {name: Tally(hits[name], totals[name]) for name in hits}


def _pair_up(claims: list[Claim], mentions: list[Mention]) -> list[tuple[Claim, Mention | None]]:
    """Match each claim to the mention it is about: same person, same place, used only once.

    Two branches share a name, so claims whose area also agrees choose first.
    """
    paired: dict[int, Mention] = {}
    unused = list(mentions)
    for area_must_agree in (True, False):
        for position, claim in enumerate(claims):
            if position in paired:
                continue
            for mention in unused:
                if (
                    claim.person == mention.person
                    and _same_name(claim.place, mention.place)
                    and (not area_must_agree or _plain(claim.area) == _plain(mention.area))
                ):
                    paired[position] = mention
                    unused = [other for other in unused if other is not mention]
                    break
    return [(claim, paired.get(position)) for position, claim in enumerate(claims)]


def _same_name(name: str | None, accepted: Iterable[str] | None) -> bool:
    if name is None or accepted is None:
        return name is accepted
    return _plain(name) in {_plain(spelling) for spelling in accepted}


def _plain(text: str | None) -> str | None:
    """Ignore capitals, accents, spacing, punctuation and other symbols. Spelling still counts."""
    if text is None:
        return None
    text = unicodedata.normalize("NFKD", text).casefold()
    text = re.sub("[\u0300-\u036f]", "", text)  # accents, so "Café" is also "Cafe"
    text = unicodedata.normalize("NFC", text)
    # Letters, their marks (Kannada vowels are marks) and digits stay.
    kept = "".join(c for c in text if unicodedata.category(c)[0] in "LMN")
    # A name made only of symbols would be left empty, and match any other such name.
    return kept or text


def _hash(value: object) -> str:
    text = json.dumps(value, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()


def save_score(conn: psycopg.Connection, run_id: UUID, score: Score) -> bool:
    """Save the score. Returns False if the same one was already there."""
    conn.execute("lock table musttry.extractor_scores in share row exclusive mode")
    earlier = conn.execute(
        """
        select test_set_hash, answers_hash, results -> 'answers_by_note'
        from musttry.extractor_scores
        where extractor_version = %s order by scored_at desc
        """,
        (score.extractor_version,),
    ).fetchall()
    if any(_has_other_answers(score, answers, by_note) for _, answers, by_note in earlier):
        raise MusttryError(
            "other runs of this version were already scored on these notes, and the first ones "
            "count. If the skill changed, give it a new version"
        )
    # Only the newest score counts, so going back to older labels has to be saved again.
    if earlier and earlier[0][:2] == (score.test_set_hash, score.answers_hash):
        return False
    results = {
        "answers_by_note": score.answers_by_note,
        "measures": [result.as_json() for result in score.results],
    }
    conn.execute(
        """
        insert into musttry.extractor_scores
            (extractor_version, test_set_hash, answers_hash, mentions, passed, results, run_id)
        values (%s, %s, %s, %s, %s, %s, %s)
        """,
        (
            score.extractor_version,
            score.test_set_hash,
            score.answers_hash,
            score.mentions,
            score.passed,
            Jsonb(results),
            run_id,
        ),
    )
    return True


def _has_other_answers(score: Score, answers_hash: str, by_note: dict[str, str]) -> bool:
    """Notes may be added or taken out, but a note keeps the answers it was first scored with."""
    if by_note == score.answers_by_note:  # the same answers, unless some moved to another run
        return answers_hash != score.answers_hash
    return any(
        score.answers_by_note.get(note, answers) != answers for note, answers in by_note.items()
    )


def refuse_unless_passed(conn: psycopg.Connection, extractor_version: str) -> None:
    newest = conn.execute(
        """
        select passed from musttry.extractor_scores
        where extractor_version = %s order by scored_at desc limit 1
        """,
        (extractor_version,),
    ).fetchone()
    if newest is None:
        raise MusttryError("this extractor version has no score yet; run `musttry score` first")
    if newest == (False,):
        raise MusttryError("this extractor version didn't pass its score, so it can't be used")
