"""A landmark is how the owner finds a place too small for a map. All notes are invented."""

import json

import psycopg
import pytest
from samples import CLAIM, LINK, OTHER_LINK, PIN, VERSION, claim, write_answer

V3 = "claude-opus-5-6@skill-v3"
BESIDE_ATM = "right beside the ATM"
MATCH = "1\ny\n"


@pytest.fixture
def load_v3(musttry, note, query, passed_version, tmp_path):
    """Save a note, load one v3 claim about it, and return the Candidate's ID."""
    passed_version(V3)

    def load(source=LINK, **changes):
        item = claim(**changes)
        assert (
            musttry("ingest", note(f"{source} {item['evidence']}"), "--source", source).returncode
            == 0
        )
        [(note_id,)] = query(
            "select raw_note_id::text from musttry.raw_notes order by ingested_at desc limit 1"
        )
        path = write_answer(tmp_path, note_id, extractor_version=V3, items=[item])
        result = musttry("load", path)
        assert result.returncode == 0, result.stderr
        [(candidate_id,)] = query(
            "select candidate_id::text from musttry.candidates"
            " join musttry.extractions using (extraction_id) where raw_note_id::text = %s",
            note_id,
        )
        return candidate_id

    return load


def test_the_owner_sees_the_landmark_and_the_new_spot_keeps_it(load_v3, review, musttry, query):
    result = review(load_v3(landmark=BESIDE_ATM))

    assert f"Landmark: {BESIDE_ATM}" in result.stdout
    assert query("select landmark from musttry.live_spots") == [(BESIDE_ATM,)]
    assert query("select after ->> 'landmark' from musttry.spot_events") == [(BESIDE_ATM,)]
    assert f"Landmark: {BESIDE_ATM}" in musttry("spots").stdout


def test_a_note_without_a_landmark_leaves_it_unknown(load_v3, review, query):
    result = review(load_v3())

    assert "Landmark: unknown" in result.stdout
    assert query("select landmark from musttry.spots") == [(None,)]


@pytest.mark.parametrize(
    ("known", "kept"), [("opposite the temple", "opposite the temple"), (None, BESIDE_ATM)]
)
def test_a_match_fills_in_an_unknown_landmark_but_never_replaces_one(
    load_v3, review, query, known, kept
):
    review(load_v3(landmark=known))
    review(load_v3(OTHER_LINK, landmark=BESIDE_ATM), PIN, MATCH)

    assert query("select landmark from musttry.spots") == [(kept,)]
    assert query(
        "select after ->> 'landmark' from musttry.spot_events order by event_id desc limit 1"
    ) == [(kept,)]


@pytest.mark.parametrize(
    ("version", "item"),
    [
        pytest.param(V3, CLAIM, id="a new answer without the field"),
        pytest.param(V3, CLAIM | {"landmark": " "}, id="a blank landmark"),
        pytest.param(VERSION, CLAIM | {"landmark": None}, id="an old answer with the field"),
    ],
)
def test_only_an_older_version_leaves_the_landmark_out(
    musttry, answer_file, query, passed_version, version, item
):
    passed_version(V3)
    path = answer_file()
    answer = json.loads(path.read_text()) | {"extractor_version": version, "items": [item]}
    path.write_text(json.dumps(answer))
    result = musttry("load", path)

    assert result.returncode == 1
    assert "agreed format" in result.stderr
    assert query("select count(*) from musttry.extractions") == [(0,)]


def test_an_older_answer_is_saved_as_it_was_written(musttry, answer_file, query):
    """Otherwise loading it again would look like a different answer from the same version."""
    musttry("load", answer_file())

    assert query("select answer -> 'items' -> 0 ? 'landmark' from musttry.extractions") == [
        (False,)
    ]
    assert query("select landmark from musttry.candidates") == [(None,)]


def test_other_words_for_a_landmark_are_not_a_new_claim(
    musttry, answer_file, query, passed_version, candidate
):
    passed_version(V3)
    musttry("reject", candidate(), "misread")
    musttry("load", answer_file(extractor_version=V3, items=[claim(landmark=BESIDE_ATM)]))

    assert query(
        "select reject_reason, landmark from musttry.candidates order by created_at desc limit 1"
    ) == [("already_decided", BESIDE_ATM)]


def test_the_place_search_is_never_sent_the_landmark(load_v3, musttry, nominatim):
    musttry("review", load_v3(landmark=BESIDE_ATM), answer="")

    [request] = nominatim.requests
    assert "atm" not in json.dumps(request["asked"]).lower()


def test_the_database_refuses_a_blank_landmark(live_spot, database_url):
    with psycopg.connect(database_url) as conn, pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("update musttry.spots set landmark = ' '")


def test_a_landmark_that_names_a_person_is_rejected(load_v3, query):
    load_v3(landmark="behind PERSON_2's house")

    assert query("select state, reject_reason from musttry.candidates") == [
        ("rejected", "landmark_names_a_person")
    ]


@pytest.mark.parametrize(
    ("known", "message"), [("opposite the temple", "keeps its own"), (None, "it takes this one")]
)
def test_the_owner_sees_both_landmarks_before_confirming_a_match(load_v3, review, known, message):
    review(load_v3(landmark=known, price_inr=None, price_kind=None))
    shown = review(
        load_v3(OTHER_LINK, landmark=BESIDE_ATM, price_inr=None, price_kind=None), PIN, MATCH
    ).stdout

    similar = shown.partition("Is it one of these")[2]
    assert f"Landmark: {BESIDE_ATM}" in shown
    assert f"Landmark: {known or 'unknown'}" in similar
    assert message in similar


def test_a_spot_from_before_landmarks_can_still_change(
    load_v3, live_spot, review, musttry, database_url, query
):
    with psycopg.connect(database_url) as conn:  # its history was written without the field
        conn.execute("alter table musttry.spot_events disable trigger user")
        conn.execute("update musttry.spot_events set after = after - 'landmark'")
        conn.execute("alter table musttry.spot_events enable trigger user")
    assert musttry("label", live_spot, "hidden_gem").returncode == 0
    review(load_v3(OTHER_LINK, landmark=BESIDE_ATM), PIN, MATCH)
    assert musttry("close", live_spot).returncode == 0

    assert query("select landmark, closed_at is not null from musttry.spots") == [
        (BESIDE_ATM, True)
    ]
