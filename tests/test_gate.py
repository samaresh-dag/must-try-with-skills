"""The quality gate: `musttry load` turns every claim into exactly one Candidate.

All notes and answers are invented, and nothing here calls Claude.
"""

import psycopg
import pytest
from psycopg.types.json import Jsonb
from samples import CLAIM, LINK, VERSION, claim, write_answer

MAY_PASS = "vouch, or criticism of a place named like a live Spot (0.5 or more)"
CANDIDATES = "select item_number, state, reject_reason from musttry.candidates order by item_number"


def test_a_good_claim_becomes_a_pending_candidate(musttry, answer_file, query):
    result = musttry("load", answer_file())

    assert result.returncode == 0, result.stderr
    assert query(CANDIDATES) == [(1, "pending", None)]
    assert query(
        "select stand_in, place, area, stance, strength, dishes, price_inr, price_kind,"
        " unsure_reason, evidence, r.command"
        " from musttry.candidates join musttry.pipeline_runs r using (run_id)"
    ) == [
        (
            None,
            "Asha Tiffins",
            "Brookefield",
            "vouch",
            "strong",
            ["Pudi dosa"],
            60,
            "dish",
            None,
            CLAIM["evidence"],
            "load",
        )
    ]


def test_loading_the_same_answer_twice_adds_no_candidates(musttry, answer_file, query):
    musttry("load", answer_file(items=[CLAIM, CLAIM]))
    everything = "select * from musttry.candidates order by item_number"
    before = query(everything)
    result = musttry("load", answer_file(items=[CLAIM, CLAIM]))

    assert result.returncode == 0, result.stderr
    assert len(before) == 2
    assert query(everything) == before


def test_a_vouch_without_a_dish_waits_for_one(musttry, answer_file, query):
    result = musttry("load", answer_file(items=[CLAIM | {"dishes": []}]))

    assert result.returncode == 0, result.stderr
    assert query(CANDIDATES) == [(1, "needs_dish", None)]


def check(query, name, item_number=1):
    [result] = query(
        "select outcome, observed, allowed from musttry.check_results"
        " join musttry.candidates using (candidate_id) where check_name = %s and item_number = %s",
        name,
        item_number,
    )
    return result


@pytest.fixture
def thread_answer(musttry, note, query, passed_version, tmp_path):
    """Write an answer about a note with one named person, PERSON_1."""
    passed_version(VERSION)
    text = "ravi_92: Asha Tiffins, pudi dosa ₹60, worth the walk"
    musttry("ingest", note(text), "--source", LINK, "--people", "ravi_92")
    [(raw_note_id,)] = query("select raw_note_id::text from musttry.raw_notes")

    def write(**changes):
        return write_answer(tmp_path, raw_note_id, items=[claim(**changes)])

    return write


@pytest.mark.parametrize(
    ("changes", "name", "result"),
    [
        ({}, "place_is_named", ("passed", "Asha Tiffins", "any name")),
        ({}, "evidence_in_note", ("passed", "found", "found")),
        ({"person": "PERSON_1"}, "person_in_note", ("passed", "PERSON_1", "PERSON_1")),
        ({"person": None}, "person_in_note", ("skipped", None, "PERSON_1")),
        ({"price_inr": 5}, "price_in_range", ("passed", "5", "5 to 10000")),
        ({"price_inr": 10000}, "price_in_range", ("passed", "10000", "5 to 10000")),
        (
            {"price_inr": None, "price_kind": None},
            "price_in_range",
            ("skipped", None, "5 to 10000"),
        ),
        (
            {},
            "is_a_vouch",
            (
                "passed",
                "vouch",
                MAY_PASS,
            ),
        ),
        ({}, "praise_is_strong", ("passed", "strong", "strong")),
    ],
)
def test_a_claim_that_passes_or_skips_a_check_waits(
    musttry, thread_answer, query, changes, name, result
):
    loaded = musttry("load", thread_answer(**changes))

    assert loaded.returncode == 0, loaded.stderr
    assert query(CANDIDATES) == [(1, "pending", None)]
    assert check(query, name) == result


@pytest.mark.parametrize(
    ("changes", "name", "result", "reason"),
    [
        ({"place": None}, "place_is_named", ("failed", None, "any name"), "no_place_name"),
        (
            {"evidence": "pudi dosa ₹60, worth a walk"},
            "evidence_in_note",
            ("failed", "not found", "found"),
            "evidence_not_found",
        ),
        (
            {"person": "PERSON_2"},
            "person_in_note",
            ("failed", "PERSON_2", "PERSON_1"),
            "unknown_person",
        ),
        ({"price_inr": 4}, "price_in_range", ("failed", "4", "5 to 10000"), "price_out_of_range"),
        (
            {"price_inr": 10001},
            "price_in_range",
            ("failed", "10001", "5 to 10000"),
            "price_out_of_range",
        ),
        (
            {"price_inr": 10**20},
            "price_in_range",
            ("failed", str(10**20), "5 to 10000"),
            "price_out_of_range",
        ),
        (
            {"stance": "criticism", "dishes": []},
            "is_a_vouch",
            (
                "failed",
                "criticism",
                MAY_PASS,
            ),
            "not_a_vouch",
        ),
        (
            {"stance": "neutral", "dishes": []},
            "is_a_vouch",
            (
                "failed",
                "neutral",
                MAY_PASS,
            ),
            "not_a_vouch",
        ),
        (
            {"strength": "weak"},
            "praise_is_strong",
            ("failed", "weak", "strong"),
            "praise_too_weak",
        ),
        (
            {"strength": "weak", "dishes": []},
            "praise_is_strong",
            ("failed", "weak", "strong"),
            "praise_too_weak",
        ),
    ],
)
def test_a_claim_that_fails_a_check_is_rejected_with_its_reason(
    musttry, thread_answer, query, changes, name, result, reason
):
    loaded = musttry("load", thread_answer(**changes))

    assert loaded.returncode == 0, loaded.stderr
    assert query(CANDIDATES) == [(1, "rejected", reason)]
    assert check(query, name) == result


@pytest.mark.parametrize("stance", ["criticism", "neutral"])
def test_an_unsure_claim_waits_with_its_reason_whatever_its_stance(
    musttry, thread_answer, query, stance
):
    unsure = {"unsure": True, "unsure_reason": "It may be sarcasm"}
    musttry("load", thread_answer(stance=stance, dishes=[], **unsure))

    assert query(CANDIDATES) == [(1, "pending", None)]
    assert query("select unsure_reason from musttry.candidates") == [("It may be sarcasm",)]
    assert check(query, "is_a_vouch") == (
        "skipped",
        stance,
        MAY_PASS,
    )


def test_being_unsure_does_not_excuse_a_false_quote(musttry, thread_answer, query):
    unsure = {"unsure": True, "unsure_reason": "It may be sarcasm"}
    musttry("load", thread_answer(evidence="never said", **unsure))

    assert query(CANDIDATES) == [(1, "rejected", "evidence_not_found")]


def test_every_check_is_saved_even_when_the_first_one_fails(musttry, thread_answer, query):
    wrong = {"place": None, "evidence": "never said", "price_inr": 560066, "person": "PERSON_9"}
    musttry("load", thread_answer(**wrong, stance="neutral"))

    assert query(CANDIDATES) == [(1, "rejected", "no_place_name")]
    assert query("select outcome, count(*) from musttry.check_results group by 1 order by 1") == [
        ("failed", 5),
        ("skipped", 2),  # only a Vouch has praise to weigh, and nothing was decided before
    ]


MIXED = [
    CLAIM,
    CLAIM | {"dishes": []},
    CLAIM | {"price_inr": 560066},
    CLAIM | {"person": "PERSON_1"},
    claim(stance="neutral", unsure=True, unsure_reason="It may be sarcasm"),
]


def test_every_claim_ends_as_exactly_one_candidate(musttry, answer_file, query):
    result = musttry("load", answer_file(items=MIXED))

    assert query(CANDIDATES) == [
        (1, "pending", None),
        (2, "needs_dish", None),
        (3, "rejected", "price_out_of_range"),
        (4, "rejected", "unknown_person"),
        (5, "pending", None),
    ]
    assert "5 new Candidates: 2 pending, 1 waiting for a dish, 2 rejected" in result.stdout
    assert query("select counts from musttry.pipeline_runs where command = 'load'") == [
        (
            {
                "saved": 1,
                "duplicate": 0,
                "claims": 5,
                "candidates": 5,
                "pending": 2,
                "needs_dish": 1,
                "rejected": 2,
                "superseded": 0,
                "differences": 0,
            },
        )
    ]


def test_an_answer_saved_before_the_gate_existed_gets_its_candidates(
    musttry, note_id, answer_file, query, database_url
):
    with psycopg.connect(database_url) as conn:
        conn.execute(
            "insert into musttry.extractions (raw_note_id, extractor_version, answer, run_id)"
            " select %s, %s, %s, run_id from musttry.pipeline_runs limit 1",
            (note_id, VERSION, Jsonb({"items": [CLAIM]})),
        )
    result = musttry("load", answer_file())

    assert result.returncode == 0, result.stderr
    assert "already saved" in result.stdout
    assert "1 new Candidate: 1 pending" in result.stdout
    assert query(CANDIDATES) == [(1, "pending", None)]


@pytest.mark.parametrize(
    "statement",
    [
        "update musttry.candidates set state = 'rejected'",
        "update musttry.candidates set state = 'rejected', reject_reason = 'made_up'",
        "update musttry.candidates set reject_reason = 'not_a_vouch'",
        "update musttry.candidates set place = null",
        "update musttry.candidates set dishes = '{}'",
        "update musttry.candidates set state = 'needs_dish'",
        "update musttry.candidates set dishes = '{\"\"}'",
        "update musttry.candidates set dishes = '{Pudi dosa,\" \"}'",
        "update musttry.candidates set dishes = '{NULL}'",
        "update musttry.candidates set strength = 'good'",
        "update musttry.candidates set stance = 'criticism'",
    ],
)
def test_the_database_refuses_a_candidate_that_breaks_the_rules(
    musttry, answer_file, database_url, statement
):
    musttry("load", answer_file())

    with psycopg.connect(database_url) as conn, pytest.raises(psycopg.errors.IntegrityError):
        conn.execute(statement)


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"evidence": "never said", "person": "PERSON_9"}, "evidence_not_found"),
        ({"person": "PERSON_9", "price_inr": 560066}, "unknown_person"),
        ({"price_inr": 560066, "stance": "neutral"}, "price_out_of_range"),
    ],
)
def test_the_first_failure_is_the_reason(musttry, thread_answer, query, changes, reason):
    musttry("load", thread_answer(**changes))

    assert query(CANDIDATES) == [(1, "rejected", reason)]


@pytest.mark.parametrize(
    "evidence", ["Pudi dosa ₹60", "pudi  dosa ₹60", "pudi dosa ₹60 worth the walk"]
)
def test_a_quote_that_is_only_close_is_not_word_for_word(musttry, thread_answer, query, evidence):
    musttry("load", thread_answer(evidence=evidence))

    assert query(CANDIDATES) == [(1, "rejected", "evidence_not_found")]


def test_a_person_from_another_note_is_unknown(musttry, thread_answer, note, query):
    text = "ravi_92: try Malli Mane. meera_k: agreed!"
    musttry("ingest", note(text), "--source", LINK, "--people", "ravi_92,meera_k")
    assert query("select count(*) from musttry.note_people where stand_in = 'PERSON_2'") == [(1,)]
    musttry("load", thread_answer(person="PERSON_2"))

    assert query(CANDIDATES) == [(1, "rejected", "unknown_person")]
    assert check(query, "person_in_note") == ("failed", "PERSON_2", "PERSON_1")


def test_each_version_of_an_answer_gets_its_own_candidates(
    musttry, answer_file, query, passed_version
):
    newer = "claude-opus-5-6@skill-v2"
    passed_version(newer)
    musttry("load", answer_file())
    musttry("load", answer_file(extractor_version=newer, items=[CLAIM, CLAIM]))

    assert query(
        "select extractor_version, count(*) from musttry.candidates"
        " join musttry.extractions using (extraction_id) group by 1 order by 1"
    ) == [(VERSION, 1), (newer, 2)]


def test_an_unsure_vouch_without_a_dish_waits_for_one_and_keeps_its_reason(
    musttry, thread_answer, query
):
    musttry("load", thread_answer(dishes=[], unsure=True, unsure_reason="It may be sarcasm"))

    assert query("select state, unsure_reason from musttry.candidates") == [
        ("needs_dish", "It may be sarcasm")
    ]


@pytest.mark.parametrize("reason", ["not_a_vouch", "praise_too_weak"])
def test_the_database_refuses_to_reject_an_unsure_claim_on_what_is_unclear(
    musttry, thread_answer, database_url, reason
):
    musttry("load", thread_answer(unsure=True, unsure_reason="It may be sarcasm"))

    with psycopg.connect(database_url) as conn, pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            "update musttry.candidates set state = 'rejected', reject_reason = %s", (reason,)
        )


@pytest.mark.parametrize(
    "statement",
    [
        "update musttry.check_results set outcome = 'passed'",
        "delete from musttry.check_results",
        "truncate musttry.check_results",
    ],
)
def test_the_database_refuses_to_change_a_check_result(
    musttry, answer_file, database_url, statement
):
    musttry("load", answer_file())

    with psycopg.connect(database_url) as conn, pytest.raises(psycopg.errors.RestrictViolation):
        conn.execute(statement)


def test_an_unsure_vouch_with_weak_praise_waits(musttry, thread_answer, query):
    musttry("load", thread_answer(strength="weak", unsure=True, unsure_reason="Faint praise"))

    assert query("select state, strength, unsure_reason from musttry.candidates") == [
        ("pending", "weak", "Faint praise")
    ]
    assert check(query, "praise_is_strong") == ("skipped", "weak", "strong")
