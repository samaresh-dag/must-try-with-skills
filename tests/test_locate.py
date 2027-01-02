"""`musttry review` without a pin: suggestions come from Nominatim, and the owner chooses.

Every reply here is saved. No test reaches the real service.
"""

import psycopg
import pytest
from samples import ELSEWHERE, FOUND, claim

PINS = (
    "select extensions.st_y(pin::extensions.geometry), extensions.st_x(pin::extensions.geometry)"
    " from musttry.spots"
)


def test_the_owner_picks_a_suggested_pin_by_its_number(musttry, candidate, nominatim, query):
    nominatim.reply([FOUND, ELSEWHERE])
    result = musttry("review", candidate(), answer="2\ny\n")

    assert result.returncode == 0, result.stderr
    assert "1. Asha Tiffins, Brookefield" in result.stdout
    assert "2. Asha Tiffins, Kadugodi" in result.stdout
    assert "openstreetmap.org/?mlat=12.9661&mlon=77.7169" in result.stdout
    assert "openstreetmap.org/?mlat=12.9986&mlon=77.761" in result.stdout
    assert "© OpenStreetMap contributors" in result.stdout
    assert query(PINS) == [(12.9986, 77.7610)]


TYPED = "12.9986,77.7610\ny\n"
RUNS = "select command, status from musttry.pipeline_runs where command in ('locate', 'review')"
SAVED = "select count(*) from musttry.place_lookups"


@pytest.mark.parametrize(
    ("reply", "status"),
    [
        (b"busy", 503),
        ([FOUND], 429),
        ([FOUND], 302),
        (b"<html>not JSON</html>", 200),
        (b"\xff", 200),
        (b"[" * 200_000, 200),
        (b" " * 2_000_000 + b"[]", 200),
        ({"error": "not a list"}, 200),
        ([FOUND | {"lat": "north"}], 200),
        ([FOUND | {"lat": "nan"}], 200),
        ([FOUND | {"display_name": "Asha\x00Tiffins"}], 200),
    ],
)
def test_a_bad_reply_still_lets_the_owner_enter_a_pin(
    musttry, candidate, nominatim, query, reply, status
):
    nominatim.reply(reply, status)
    result = musttry("review", candidate(), answer=TYPED)

    assert result.returncode == 0, result.stderr
    assert query(PINS) == [(12.9986, 77.7610)]
    assert "no suggestions" in result.stderr
    assert sorted(query(RUNS)) == [("locate", "failed"), ("review", "succeeded")]
    assert query(SAVED) == [(0,)]  # so the next review can ask again


def test_an_outage_still_lets_the_owner_enter_a_pin(musttry, candidate, query):
    result = musttry("review", candidate(), answer=TYPED)

    assert result.returncode == 0, result.stderr
    assert "no suggestions" in result.stderr
    assert query(PINS) == [(12.9986, 77.7610)]
    [(message,)] = query("select error_message from musttry.pipeline_runs where command = 'locate'")
    assert "asha" not in message.lower()


def test_a_search_that_finds_nothing_still_lets_the_owner_enter_a_pin(
    musttry, candidate, nominatim, query
):
    result = musttry("review", candidate(), answer=TYPED)

    assert result.returncode == 0, result.stderr
    assert "found nothing" in result.stdout
    assert query(PINS) == [(12.9986, 77.7610)]
    assert query("select answer from musttry.place_lookups") == [([],), ([],)]  # place and area


def test_an_unknown_candidate_is_not_searched_for(musttry, nominatim, query):
    result = musttry("review", "00000000")

    assert result.returncode == 1
    assert "no Candidate has that ID" in result.stderr
    assert query(RUNS) == [("review", "failed")]
    assert nominatim.requests == []


def test_repeating_a_search_sends_no_new_request(musttry, candidate, nominatim, query):
    nominatim.reply([FOUND])
    candidate_id = candidate()
    first = musttry("review", candidate_id, answer="1\nn\n")
    nominatim.reply([])
    second = musttry("review", candidate_id, answer="1\ny\n")

    assert first.returncode == 1
    assert "nothing was saved" in first.stderr
    assert second.returncode == 0, second.stderr
    assert query(PINS) == [(12.9661, 77.7169)]
    assert len(nominatim.requests) == len(nominatim.area_requests) == 1
    assert query(
        "select counts ->> 'requests' from musttry.pipeline_runs where command = 'locate'"
        " order by started_at"
    ) == [("1",), ("1",), ("0",), ("0",)]  # the place, then its area


def test_finding_nothing_is_an_answer_too(musttry, candidate, nominatim):
    candidate_id = candidate()
    for _ in range(2):
        musttry("review", candidate_id, answer="\n")

    assert len(nominatim.requests) == 1


def test_a_search_works_again_after_an_outage(musttry, candidate, nominatim, query):
    candidate_id = candidate()
    nominatim.reply(b"busy", 503)
    musttry("review", candidate_id, answer="\n")
    nominatim.reply([FOUND])
    result = musttry("review", candidate_id, answer="1\ny\n")

    assert result.returncode == 0, result.stderr
    assert query(PINS) == [(12.9661, 77.7169)]


def test_a_search_names_the_app_and_sends_only_the_place(musttry, candidate, nominatim):
    musttry("review", candidate(place="Asha   Tiffins"), answer="\n")

    [request] = nominatim.requests
    assert request["path"] == "/search"
    assert request["user_agent"] == (
        "MustTry/0.1 (+https://github.com/samaresh-dag/must-try-with-skills)"
    )
    assert request["asked"] == {
        "q": "asha tiffins, brookefield, bengaluru",
        "viewbox": "77.45,12.83,77.79,13.15",
        "bounded": "1",
        "limit": "5",
        "accept-language": "en",
        "format": "jsonv2",
    }


def test_an_unknown_area_is_left_out_of_the_search(musttry, candidate, nominatim):
    musttry("review", candidate(area=None), answer="\n")

    assert nominatim.requests[0]["asked"]["q"] == "asha tiffins, bengaluru"


def test_a_pin_the_owner_gives_needs_no_search(musttry, candidate, nominatim):
    candidate_id = candidate()
    given = musttry("review", candidate_id, "--pin", "12.9661,77.7169")
    again = musttry("review", candidate_id)

    assert given.returncode == 0, given.stderr
    assert again.returncode == 0, again.stderr
    assert "Nothing changed" in again.stdout
    assert nominatim.requests == []


@pytest.mark.parametrize("typed", ["9" * 5000, "", "y", "0", "3", "-1", "²", "here", "1 2"])
def test_only_a_listed_number_or_a_pin_is_accepted(musttry, candidate, nominatim, query, typed):
    nominatim.reply([FOUND, ELSEWHERE])
    result = musttry("review", candidate(), answer=f"{typed}\ny\n")

    assert result.returncode == 1
    assert "latitude,longitude" in result.stderr
    assert query(PINS) == []


def test_a_suggestion_outside_the_region_cannot_go_live(musttry, candidate, nominatim, query):
    nominatim.reply([FOUND | {"lat": "13.0707", "lon": "77.7982"}])
    result = musttry("review", candidate(), answer="1\ny\n")

    assert result.returncode == 1
    assert "outside" in result.stderr
    assert query(PINS) == []


def test_a_suggested_name_cannot_fake_another_line(musttry, candidate, nominatim):
    nominatim.reply([FOUND | {"display_name": "Asha\n  2. Fake\x1b[2K"}])
    result = musttry("review", candidate(), answer="\n")

    assert "1. Asha 2. Fake\\u001b[2K" in result.stdout


def test_searches_at_the_same_moment_take_turns(
    start_musttry, musttry, answer_file, nominatim, query
):
    musttry("load", answer_file(items=[claim(), claim(place="Malli Mane")]))
    first, second = query("select candidate_id::text from musttry.candidates order by place")
    processes = [start_musttry("review", *chosen) for chosen in (first, first, second)]
    for process in processes:
        process.communicate(timeout=30)

    asked = [request["asked"]["q"] for request in nominatim.requests]
    assert sorted(asked) == [
        "asha tiffins, brookefield, bengaluru",
        "malli mane, brookefield, bengaluru",
    ]
    earlier, later = (request["at"] for request in nominatim.requests)
    assert later - earlier >= 1


@pytest.mark.parametrize(
    "statement",
    [
        "update musttry.place_lookups set answer = '[]'",
        "delete from musttry.place_lookups",
        "truncate musttry.place_lookups",
    ],
)
def test_a_saved_answer_cannot_be_changed(musttry, candidate, nominatim, database_url, statement):
    musttry("review", candidate(), answer="\n")
    with psycopg.connect(database_url) as conn, pytest.raises(psycopg.errors.RestrictViolation):
        conn.execute(statement)


def test_a_reply_that_never_ends_is_given_up_on(musttry, candidate, nominatim, query):
    nominatim.never_ends = True
    result = musttry("review", candidate(), answer=TYPED)

    assert result.returncode == 0, result.stderr
    assert "took too long" in result.stderr
    assert query(PINS) == [(12.9986, 77.7610)]


@pytest.mark.parametrize(
    "place",
    ["PERSON_1's Kitchen", "Asha " * 100],
    ids=["a stand-in", "too long to be a name"],
)
def test_a_place_that_may_hold_more_than_a_name_is_not_sent(
    musttry, candidate, nominatim, query, place
):
    result = musttry("review", candidate(place=place), answer=TYPED)

    assert result.returncode == 0, result.stderr
    assert "no suggestions" in result.stderr
    assert query(PINS) == [(12.9986, 77.7610)]
    assert nominatim.requests == []
    assert [r["asked"]["q"] for r in nominatim.area_requests] == ["brookefield, bengaluru"]


def test_a_wrong_setting_still_lets_the_owner_enter_a_pin(musttry, candidate, query):
    result = musttry("review", candidate(), answer=TYPED, MUSTTRY_NOMINATIM_URL="http://a..b")

    assert result.returncode == 0, result.stderr
    assert query(PINS) == [(12.9986, 77.7610)]


def test_a_missing_region_still_reaches_the_pin_question(
    musttry, candidate, nominatim, database_url
):
    with psycopg.connect(database_url) as conn:
        conn.execute("update musttry.regions set region = 'mysuru'")
    result = musttry("review", candidate(), answer="\n")

    assert "no suggestions" in result.stderr
    assert "Type the pin" in result.stdout
    assert nominatim.requests == []


def test_names_that_look_the_same_are_one_question(musttry, answer_file, nominatim, query):
    places = ("Café Asha", "Cafe\u0301 Asha", "Café\u200b Asha\u200b", "CAFÉ  ASHA")
    musttry("load", answer_file(items=[claim(place=place) for place in places]))
    for (candidate_id,) in query("select candidate_id::text from musttry.candidates"):
        musttry("review", candidate_id, answer="\n")

    assert [request["asked"]["q"] for request in nominatim.requests] == [
        "café asha, brookefield, bengaluru"
    ]
