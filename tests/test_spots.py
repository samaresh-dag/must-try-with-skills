"""What stays true of live Spots, whoever writes to the database. All notes are invented."""

import time
import unicodedata
from itertools import chain

import psycopg
import pytest
from samples import CLAIM, LINK, TEXT, VERSION, write_answer

from musttry.names import plain

V2 = "claude-opus-5-6@skill-v2"
PIN = "12.9661,77.7169"
OTHER_PIN = "12.9986,77.7610"
SPOT_TABLES = ("spots", "spot_dishes", "vouches", "spot_events")


@pytest.fixture
def load(musttry, answer_file, passed_version):
    """Load what one version of the extractor said about the note."""

    def run(version, *items):
        passed_version(version)
        result = musttry("load", answer_file(extractor_version=version, items=list(items)))
        assert result.returncode == 0, result.stderr
        return result

    return run


@pytest.fixture
def candidate_of(query):
    def find(version, item_number=1):
        [(candidate_id,)] = query(
            "select candidate_id::text from musttry.candidates"
            " join musttry.extractions using (extraction_id)"
            " where extractor_version = %s and item_number = %s",
            version,
            item_number,
        )
        return candidate_id

    return find


@pytest.fixture
def live_spot(musttry, load, candidate_of):
    """Approve the invented claim, and return its Candidate's ID."""
    load(VERSION, CLAIM)
    result = musttry("review", candidate_of(VERSION), "--pin", PIN)
    assert result.returncode == 0, result.stderr
    return candidate_of(VERSION)


@pytest.fixture
def everything(query):
    def read():
        return [query(f"select * from musttry.{table} order by 1, 2") for table in SPOT_TABLES]

    return read


def test_an_approval_that_fails_midway_saves_nothing(
    musttry, load, candidate_of, database_url, query, everything
):
    load(VERSION, CLAIM)
    with psycopg.connect(database_url) as conn:
        conn.execute("alter table musttry.vouches add constraint broken check (false)")
    result = musttry("review", candidate_of(VERSION), "--pin", PIN)

    assert result.returncode == 1
    assert everything() == [[], [], [], []]
    assert query("select state, decided_at from musttry.candidates") == [("pending", None)]
    assert query("select status from musttry.pipeline_runs where command = 'review'") == [
        ("failed",)
    ]


def test_an_approval_is_recorded_with_before_and_after(live_spot, query):
    [(event_type, candidate_id, before, after)] = query(
        "select event_type, candidate_id::text, before, after from musttry.spot_events"
    )
    assert (event_type, candidate_id, before) == ("approved_new", live_spot, None)
    [dish], [vouch] = after.pop("dishes"), after.pop("vouches")
    assert (
        after.items()
        >= {
            "name": "Asha Tiffins",
            "area": "Brookefield",
            "region": "bengaluru",
            "latitude": 12.9661,
            "longitude": 77.7169,
            "price_inr": 60,
            "price_kind": "dish",
        }.items()
    )
    assert (dish["dish"], dish["supplied_by"]) == ("Pudi dosa", "note")
    assert (vouch["source_id"], vouch["candidate_id"]) == (LINK, live_spot)


@pytest.mark.parametrize(
    "statement",
    [
        "update musttry.spot_events set after = '{}'",
        "delete from musttry.spot_events",
        "truncate musttry.spot_events",
        "delete from musttry.spots",
        "truncate musttry.spots cascade",
        "truncate musttry.spot_dishes",
        "truncate musttry.vouches",
        "update musttry.candidates set state = 'pending', spot_id = null, decided_at = null,"
        " changed_by_run = null",
    ],
)
def test_the_database_refuses_to_rewrite_history(live_spot, database_url, statement):
    with psycopg.connect(database_url) as conn, pytest.raises(psycopg.errors.RestrictViolation):
        conn.execute(statement)


@pytest.mark.parametrize(
    "statement",
    [
        # a Spot with no dish
        "insert into musttry.spots (name, region, pin, run_id)"
        " select 'No Dish', region, pin, run_id from musttry.spots",
        "delete from musttry.spot_dishes",
        # a pin that is outside, or missing
        "update musttry.spots set pin = 'POINT(77.7982 13.0707)'",
        "update musttry.spots set pin = null",
        # a change that isn't in the history
        "update musttry.spots set name = 'Renamed'",
        "update musttry.spots set price_inr = null, price_kind = null",
        "insert into musttry.spot_dishes select spot_id, 'Vada', 'owner', candidate_id, run_id"
        " from musttry.spot_dishes",
        "update musttry.spot_dishes set dish = 'Vada'",
        "delete from musttry.vouches",
        "update musttry.spots set created_at = now() - interval '1 day'",
        "update musttry.vouches set source_id = 'https://blog.example/another'",
        # a history that isn't true
        "insert into musttry.spot_events (spot_id, event_type, before, after, run_id)"
        " select spot_id, 'renamed', after, '{}', run_id from musttry.spot_events",
        # a region that no longer holds its Spots
        "update musttry.regions set bounds = extensions.st_makeenvelope(0, 0, 1, 1, 4326)",
    ],
)
def test_the_database_refuses_an_incomplete_or_unrecorded_change(
    live_spot, database_url, everything, statement
):
    before = everything()
    with pytest.raises(psycopg.errors.IntegrityError), psycopg.connect(database_url) as conn:
        conn.execute(statement)

    assert everything() == before


def test_a_recorded_change_keeps_what_was_there_before(live_spot, database_url, query):
    with psycopg.connect(database_url) as conn:
        conn.execute("update musttry.spots set name = 'Asha Tiffin Room'")
        conn.execute(
            "select musttry.record_spot_event(spot_id, 'renamed', candidate_id, run_id)"
            " from musttry.vouches"
        )

    assert query(
        "select before ->> 'name', after ->> 'name' from musttry.spot_events order by event_id"
    ) == [(None, "Asha Tiffins"), ("Asha Tiffins", "Asha Tiffin Room")]


def test_one_query_traces_a_live_spot_to_its_original_note(live_spot, query):
    assert query(
        """
        select s.name, e.extractor_version, c.evidence, n.source_id, n.cleaned_text
        from musttry.spots s
            join musttry.vouches v using (spot_id)
            join musttry.candidates c using (candidate_id)
            join musttry.extractions e using (extraction_id)
            join musttry.raw_notes n using (raw_note_id)
        """
    ) == [("Asha Tiffins", VERSION, "pudi dosa ₹60, worth the walk", LINK, TEXT)]


def test_a_replay_leaves_an_approved_candidate_and_its_spot_untouched(
    musttry, load, live_spot, query, everything
):
    approved = "select * from musttry.candidates where state = 'approved'"
    before = query(approved), everything()
    result = load(V2, CLAIM | {"dishes": ["Vada"]})

    assert len(before[0]) == 1
    assert (query(approved), everything()) == before
    for output in (result.stdout, musttry("status").stdout):
        assert "Asha Tiffins, Brookefield: approved; dishes: Pudi dosa -> Vada" in output


def test_a_reread_with_no_dish_does_not_ask_again_after_the_owner_added_one(
    musttry, load, candidate_of, query
):
    load(VERSION, CLAIM | {"dishes": []})
    musttry("review", candidate_of(VERSION), "--pin", PIN, "--dish", "Pudi dosa")
    result = load(V2, CLAIM | {"dishes": []})

    assert "of your decisions" not in result.stdout
    assert query(
        "select state, reject_reason from musttry.candidates order by created_at desc limit 1"
    ) == [("rejected", "already_decided")]


@pytest.mark.parametrize(
    ("changes", "refused"),
    [
        ({"dishes": ["Vada"]}, True),
        ({"dishes": ["Vada"], "place": "ASHA  tiffins!"}, True),
        ({"dishes": ["Vada"], "place": "Ásha Tiffins"}, True),
        ({"dishes": ["Vada"], "place": "Asha\u200b Tiffins"}, True),  # a hidden space
        ({"area": None}, True),
        ({"area": "Kadugodi"}, False),  # another branch
        ({"place": "Malli Mane"}, False),
    ],
)
def test_a_reread_claim_cannot_become_a_second_spot(
    musttry, load, live_spot, candidate_of, query, changes, refused
):
    load(V2, CLAIM | changes)
    result = musttry("review", candidate_of(V2), "--pin", OTHER_PIN)

    assert (result.returncode == 1) == refused, result.stderr
    assert query("select count(*) from musttry.spots") == [(1 if refused else 2,)]
    if refused:
        assert "already backs a Spot" in result.stderr


def test_kannada_vowel_marks_tell_two_places_apart(musttry, load, candidate_of, query):
    load(VERSION, CLAIM | {"place": "ಕಾಡು"}, CLAIM | {"place": "ಕಡಿ"})
    for item_number in (1, 2):
        result = musttry("review", candidate_of(VERSION, item_number), "--pin", PIN)
        assert result.returncode == 0, result.stderr

    assert query("select count(*) from musttry.spots") == [(2,)]


def test_an_edited_note_does_not_make_a_second_spot(musttry, live_spot, note, query, tmp_path):
    musttry("ingest", note(TEXT + "!"), "--source", LINK)
    [(edited,)] = query(
        "select raw_note_id::text from musttry.raw_notes where cleaned_text like '%%!'"
    )
    musttry("load", write_answer(tmp_path, edited, items=[CLAIM]))
    [(candidate_id,)] = query(
        "select candidate_id::text from musttry.candidates where state = 'pending'"
    )
    result = musttry("review", candidate_id, "--pin", PIN, answer="new\ny\n")

    assert result.returncode == 1
    assert "already backs a Spot" in result.stderr


def test_approving_at_the_same_moment_gives_one_spot(
    start_musttry, load, candidate_of, query, database_url
):
    load(VERSION, CLAIM)
    with psycopg.connect(database_url) as blocker:
        blocker.execute("select from musttry.raw_notes for update")
        processes = [start_musttry("review", candidate_of(VERSION), "--pin", PIN) for _ in "ab"]
        deadline = time.monotonic() + 20
        while query(
            "select count(*) from pg_stat_activity"
            " where datname = current_database() and wait_event_type = 'Lock'"
        ) != [(2,)]:
            assert time.monotonic() < deadline, "the approvals never had to wait"
            time.sleep(0.05)
    for process in processes:
        process.communicate(timeout=20)
        assert process.returncode == 0

    assert query("select count(*) from musttry.spots") == [(1,)]
    assert query("select count(*) from musttry.vouches") == [(1,)]


def test_two_changes_at_once_cannot_leave_a_spot_without_a_dish(
    musttry, load, candidate_of, database_url, query
):
    load(VERSION, CLAIM)
    musttry("review", candidate_of(VERSION), "--pin", PIN, "--dish", "Vada")
    remove = "delete from musttry.spot_dishes where dish = %s"
    record = (
        "select musttry.record_spot_event(spot_id, 'dish_removed', null, run_id) from musttry.spots"
    )
    with psycopg.connect(database_url) as first, psycopg.connect(database_url) as second:
        first.execute(remove, ("Vada",))
        first.execute(record)
        second.execute(remove, ("Pudi dosa",))
        second.execute("set lock_timeout = '300ms'")
        with pytest.raises(psycopg.errors.LockNotAvailable):
            second.execute(record)  # it has to wait for the first change
        second.rollback()
        first.commit()
        second.execute(remove, ("Pudi dosa",))
        second.execute(record)
        with pytest.raises(psycopg.errors.CheckViolation):
            second.commit()

    assert query("select dish from musttry.spot_dishes") == [("Pudi dosa",)]


def test_the_database_compares_names_as_the_code_does(query):
    """names.py has the same rule, so the two must agree about anything a note may hold."""
    latin, indian = range(0x01, 0x250), range(0x900, 0xE00)
    symbols, emoji = range(0x2000, 0x2C00), range(0x1F000, 0x1FB00)
    characters = map(chr, chain(latin, indian, symbols, emoji))
    texts = [f"a{c}b" for c in characters if unicodedata.category(c) != "Cn"]  # Cn: unassigned
    texts += ["Straße", "ΣΑΣ", "ಕ್\u200cಲಬ್", "!!!", "Café", "Ásha  Tiffins!", "\ufeffAsha"]
    in_database = query(
        "select musttry.plain_name(typed) from unnest(%s::text[]) with ordinality as t(typed, n)"
        " order by n",
        texts,
    )
    differing = [
        typed for typed, (saved,) in zip(texts, in_database, strict=True) if plain(typed) != saved
    ]

    assert differing == []
