"""Criticism of a live Spot is kept privately, as a reason to re-check it. All is invented."""

import psycopg
import pytest
from samples import OTHER_LINK, PIN, VERSION, claim, write_answer

BAD = {"stance": "criticism", "dishes": [], "price_inr": None, "price_kind": None}
UNSURE = {"unsure": True, "unsure_reason": "It may be sarcasm"}
STATE = (
    "select state, reject_reason, spot_id is not null from musttry.candidates"
    " where candidate_id::text = %s"
)
EVERYTHING = (
    "select (select count(*) from musttry.spots), (select count(*) from musttry.vouches),"
    " (select count(*) from musttry.spot_events),"
    " (select count(*) from musttry.candidates where state = 'flagged')"
)


@pytest.fixture
def criticism(live_spot, claims):
    """Load a Criticism from another source, and return its Candidate's ID."""

    def load(**changes):
        return claims(claim(**BAD | changes), source=OTHER_LINK)[0]

    return load


def is_a_vouch(query, candidate_id):
    return query(
        "select outcome, observed, allowed from musttry.check_results"
        " where check_name = 'is_a_vouch' and candidate_id::text = %s",
        candidate_id,
    )


@pytest.mark.parametrize(
    ("place", "known"),
    [
        ("Asha Tiffins", True),
        ("ASHA tiffin room", True),
        ("Malli Mane", False),
    ],
)
def test_only_criticism_of_a_live_spot_waits_for_the_owner(criticism, query, place, known):
    candidate_id = criticism(place=place)

    allowed = "vouch, or criticism of a place named like a live Spot (0.5 or more)"
    if known:
        assert query(STATE, candidate_id) == [("pending", None, False)]
        assert is_a_vouch(query, candidate_id) == [
            ("passed", "criticism; live Spots named alike: Asha Tiffins", allowed)
        ]
    else:
        assert query(STATE, candidate_id) == [("rejected", "not_a_vouch", False)]
        assert is_a_vouch(query, candidate_id) == [("failed", "criticism", allowed)]


def test_criticism_of_a_closed_spot_is_rejected(musttry, live_spot, criticism, query):
    musttry("close", live_spot)

    assert query(STATE, criticism()) == [("rejected", "not_a_vouch", False)]


def test_a_neutral_claim_about_a_live_spot_is_still_rejected(criticism, query):
    assert query(STATE, criticism(stance="neutral")) == [("rejected", "not_a_vouch", False)]


def test_status_tells_criticism_from_a_vouch(musttry, criticism):
    criticism()

    assert "Asha Tiffins, Brookefield (criticism)" in musttry("status").stdout


def test_confirmed_criticism_is_kept_privately_against_the_spot(
    musttry, criticism, live_spot, query
):
    candidate_id = criticism(evidence="the dosa was soggy twice")
    result = musttry("recheck", candidate_id, answer="1\ny\n")

    assert result.returncode == 0, result.stderr
    assert "1. Asha Tiffins, Brookefield" in result.stdout
    assert query(
        "select state, spot_id::text, decided_at is not null, r.command from musttry.candidates"
        " join musttry.pipeline_runs r on r.run_id = changed_by_run"
        " where candidate_id::text = %s",
        candidate_id,
    ) == [("flagged", live_spot, True, "recheck")]
    shown = musttry("spots").stdout
    assert "1 Voucher" in shown  # it isn't a Vouch
    assert 'Re-check: "the dosa was soggy twice"' in shown
    assert "the dosa was soggy twice" in musttry("close", live_spot, answer="n\n").stdout


def test_criticism_is_recorded_with_before_and_after(musttry, criticism, query):
    candidate_id = criticism()
    musttry("recheck", candidate_id, answer="1\ny\n")

    assert query(
        "select event_type, candidate_id::text, before -> 'criticisms', after -> 'criticisms'"
        " from musttry.spot_events order by event_id desc limit 1"
    ) == [("flagged_recheck", candidate_id, [], [candidate_id])]


@pytest.mark.parametrize("answer", ["", "y\n", "2\ny\n", "new\ny\n", "1\n", "1\nn\n"])
def test_nothing_is_kept_without_a_clear_yes(musttry, criticism, query, answer):
    candidate_id = criticism()
    result = musttry("recheck", candidate_id, answer=answer)

    assert result.returncode == 1
    assert "nothing was saved" in result.stderr
    assert query(STATE, candidate_id) == [("pending", None, False)]
    assert query(EVERYTHING) == [(1, 1, 1, 0)]


def test_keeping_the_same_criticism_twice_changes_nothing(musttry, criticism, query):
    candidate_id = criticism()
    musttry("recheck", candidate_id, answer="1\ny\n")
    result = musttry("recheck", candidate_id, answer="")

    assert result.returncode == 0, result.stderr
    assert "Nothing changed" in result.stdout
    assert query(EVERYTHING) == [(1, 1, 2, 1)]


def test_the_owner_chooses_which_branch_it_is_about(musttry, claims, review, live_spot, query):
    there, about = claims(claim(area="Kadugodi"), claim(**BAD, area="Kadugodi"), source=OTHER_LINK)
    review(there, "12.9986,77.7610")
    [(other_spot,)] = query(
        "select spot_id::text from musttry.candidates where candidate_id::text = %s", there
    )
    shown = musttry("recheck", about, answer="").stdout
    number = 1 if "1. Asha Tiffins, Kadugodi" in shown else 2
    result = musttry("recheck", about, answer=f"{number}\ny\n")

    assert result.returncode == 0, result.stderr
    assert query(
        "select spot_id::text from musttry.candidates where candidate_id::text = %s", about
    ) == [(other_spot,)]


def test_criticism_is_refused_once_its_spot_has_closed(musttry, criticism, live_spot, query):
    candidate_id = criticism()
    musttry("close", live_spot)
    result = musttry("recheck", candidate_id, answer="1\ny\n")

    assert result.returncode == 1
    assert "no live Spot" in result.stderr
    assert query(STATE, candidate_id) == [("pending", None, False)]
    assert musttry("reject", candidate_id, "closed_down").returncode == 0


def test_criticism_can_never_go_live_as_a_vouch(musttry, criticism, nominatim, database_url, query):
    candidate_id = criticism()
    result = musttry("review", candidate_id, answer=f"{PIN}\n1\ny\n")

    assert result.returncode == 1
    assert "musttry recheck" in result.stderr
    assert nominatim.requests == []
    for call in (
        "select musttry.approve_new(%s, 12.9661, 77.7169, '{Vada}', run_id) from musttry.spots",
        "select musttry.approve_match(%s, spot_id, '{Vada}', run_id) from musttry.spots",
    ):
        with psycopg.connect(database_url) as conn, pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(call, (candidate_id,))
    assert query(EVERYTHING) == [(1, 1, 1, 0)]


def test_a_clear_vouch_cannot_be_kept_as_criticism(musttry, claims, live_spot, query):
    [vouch] = claims(claim(), source=OTHER_LINK)
    result = musttry("recheck", vouch, answer="1\ny\n")

    assert result.returncode == 1
    assert "Vouch" in result.stderr
    assert query(STATE, vouch) == [("pending", None, False)]


@pytest.mark.parametrize("stance", ["vouch", "criticism", "neutral"])
def test_the_owner_can_settle_an_unsure_claim_as_criticism(musttry, criticism, query, stance):
    candidate_id = criticism(stance=stance, **UNSURE)
    result = musttry("recheck", candidate_id, answer="1\ny\n")

    assert result.returncode == 0, result.stderr
    assert query(STATE, candidate_id) == [("flagged", None, True)]


def test_kept_criticism_cannot_be_decided_again(musttry, criticism, live_spot, database_url, query):
    candidate_id = criticism()
    musttry("recheck", candidate_id, answer="1\ny\n")

    for command, said in (
        (["reject", candidate_id, "misread"], "already kept"),
        (["review", candidate_id, "--pin", PIN], "it is flagged"),
    ):
        result = musttry(*command)
        assert result.returncode == 1
        assert said in result.stderr
    with psycopg.connect(database_url) as conn, pytest.raises(psycopg.errors.RestrictViolation):
        conn.execute("update musttry.candidates set spot_id = null, state = 'pending'")
    assert query(EVERYTHING) == [(1, 1, 2, 1)]


def test_the_database_refuses_criticism_that_is_not_in_the_history(criticism, database_url, query):
    candidate_id = criticism()
    with pytest.raises(psycopg.errors.CheckViolation), psycopg.connect(database_url) as conn:
        conn.execute(
            "update musttry.candidates c set state = 'flagged', decided_at = now(),"
            " changed_by_run = run_id, spot_id = (select spot_id from musttry.spots)"
            " where candidate_id::text = %s",
            (candidate_id,),
        )

    assert query(STATE, candidate_id) == [("pending", None, False)]


def test_a_replay_leaves_kept_criticism_alone(musttry, criticism, query, passed_version, tmp_path):
    candidate_id = criticism()
    musttry("recheck", candidate_id, answer="1\ny\n")
    [(note_id,)] = query(
        "select raw_note_id::text from musttry.candidates"
        " join musttry.extractions using (extraction_id) where candidate_id::text = %s",
        candidate_id,
    )
    newer = VERSION.replace("v1", "v2")
    passed_version(newer)
    again = [claim(**BAD), claim(**BAD, place="Asha Tiffin Room")]
    musttry("load", write_answer(tmp_path, note_id, extractor_version=newer, items=again))

    assert query(
        "select state, reject_reason from musttry.candidates join musttry.extractions"
        " using (extraction_id) where extractor_version = %s order by item_number",
        newer,
    ) == [("rejected", "already_decided"), ("pending", None)]
    assert query(STATE, candidate_id) == [("flagged", None, True)]


def test_a_replay_that_differs_says_it_was_kept_as_criticism(
    musttry, criticism, query, passed_version, tmp_path
):
    musttry("recheck", criticism(), answer="1\ny\n")
    [(note_id,)] = query(
        "select raw_note_id::text from musttry.raw_notes order by ingested_at desc limit 1"
    )
    newer = VERSION.replace("v1", "v2")
    passed_version(newer)
    result = musttry(
        "load", write_answer(tmp_path, note_id, extractor_version=newer, items=[claim()])
    )

    assert "Asha Tiffins, Brookefield: kept as Criticism; stance: criticism -> vouch" in (
        result.stdout
    )


def test_criticism_of_another_place_is_rejected_with_an_honest_reason(musttry, criticism, query):
    candidate_id = criticism(place="Usha Tiffins")
    result = musttry("reject", candidate_id, "not_a_spot")

    assert result.returncode == 0, result.stderr
    assert query(STATE, candidate_id) == [("rejected", "not_a_spot", False)]
