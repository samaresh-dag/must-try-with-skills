"""`musttry review`: the owner approves a Candidate as a new Spot. All notes are invented."""

import pytest
from samples import LINK, claim

PIN = "12.9661,77.7169"


@pytest.fixture
def candidate(musttry, answer_file, query):
    """Load one claim, and return its Candidate's ID."""

    def load(**changes):
        musttry("load", answer_file(items=[claim(**changes)]))
        [(candidate_id,)] = query("select candidate_id::text from musttry.candidates")
        return candidate_id

    return load


def test_an_approved_candidate_goes_live_with_its_dish_and_first_vouch(musttry, candidate, query):
    candidate_id = candidate()
    result = musttry("review", candidate_id, "--pin", PIN)

    assert result.returncode == 0, result.stderr
    assert query(
        "select name, area, region, extensions.st_y(pin::extensions.geometry),"
        " extensions.st_x(pin::extensions.geometry), price_inr, price_kind from musttry.spots"
    ) == [("Asha Tiffins", "Brookefield", "bengaluru", 12.9661, 77.7169, 60, "dish")]
    assert query("select dish, supplied_by from musttry.spot_dishes") == [("Pudi dosa", "note")]
    assert query("select candidate_id::text from musttry.vouches") == [(candidate_id,)]
    assert query(
        "select state, decided_at is not null, spot_id = (select spot_id from musttry.spots)"
        " from musttry.candidates"
    ) == [("approved", True, True)]


ROWS = (
    "select (select count(*) from musttry.spots), (select count(*) from musttry.spot_dishes),"
    " (select count(*) from musttry.vouches), (select count(*) from musttry.spot_events)"
)
NOTHING = [(0, 0, 0, 0)]


def test_approving_twice_gives_one_spot_and_one_vouch(musttry, candidate, query):
    candidate_id = candidate()
    musttry("review", candidate_id, "--pin", PIN)
    result = musttry("review", candidate_id, "--pin", "12.98,77.75", "--dish", "Vada")

    assert result.returncode == 0, result.stderr
    assert "Nothing changed" in result.stdout
    assert query(ROWS) == [(1, 1, 1, 1)]


def test_a_candidate_with_no_dish_cannot_be_approved(musttry, candidate, query):
    result = musttry("review", candidate(dishes=[]), "--pin", PIN)

    assert result.returncode == 1
    assert "--dish" in result.stderr
    assert query(ROWS) == NOTHING
    assert query("select state from musttry.candidates") == [("needs_dish",)]


def test_a_dish_the_owner_adds_is_recorded_as_the_owners(musttry, candidate, query):
    result = musttry("review", candidate(dishes=[]), "--pin", PIN, "--dish", "  Pudi   dosa ")

    assert result.returncode == 0, result.stderr
    assert query("select dish, supplied_by from musttry.spot_dishes") == [("Pudi dosa", "owner")]
    assert query("select state, dishes from musttry.candidates") == [("approved", [])]


def test_the_same_dish_is_listed_once(musttry, candidate, query):
    candidate_id = candidate(dishes=["Pudi dosa", "pudi dosa"])
    result = musttry("review", candidate_id, "--pin", PIN, "--dish", "PUDI DOSA", "--dish", "Vada")

    assert result.returncode == 0, result.stderr
    assert query("select dish, supplied_by from musttry.spot_dishes order by dish") == [
        ("Pudi dosa", "note"),
        ("Vada", "owner"),
    ]


@pytest.mark.parametrize(
    ("place", "pin", "inside"),
    [
        ("Kadugodi's eastern end", "12.9986,77.7758", True),
        ("the city's eastern end", "13.0,77.7841", True),
        ("Hoskote, the next town", "13.0707,77.7982", False),
        ("latitude and longitude swapped", "77.7169,12.9661", False),
    ],
)
def test_the_pin_must_be_in_the_region(musttry, candidate, query, place, pin, inside):
    result = musttry("review", candidate(), "--pin", pin)

    assert (result.returncode == 0) == inside, place
    assert query("select count(*) from musttry.spots") == [(int(inside),)]
    if not inside:
        assert "outside" in result.stderr


@pytest.mark.parametrize("pin", ["", "12.9661", "12.9,77.7,3", "nan,nan", "inf,77.7", "here,there"])
def test_a_pin_that_is_not_two_numbers_is_refused(musttry, candidate, query, pin):
    result = musttry("review", candidate(), "--pin", pin)

    assert result.returncode == 1
    assert "latitude,longitude" in result.stderr
    assert query(ROWS) == NOTHING


def test_a_blank_dish_is_refused(musttry, candidate, query):
    result = musttry("review", candidate(), "--pin", PIN, "--dish", " ")

    assert result.returncode == 1
    assert "blank" in result.stderr
    assert query(ROWS) == NOTHING


def test_the_owner_sees_the_claim_and_a_map_link_before_saying_yes(musttry, candidate, query):
    result = musttry("review", candidate(), "--pin", PIN, "--dish", "Vada", answer="n\n")

    assert result.returncode == 1
    for shown in ("Asha Tiffins, Brookefield", "Pudi dosa", "60 (dish)", "You add: Vada", LINK):
        assert shown in result.stdout
    assert "openstreetmap.org/?mlat=12.9661&mlon=77.7169" in result.stdout
    assert "nothing was saved" in result.stderr
    assert query(ROWS) == NOTHING
    assert query("select state from musttry.candidates") == [("pending",)]


def test_only_a_waiting_candidate_can_be_approved(musttry, candidate, query):
    result = musttry("review", candidate(price_inr=1), "--pin", PIN)

    assert result.returncode == 1
    assert "isn't waiting" in result.stderr
    assert query(ROWS) == NOTHING


def test_an_unsure_claim_can_be_approved(musttry, candidate, query):
    candidate_id = candidate(stance="neutral", unsure=True, unsure_reason="It may be a question")
    result = musttry("review", candidate_id, "--pin", PIN)

    assert result.returncode == 0, result.stderr
    assert query(ROWS) == [(1, 1, 1, 1)]


def test_an_approved_candidate_cannot_be_rejected(musttry, candidate, query):
    candidate_id = candidate()
    musttry("review", candidate_id, "--pin", PIN)
    result = musttry("reject", candidate_id, "misread")

    assert result.returncode == 1
    assert "already approved" in result.stderr
    assert query("select state from musttry.candidates") == [("approved",)]


def test_an_unknown_price_and_area_stay_unknown(musttry, candidate, query):
    candidate_id = candidate(price_inr=None, price_kind=None, area=None)
    musttry("review", candidate_id, "--pin", PIN)

    assert query("select area, price_inr, price_kind from musttry.spots") == [(None, None, None)]
