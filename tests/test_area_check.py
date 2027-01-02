"""`musttry review` compares the pin with the note's area. Every reply here is saved."""

import json

import pytest
from samples import FOUND, PIN

HERE = FOUND | {"name": "Brookefield", "display_name": "Brookefield, East", "lat": "12.9700"}
ITS_BORDER = HERE | {"display_name": "Brookefield ward, East", "lat": "12.9800"}
NAMESAKE = HERE | {"display_name": "Brookefield, North", "lat": "13.0700", "lon": "77.5800"}
TYPED = f"{PIN}\ny\n"
SPOTS = "select count(*) from musttry.spots"


@pytest.fixture
def review(musttry, candidate, nominatim):
    """Review a Candidate whose area is found at these places, and type the pin."""

    def run(*areas, typed=TYPED, **changes):
        nominatim.areas = list(areas)
        return musttry("review", candidate(**changes), answer=typed)

    return run


def test_a_pin_in_its_area_gets_no_warning(review, query):
    result = review(HERE)

    assert result.returncode == 0, result.stderr
    assert "0.4 km from Brookefield, East <- your pin" in result.stdout
    assert "CAREFUL" not in result.stdout


def test_a_pin_far_from_its_area_gets_a_warning_but_can_go_live(review, query):
    result = review(NAMESAKE)

    assert result.returncode == 0, result.stderr
    assert "CAREFUL: the pin is far from Brookefield." in result.stdout
    assert "<- your pin" not in result.stdout
    assert query(SPOTS) == [(1,)]


@pytest.mark.parametrize("pin", [PIN, "13.07,77.58"])
def test_an_area_name_with_two_places_gets_a_warning_at_either_one(review, query, pin):
    """The pin is in an area with the right name, so the distance alone looks fine."""
    result = review(HERE, NAMESAKE, typed=f"{pin}\nn\n")

    assert "CAREFUL: 2 places match Brookefield." in result.stdout
    [yours, other] = [line for line in result.stdout.splitlines() if " km from " in line]
    assert ("East" in yours) == (pin == PIN)
    assert yours.endswith("<- your pin")
    assert "<- your pin" not in other
    assert query(SPOTS) == [(0,)]


def test_one_area_listed_twice_counts_once(review):
    result = review(ITS_BORDER, HERE)

    assert "CAREFUL" not in result.stdout
    assert result.stdout.count(" km from ") == 1


@pytest.mark.parametrize("pin", ["12.90,77.70", "12.92,77.70", "12.94,77.70"])
def test_how_an_area_is_grouped_does_not_depend_on_the_pin(review, pin):
    """A long road comes in pieces: each is close to the next, but the ends are 4.4 km apart."""
    pieces = [HERE | {"lat": lat, "lon": "77.70"} for lat in ("12.90", "12.94", "12.92")]
    result = review(*pieces, typed=f"{pin}\ny\n")

    assert result.stdout.count(" km from ") == 1
    assert "CAREFUL" not in result.stdout


def test_only_the_nearest_of_two_places_has_the_pin(review):
    south, north = (HERE | {"lat": lat, "lon": "77.70"} for lat in ("12.90", "12.94"))
    result = review(south, north, typed="12.92,77.70\ny\n")

    assert "CAREFUL: 2 places" in result.stdout
    assert result.stdout.count("<- your pin") == 1


def test_a_full_list_says_there_may_be_more(review):
    assert "There may be more places" in review(*[HERE] * 40).stdout


def test_a_place_that_cannot_be_searched_for_still_has_its_area_checked(review, nominatim):
    result = review(NAMESAKE, place="PERSON_1's Kitchen")

    assert nominatim.requests == []
    assert "CAREFUL: the pin is far from Brookefield." in result.stdout


def test_an_area_that_holds_a_stand_in_is_never_sent(review, nominatim):
    result = review(HERE, area="near PERSON_1's house")

    assert result.returncode == 0, result.stderr
    assert nominatim.requests == nominatim.area_requests == []


def test_a_suggested_pin_is_compared_too(review, nominatim):
    nominatim.reply([FOUND])

    assert "CAREFUL" in review(NAMESAKE, typed="1\ny\n").stdout


def test_an_area_that_is_not_found_is_said_not_assumed_fine(review):
    result = review()

    assert result.returncode == 0, result.stderr
    assert "OpenStreetMap has no area with that name" in result.stdout


def test_an_unknown_area_is_not_searched_for(review, nominatim):
    result = review(HERE, area=None)

    assert "no area to compare" in result.stdout
    assert nominatim.area_requests == []


def test_a_failed_area_search_keeps_the_pins_it_found(review, nominatim, query):
    nominatim.reply([FOUND])
    nominatim.area_status = 503
    result = review(HERE, typed="1\ny\n")

    assert result.returncode == 0, result.stderr
    assert "no area check" in result.stderr
    assert "the area wasn't looked up" in result.stdout
    assert query("select count(*) from musttry.place_lookups") == [(1,)]


def test_a_service_that_just_failed_is_not_asked_again(review, nominatim):
    nominatim.reply(b"busy", 503)
    review(HERE)

    assert nominatim.area_requests == []


def test_only_the_area_and_city_are_sent_once_and_a_second_later(
    musttry, candidate, nominatim, query
):
    nominatim.areas = [HERE]
    candidate_id = candidate()
    musttry("review", candidate_id, answer=f"{PIN}\nn\n")
    again = musttry("review", candidate_id, answer=f"{PIN}\nn\n")

    [place], [area] = nominatim.requests, nominatim.area_requests
    assert area["asked"]["q"] == "brookefield, bengaluru"
    assert "asha" not in json.dumps(area["asked"]).lower()
    assert area["at"] - place["at"] >= 1
    assert "0.4 km from Brookefield, East" in again.stdout


def test_a_pin_given_with_the_command_is_not_compared(musttry, candidate, nominatim):
    result = musttry("review", candidate(), "--pin", PIN)

    assert result.returncode == 0, result.stderr
    assert "wasn't compared with Brookefield" in result.stdout
    assert nominatim.area_requests == []


def test_a_found_name_cannot_fake_another_line(review):
    result = review(HERE | {"display_name": "Brookefield\nCAREFUL: fake"})

    assert not any(line.startswith("CAREFUL") for line in result.stdout.splitlines())
