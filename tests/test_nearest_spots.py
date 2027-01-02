"""What a visitor to the public page can read. All places and notes are invented."""

from datetime import date
from math import asin, cos, radians, sin, sqrt

import psycopg
import pytest
from psycopg.rows import dict_row
from samples import LINK, OTHER_LINK, claim

HERE = (12.9661, 77.7169)
# Nearest first, as seen from HERE. They are approved in another order.
PINS = {
    "Asha Tiffins": (12.9671, 77.7169),
    "Malli Mane": (12.9661, 77.7209),
    "Ravi's Dosa": (12.9561, 77.7169),
    "Hotel Kaveri": (12.9661, 77.7469),
    "Biryani Ghar": (13.0161, 77.7169),
    "Udupi Corner": (12.9161, 77.6169),
}


@pytest.fixture
def nearest(database_url):
    """Ask what the page asks, as someone who hasn't logged in."""

    def ask(latitude=HERE[0], longitude=HERE[1]):
        with psycopg.connect(database_url, row_factory=dict_row) as conn:
            conn.execute("set role anon")
            return conn.execute(
                "select * from public.nearest_spots(%s, %s)", (latitude, longitude)
            ).fetchall()

    return ask


@pytest.fixture
def six_spots(claims, review):
    approved_in = (
        "Biryani Ghar",
        "Asha Tiffins",
        "Udupi Corner",
        "Ravi's Dosa",
        "Hotel Kaveri",
        "Malli Mane",
    )
    candidates = claims(*(claim(place=name) for name in approved_in))
    for name, candidate_id in zip(approved_in, candidates, strict=True):
        review(candidate_id, "{},{}".format(*PINS[name]))


def metres_on_a_globe(a, b):
    """The haversine formula. The database uses an ellipsoid, so they differ by under 0.6%."""
    (lat1, lon1), (lat2, lon2) = [map(radians, point) for point in (a, b)]
    half = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin((lon2 - lon1) / 2) ** 2
    return 2 * 6_371_008.8 * asin(sqrt(half))


def test_the_five_nearest_come_first_to_last(six_spots, nearest):
    spots = nearest()

    assert [spot["name"] for spot in spots] == list(PINS)[:5]
    for spot in spots:
        expected = metres_on_a_globe(HERE, PINS[spot["name"]])
        assert spot["metres"] == pytest.approx(expected, rel=0.006)
        assert (spot["latitude"], spot["longitude"]) == pytest.approx(PINS[spot["name"]])


def test_the_nearest_are_shown_however_far_away(six_spots, nearest):
    delhi = (28.6139, 77.2090)
    spots = nearest(*delhi)

    by_distance = sorted(PINS, key=lambda name: metres_on_a_globe(delhi, PINS[name]))
    assert [spot["name"] for spot in spots] == by_distance[:5]
    assert spots[0]["metres"] > 1_700_000


def test_a_card_holds_what_the_owner_approved(musttry, claims, review, nearest, query):
    people = ("ravi_92", "meera_k")
    first, second = claims(
        claim(person="PERSON_1"),
        claim(person="PERSON_2", dishes=["Filter coffee"], evidence="what a filter coffee"),
        people=people,
    )
    review(first)
    [(spot_id,)] = query("select spot_id::text from musttry.spots")
    review(second, answer="1\ny\n")
    musttry("label", spot_id, "hidden_gem", "best_value")

    [spot] = nearest()
    assert spot.pop("metres") == pytest.approx(0, abs=0.01)
    assert spot == {
        "name": "Asha Tiffins",
        "area": "Brookefield",
        "latitude": 12.9661,
        "longitude": 77.7169,
        "dishes": ["Filter coffee", "Pudi dosa"],
        "fame_label": "hidden_gem",
        "value_label": "best_value",
        "price_inr": 60,
        "price_kind": "dish",
        "vouchers": 2,
        "source_types": ["web"],
        "last_vouched_on": None,
    }


def test_unknown_stays_unknown(claims, review, nearest):
    review(claims(claim(area=None, price_inr=None, price_kind=None))[0])

    [spot] = nearest()
    unknown = ("area", "fame_label", "value_label", "price_inr", "price_kind", "last_vouched_on")
    assert [spot[fact] for fact in unknown] == [None] * len(unknown)


@pytest.mark.parametrize(
    ("posted", "shown"),
    [
        (("2026-11-02", "2026-03-15"), date(2026, 11, 2)),
        ((None, "2026-03-15"), date(2026, 3, 15)),
        ((None, None), None),
    ],
)
def test_the_last_vouch_is_the_newest_known_date(claims, review, nearest, posted, shown):
    for source, posted_on, answer in zip((LINK, OTHER_LINK), posted, ("y", "1\ny"), strict=True):
        review(claims(claim(), source=source, posted_on=posted_on)[0], answer=f"{answer}\n")

    [spot] = nearest()
    assert (spot["last_vouched_on"], spot["vouchers"]) == (shown, 2)


@pytest.mark.parametrize("first_date", ["2025-01-01", None])
def test_an_edited_post_brings_its_newer_date(claims, review, nearest, first_date):
    review(claims(claim(), posted_on=first_date)[0])
    edited = claim(dishes=["Vada"], evidence="the vada is worth the walk too")
    review(claims(edited, posted_on="2026-12-20")[0], answer="1\ny\n")

    [spot] = nearest()
    assert (spot["last_vouched_on"], spot["vouchers"]) == (date(2026, 12, 20), 1)


def test_a_closed_spot_is_gone(musttry, live_spot, nearest):
    assert len(nearest()) == 1
    assert musttry("close", live_spot).returncode == 0
    assert nearest() == []


def test_criticism_changes_nothing_a_visitor_sees(musttry, claims, live_spot, nearest, query):
    before = nearest()
    [candidate_id] = claims(
        claim(stance="criticism", dishes=["Vada"], evidence="the vada was stale"),
        source=OTHER_LINK,
        posted_on="2026-11-02",
    )
    result = musttry("recheck", candidate_id, answer="1\ny\n")

    assert result.returncode == 0, result.stderr
    assert query("select state from musttry.candidates where spot_id is not null order by 1") == [
        ("approved",),
        ("flagged",),
    ]
    assert nearest() == before


@pytest.mark.parametrize(
    "point", [(91, 77), (12, 181), (None, 77), (12, None), (float("nan"), 77), (12, float("inf"))]
)
def test_a_place_that_is_not_on_earth_is_refused(live_spot, nearest, point):
    with pytest.raises(psycopg.errors.InvalidParameterValue):
        nearest(*point)
