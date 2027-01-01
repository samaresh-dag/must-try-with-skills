"""Looking after a live Spot: its Labels, Criticism of it, and closing it. All is invented."""

import psycopg
import pytest
from samples import OTHER_LINK, PIN, claim

LABELS = "select fame_label, value_label from musttry.spots"
EVENTS = "select count(*) from musttry.spot_events"


@pytest.fixture
def label(musttry, live_spot):
    def run(*labels, answer="y\n"):
        return musttry("label", live_spot, *labels, answer=answer)

    return run


def test_a_label_that_was_never_set_stays_unknown(label, query):
    assert query(LABELS) == [(None, None)]
    result = label("hidden_gem")

    assert result.returncode == 0, result.stderr
    assert query(LABELS) == [("hidden_gem", None)]


@pytest.mark.parametrize(
    ("steps", "labels"),
    [
        ([["famous"], ["hidden_gem"]], ("hidden_gem", None)),  # replaces its opposite
        ([["best_value"], ["pricey"]], (None, "pricey")),
        ([["famous"], ["pricey"]], ("famous", "pricey")),  # leaves the other pair alone
        ([["famous", "best_value"]], ("famous", "best_value")),
        ([["famous", "best_value"], ["--remove", "famous"]], (None, "best_value")),
        ([["famous"], ["--remove", "hidden_gem"]], ("famous", None)),
    ],
)
def test_the_owner_sets_and_alters_labels(label, query, steps, labels):
    for step in steps:
        result = label(*step)
        assert result.returncode == 0, result.stderr

    assert query(LABELS) == [labels]


@pytest.mark.parametrize(
    "labels",
    [
        ["famous", "hidden_gem"],
        ["best_value", "pricey"],
        ["hype"],
        ["pricey", "--remove", "pricey"],
        [],
    ],
)
def test_labels_that_make_no_sense_are_refused(label, query, labels):
    result = label(*labels)

    assert result.returncode == 1
    assert "Label" in result.stderr or "both" in result.stderr
    assert query(LABELS) == [(None, None)]


def test_a_label_changes_nothing_without_a_yes(label, query):
    result = label("famous", answer="n\n")

    assert result.returncode == 1
    assert "nothing was saved" in result.stderr
    assert query(LABELS) == [(None, None)]


def test_setting_the_same_label_twice_changes_nothing(label, query):
    label("famous")
    result = label("famous", answer="")

    assert result.returncode == 0, result.stderr
    assert "Nothing changed" in result.stdout
    assert query(EVENTS) == [(2,)]  # the Approval and the first Label


def test_a_label_is_recorded_with_before_and_after(label, query):
    label("famous")
    label("hidden_gem", "pricey")

    assert query(
        "select event_type, before ->> 'fame_label', after ->> 'fame_label',"
        " before ->> 'value_label', after ->> 'value_label', r.command"
        " from musttry.spot_events join musttry.pipeline_runs r using (run_id) order by event_id"
    )[1:] == [
        ("labels_set", None, "famous", None, None, "label"),
        ("labels_set", "famous", "hidden_gem", None, "pricey", "label"),
    ]


@pytest.mark.parametrize("wrong", ["00000000", "asha", ""])
def test_an_id_that_matches_no_spot_is_refused(musttry, live_spot, wrong):
    result = musttry("label", wrong, "famous")

    assert result.returncode == 1
    assert "`musttry spots`" in result.stderr


def test_the_database_refuses_a_made_up_or_unrecorded_label(live_spot, database_url, query):
    for value in ("'hype'", "'famous'"):  # the second is fine, but isn't in the history
        with pytest.raises(psycopg.errors.CheckViolation), psycopg.connect(database_url) as conn:
            conn.execute(f"update musttry.spots set fame_label = {value}")

    assert query(LABELS) == [(None, None)]


def test_a_column_added_later_does_not_look_like_a_change(
    live_spot, claims, review, database_url, query
):
    """Spots approved before the Labels existed have a history without them."""
    with psycopg.connect(database_url) as conn:
        conn.execute("alter table musttry.spots add column added_later text")
    [same] = claims(claim(), claim(place="Malli Mane"))[:1]  # the same page, saved again
    review(same, PIN, "1\ny\n")

    assert query(EVENTS) == [(1,)]


@pytest.fixture
def close(musttry, live_spot):
    def run(answer="y\n"):
        return musttry("close", live_spot, answer=answer)

    return run


def test_a_closed_spot_leaves_the_live_list_and_keeps_its_history(close, label, musttry, query):
    label("famous")
    assert "Asha Tiffins" in musttry("spots").stdout
    result = close()

    assert result.returncode == 0, result.stderr
    shown = musttry("spots").stdout
    assert "Live Spots: 0" in shown
    assert "Asha Tiffins" not in shown
    assert query("select count(*) from musttry.live_spots") == [(0,)]
    assert query("select name, fame_label, closed_at is not null from musttry.spots") == [
        ("Asha Tiffins", "famous", True)
    ]
    assert query("select count(*) from musttry.spot_dishes") == [(1,)]
    assert query("select count(*) from musttry.vouches") == [(1,)]
    assert query(
        "select event_type, before ->> 'closed_at' is null, after ->> 'closed_at' is null"
        " from musttry.spot_events order by event_id"
    ) == [("approved_new", True, True), ("labels_set", True, True), ("closed", True, False)]


def test_nothing_closes_without_a_yes(close, musttry):
    result = close(answer="n\n")

    assert result.returncode == 1
    assert "nothing was saved" in result.stderr
    assert "Live Spots: 1" in musttry("spots").stdout


def test_closing_twice_changes_nothing(close, query):
    close()
    before = query("select * from musttry.spots"), query(EVENTS)
    result = close(answer="")

    assert result.returncode == 0, result.stderr
    assert "Nothing changed" in result.stdout
    assert (query("select * from musttry.spots"), query(EVENTS)) == before


def test_a_closed_spot_takes_no_label(close, label, query):
    close()
    result = label("famous")

    assert result.returncode == 1
    assert "closed" in result.stderr
    assert query(LABELS) == [(None, None)]


def test_a_vouch_for_a_closed_spot_is_not_matched_to_it(
    close, claims, review, live_spot, database_url, query
):
    close()
    [second] = claims(claim(), source=OTHER_LINK)
    with (
        psycopg.connect(database_url) as conn,
        pytest.raises(psycopg.errors.RaiseException, match="closed"),
    ):
        conn.execute(
            "select musttry.approve_match(%s, %s, '{}', run_id) from musttry.pipeline_runs limit 1",
            (second, live_spot),
        )
    result = review(second)  # it opened again, so it starts afresh

    assert "Is it one of these" not in result.stdout
    assert query("select closed_at is null from musttry.spots order by created_at") == [
        (False,),
        (True,),
    ]


@pytest.mark.parametrize("change", ["closed_at = null", "name = 'Renamed'"])
def test_the_database_keeps_a_closed_spot_as_it_was(close, database_url, change):
    close()
    with psycopg.connect(database_url) as conn, pytest.raises(psycopg.errors.RestrictViolation):
        conn.execute(f"update musttry.spots set {change}")


def test_the_live_list_shows_what_is_known(label, musttry, live_spot):
    unknown = musttry("spots").stdout
    label("hidden_gem", "best_value")
    known = musttry("spots").stdout

    assert f"{live_spot[:8]}  Asha Tiffins, Brookefield" in unknown
    assert "Labels: unknown" in unknown
    assert "Labels: hidden_gem, best_value" in known
    assert "Dishes: Pudi dosa" in known
    assert "Price: 60 (dish); 1 Voucher" in known


def test_a_change_waits_for_a_closing_and_is_then_refused(live_spot, database_url, query):
    """Otherwise a Label or a Vouch could land on a Spot that has just left the map."""
    with psycopg.connect(database_url) as one, psycopg.connect(database_url) as two:
        one.execute("select musttry.close_spot(spot_id, run_id) from musttry.spots")
        two.execute("set lock_timeout = '300ms'")
        set_famous = (
            "select musttry.set_labels(spot_id, null, null, 'famous', null, run_id)"
            " from musttry.spots"
        )
        with pytest.raises(psycopg.errors.LockNotAvailable):
            two.execute(set_famous)
        two.rollback()
        one.commit()
        with pytest.raises(psycopg.errors.RaiseException, match="closed"):
            two.execute(set_famous)

    assert query(LABELS) == [(None, None)]


def test_a_label_set_meanwhile_is_not_erased(live_spot, database_url, query):
    """Two terminals show the same Spot. The second yes was about Labels that are gone."""
    shown, by_run = "null, null", "run_id) from musttry.spots"
    with psycopg.connect(database_url) as conn:
        conn.execute(f"select musttry.set_labels(spot_id, {shown}, null, 'pricey', {by_run}")
    with (
        psycopg.connect(database_url) as conn,
        pytest.raises(psycopg.errors.RaiseException, match="changed"),
    ):
        conn.execute(f"select musttry.set_labels(spot_id, {shown}, 'hidden_gem', null, {by_run}")

    assert query(LABELS) == [(None, "pricey")]


def test_the_database_refuses_even_a_recorded_change_to_a_closed_spot(close, database_url, query):
    close()
    with psycopg.connect(database_url) as conn, pytest.raises(psycopg.errors.RestrictViolation):
        conn.execute(
            "insert into musttry.spot_dishes select spot_id, 'Vada', 'owner', candidate_id, run_id"
            " from musttry.spot_dishes"
        )
        conn.execute(
            "select musttry.record_spot_event(spot_id, 'dish_added', null, run_id)"
            " from musttry.spots"
        )

    assert query("select dish from musttry.spot_dishes") == [("Pudi dosa",)]
