"""`musttry move-pin`: the owner corrects where a live Spot is. All is invented."""

import uuid

import psycopg
import pytest
from samples import OTHER_LINK, PIN, claim

RIGHT = "12.99,77.75"
WHERE = (
    "select extensions.st_y(pin::extensions.geometry), extensions.st_x(pin::extensions.geometry)"
    " from musttry.spots"
)
OLD_PLACE = [(12.9661, 77.7169)]
NEW_PLACE = [(12.99, 77.75)]
MOVES = "select count(*) from musttry.spot_events where event_type = 'pin_moved'"


@pytest.fixture
def move(musttry, live_spot):
    def run(pin=RIGHT, answer="y\n"):
        return musttry("move-pin", live_spot, pin, answer=answer)

    return run


def test_the_pin_moves_and_the_history_keeps_both(move, query):
    before = query("select name, area, price_inr, created_at from musttry.spots")
    result = move()

    assert result.returncode == 0, result.stderr
    assert query(WHERE) == NEW_PLACE
    assert query("select name, area, price_inr, created_at from musttry.spots") == before
    assert query(
        "select before ->> 'latitude', after ->> 'latitude', before ->> 'longitude',"
        " after ->> 'longitude', after - 'latitude' - 'longitude'"
        " = before - 'latitude' - 'longitude' from musttry.spot_events"
        " where event_type = 'pin_moved'"
    ) == [("12.9661", "12.99", "77.7169", "77.75", True)]
    assert query("select status, counts from musttry.pipeline_runs where command = 'move-pin'") == [
        ("succeeded", {"moved": 1, "duplicate": 0})
    ]


def test_the_owner_sees_both_pins_and_the_distance_first(move, query):
    result = move(answer="n\n")

    assert result.returncode == 1
    assert "Asha Tiffins, Brookefield" in result.stdout
    assert "mlat=12.9661&mlon=77.7169" in result.stdout
    assert "mlat=12.99&mlon=77.75" in result.stdout
    assert "Move it 4,4" in result.stdout  # 2.6 km north and 3.6 km east
    assert "nothing was saved" in result.stderr
    assert query(WHERE) == OLD_PLACE
    assert query(MOVES) == [(0,)]


def test_moving_it_to_where_it_is_changes_nothing(move, query):
    move()
    result = move(answer="")

    assert result.returncode == 0, result.stderr
    assert "Nothing changed" in result.stdout
    assert query(MOVES) == [(1,)]


@pytest.mark.parametrize(
    ("pin", "message"),
    [
        ("13.0707,77.7982", "outside"),  # the next town
        ("77.75,12.99", "outside"),  # longitude first
        ("here", "latitude,longitude"),
        ("nan,77.75", "latitude,longitude"),
    ],
)
def test_a_pin_that_cannot_be_right_is_refused(move, query, pin, message):
    result = move(pin)

    assert result.returncode == 1
    assert message in result.stderr
    assert query(WHERE) == OLD_PLACE


def test_a_closed_spot_does_not_move(move, musttry, live_spot, query):
    musttry("close", live_spot)
    result = move()

    assert result.returncode == 1
    assert "closed" in result.stderr
    assert query(WHERE) == OLD_PLACE


def test_a_pin_moved_meanwhile_is_not_overwritten(move, live_spot, database_url, query):
    move()
    with psycopg.connect(database_url) as conn:
        [run_id] = conn.execute("select run_id from musttry.pipeline_runs limit 1").fetchone()
        with pytest.raises(psycopg.errors.RaiseException, match="while you were deciding"):
            conn.execute(
                "select musttry.move_pin(%s, 12.9661, 77.7169, 13.0, 77.7, %s)",
                (uuid.UUID(live_spot), run_id),
            )

    assert query(WHERE) == NEW_PLACE


def test_a_moved_spot_is_suggested_only_near_its_new_pin(move, claims, review):
    move()
    [old, new] = claims(claim(), claim(dishes=["Vada"], area="Kadugodi"), source=OTHER_LINK)

    assert "Is it one of these" in review(new, RIGHT, "1\ny\n").stdout
    assert "Is it one of these" not in review(old, PIN).stdout


def test_a_pin_with_very_many_digits_can_move_again(move, query):
    """The server may show fewer digits than it stores."""
    assert move("12.966123456789012,77.71691234567891").returncode == 0
    again = move("12.966123456789012,77.71691234567891")
    result = move()

    assert "Nothing changed" in again.stdout
    assert result.returncode == 0, result.stderr
    assert query(WHERE) == NEW_PLACE
