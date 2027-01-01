"""`musttry review`: the owner adds a Vouch to a Spot that is already live. All is invented."""

import psycopg
import pytest
from samples import LINK, VERSION, claim, write_answer

PIN = "12.9661,77.7169"
NEARBY = "12.9665,77.7169"  # 44 m north
FAR = "12.9986,77.7610"  # another neighbourhood
OTHER_LINK = "https://food.example/dosas"
MATCH, NEW = "1\ny\n", "new\ny\n"
VOUCHERS = "select count(*), count(distinct voucher_id) from musttry.vouches"


@pytest.fixture
def claims(musttry, note, query, passed_version, tmp_path):
    """Save a note with these claims, and return their Candidates' IDs in order."""
    passed_version(VERSION)

    def save(*items, source=LINK, people=()):
        quotes = [f"{item['person'] or 'someone'}: {item['evidence']}" for item in items]
        names = {f"PERSON_{n}": name for n, name in enumerate(people, start=1)}
        text = f"Notes from {source}\n" + "\n".join(quotes)
        for stand_in, name in names.items():
            text = text.replace(stand_in, name)
        listed = ["--people", ",".join(people)] if people else []
        saved = musttry("ingest", note(text), "--source", source, *listed)
        assert saved.returncode == 0, saved.stderr
        [(note_id,)] = query(
            "select raw_note_id::text from musttry.raw_notes order by ingested_at desc limit 1"
        )
        loaded = musttry("load", write_answer(tmp_path, note_id, items=list(items)))
        assert loaded.returncode == 0, loaded.stderr
        return [
            candidate_id
            for (candidate_id,) in query(
                "select candidate_id::text from musttry.candidates"
                " join musttry.extractions using (extraction_id)"
                " where raw_note_id::text = %s order by item_number",
                note_id,
            )
        ]

    return save


@pytest.fixture
def review(musttry):
    def run(candidate_id, pin=PIN, answer="y\n", *more):
        result = musttry("review", candidate_id, "--pin", pin, *more, answer=answer)
        assert result.returncode == 0, result.stderr
        return result

    return run


def test_a_confirmed_match_adds_the_vouch_to_the_live_spot(claims, review, query):
    [first] = claims(claim())
    [second] = claims(claim(place="Asha Tiffin Room"), source=OTHER_LINK)
    review(first)
    result = review(second, NEARBY, MATCH)

    assert "1. Asha Tiffins, Brookefield" in result.stdout
    assert "44 m away" in result.stdout
    assert query("select name from musttry.spots") == [("Asha Tiffins",)]
    assert query("select candidate_id::text from musttry.vouches order by created_at") == [
        (first,),
        (second,),
    ]
    assert (
        query("select state, spot_id = (select spot_id from musttry.spots) from musttry.candidates")
        == [("approved", True)] * 2
    )


@pytest.mark.parametrize(
    ("place", "pin", "suggested"),
    [
        ("ASHA  tiffins!", NEARBY, True),
        ("Asha", NEARBY, True),  # a shorter name
        ("Asha Tifins", "12.9678,77.7169", True),  # 189 m, and misspelt
        ("Asha Tiffins", "12.9680,77.7169", False),  # 211 m
        ("Asha Tiffins", FAR, False),
        ("Ravi Tiffins", PIN, True),  # scores 0.50, so the owner has to say no
        ("Asian Tiffin House", PIN, False),  # 0.35
        ("Malli Mane", PIN, False),  # next door, another name
    ],
)
def test_only_a_similar_name_close_by_is_suggested(claims, review, query, place, pin, suggested):
    [first] = claims(claim())
    [second] = claims(claim(place=place), source=OTHER_LINK)
    review(first)
    result = review(second, pin, NEW if suggested else "y\n")

    assert ("Is it one of these live Spots?" in result.stdout) == suggested
    assert query("select count(*) from musttry.spots") == [(2,)]


def test_a_kannada_name_is_matched_too(claims, review):
    [first] = claims(claim(place="ಆಶಾ ಟಿಫಿನ್ಸ್"))
    [second] = claims(claim(place="ಆಶಾ ಟಿಫಿನ್"), source=OTHER_LINK)
    review(first)

    assert "2 Vouchers" in review(second, NEARBY, MATCH).stdout


@pytest.mark.parametrize("answer", ["", "y\n", "2\ny\n", "0\ny\n", "1\n", "1\nn\n", "new\nn\n"])
def test_nothing_is_merged_or_added_without_a_clear_yes(claims, musttry, review, query, answer):
    [first] = claims(claim())
    [second] = claims(claim(dishes=["Vada"]), source=OTHER_LINK)
    review(first)
    result = musttry("review", second, "--pin", NEARBY, answer=answer)

    assert result.returncode == 1
    assert "nothing was saved" in result.stderr
    assert query("select count(*) from musttry.spots") == [(1,)]
    assert query("select count(*) from musttry.spot_dishes") == [(1,)]
    assert query(VOUCHERS) == [(1, 1)]
    assert query("select state from musttry.candidates where candidate_id::text = %s", second) == [
        ("pending",)
    ]


def test_two_branches_of_one_brand_stay_two_spots(claims, review, query):
    here, there = claims(claim(), claim(area="Kadugodi"))
    review(here)
    far_away = review(there, FAR)
    [across_the_road] = claims(claim(area="Varthur"), source=OTHER_LINK)
    review(across_the_road, NEARBY, NEW)

    assert "Is it one of these" not in far_away.stdout
    assert query("select area from musttry.spots order by created_at") == [
        ("Brookefield",),
        ("Kadugodi",),
        ("Varthur",),
    ]


def test_the_owner_chooses_between_two_similar_spots(claims, review, query):
    [first] = claims(claim())
    [second] = claims(claim(area="Varthur"), source=OTHER_LINK)
    [third] = claims(claim(area=None), source="https://third.example/list")
    review(first)
    review(second, NEARBY, NEW)
    result = review(third, NEARBY, "2\ny\n")

    assert result.stdout.index("Varthur") < result.stdout.index("Brookefield")  # nearest first
    assert query(
        "select s.area from musttry.spots s join musttry.vouches using (spot_id)"
        " where candidate_id::text = %s",
        third,
    ) == [("Brookefield",)]


def test_one_person_on_two_pages_of_a_site_is_one_voucher(claims, review, query):
    said = claim(person="PERSON_1")
    [first] = claims(said, people=["ravi_92"])
    [second] = claims(said, source="https://blog.example/lunch", people=["ravi_92"])
    review(first)
    result = review(second, PIN, MATCH)

    assert "1 Vouch added. The Spot now has 1 Voucher." in result.stdout
    assert query(VOUCHERS) == [(2, 1)]


def test_one_person_twice_in_one_source_adds_no_second_vouch(claims, review, query):
    said = claim(person="PERSON_1")
    first, second = claims(said, said | {"dishes": ["Vada"]}, people=["ravi_92"])
    review(first)
    result = review(second, PIN, MATCH)

    assert "no Vouch added" in result.stdout
    assert "1 Voucher." in result.stdout
    assert query(VOUCHERS) == [(1, 1)]
    assert query("select dish from musttry.spot_dishes order by dish") == [
        ("Pudi dosa",),
        ("Vada",),
    ]


def test_unnamed_people_count_once_per_source(claims, review, query):
    one, two, three = claims(claim(), claim(dishes=["Vada"]), claim(dishes=["Kesari bath"]))
    [elsewhere] = claims(claim(), source=OTHER_LINK)
    review(one)
    review(two, PIN, MATCH)
    review(three, PIN, MATCH)
    assert query(VOUCHERS) == [(1, 1)]

    review(elsewhere, PIN, MATCH)
    assert query(VOUCHERS) == [(2, 2)]


EVERYTHING = (
    "select (select count(*) from musttry.spots), (select count(*) from musttry.spot_dishes),"
    " (select count(*) from musttry.vouches), (select count(*) from musttry.spot_events)"
)


def test_confirming_the_same_match_twice_adds_one_vouch(claims, review, query):
    [first] = claims(claim())
    [second] = claims(claim(), source=OTHER_LINK)
    review(first)
    review(second, PIN, MATCH)
    before = query(EVERYTHING)
    result = review(second, PIN, MATCH, "--dish", "Vada")

    assert "Nothing changed" in result.stdout
    assert query(EVERYTHING) == before == [(1, 1, 2, 2)]


def test_a_match_is_recorded_with_before_and_after(claims, review, query):
    [first] = claims(claim())
    [second] = claims(claim(dishes=["Vada"]), source=OTHER_LINK)
    review(first)
    review(second, NEARBY, MATCH, "--dish", "Kesari bath")

    assert query(
        "select event_type, candidate_id::text, jsonb_array_length(before -> 'vouches'),"
        " jsonb_array_length(after -> 'vouches'), jsonb_array_length(after -> 'dishes'),"
        " after ->> 'latitude' from musttry.spot_events order by event_id desc limit 1"
    ) == [("approved_match", second, 1, 2, 3, "12.9661")]
    assert query("select dish, supplied_by from musttry.spot_dishes order by dish") == [
        ("Kesari bath", "owner"),
        ("Pudi dosa", "note"),
        ("Vada", "note"),
    ]


@pytest.mark.parametrize(("known", "kept"), [(60, (60, "dish")), (None, (75, "for_two"))])
def test_a_match_fills_in_an_unknown_price_but_never_replaces_one(
    claims, review, query, known, kept
):
    [first] = claims(claim(price_inr=known, price_kind=known and "dish"))
    [second] = claims(claim(price_inr=75, price_kind="for_two"), source=OTHER_LINK)
    review(first)
    review(second, PIN, MATCH)

    assert query("select price_inr, price_kind from musttry.spots") == [kept]


def test_a_match_still_needs_a_dish(claims, musttry, review, query):
    [first] = claims(claim())
    [second] = claims(claim(dishes=[]), source=OTHER_LINK)
    review(first)
    refused = musttry("review", second, "--pin", PIN, answer=MATCH)

    assert refused.returncode == 1
    assert "--dish" in refused.stderr
    assert query(VOUCHERS) == [(1, 1)]
    review(second, PIN, MATCH, "--dish", "Pudi dosa")
    assert query(VOUCHERS) == [(2, 2)]


def test_a_claim_matched_without_a_vouch_cannot_start_a_second_spot(
    claims, musttry, review, answer_again, query
):
    """Its name differs from the Vouch's, so only the matched Candidate itself gives it away."""
    first, second = claims(claim(), claim(place="Asha Tiffin Room", dishes=["Vada"]))
    review(first)
    review(second, PIN, MATCH)
    reread = answer_again(claim(place="Asha Tiffin Room", dishes=["Idli"]))
    result = musttry("review", reread, "--pin", FAR)

    assert result.returncode == 1
    assert "already backs a Spot" in result.stderr
    assert query("select count(*) from musttry.spots") == [(1,)]


@pytest.fixture
def answer_again(musttry, query, passed_version, tmp_path):
    """Load what a newer version says about the only note, and return its Candidate's ID."""

    def load(item):
        newer = "claude-opus-5-6@skill-v2"
        passed_version(newer)
        [(note_id,)] = query("select raw_note_id::text from musttry.raw_notes")
        musttry("load", write_answer(tmp_path, note_id, extractor_version=newer, items=[item]))
        [(candidate_id,)] = query(
            "select candidate_id::text from musttry.candidates where state = 'pending'"
        )
        return candidate_id

    return load


def test_two_matches_at_the_same_moment_take_turns(claims, review, database_url, query):
    """Each event must hold what the other saved, or the commit would be refused."""
    [first] = claims(claim())
    others = [
        claims(claim(dishes=[dish]), source=f"https://{dish}.example/")[0]
        for dish in ("vada", "idli")
    ]
    review(first)
    [(spot_id,)] = query("select spot_id from musttry.spots")
    with psycopg.connect(database_url) as one, psycopg.connect(database_url) as two:
        match = (
            "select musttry.approve_match(%s, %s, '{}', run_id) from musttry.pipeline_runs limit 1"
        )
        one.execute(match, (others[0], spot_id))
        two.execute("set lock_timeout = '300ms'")
        with pytest.raises(psycopg.errors.LockNotAvailable):
            two.execute(match, (others[1], spot_id))
        two.rollback()
        one.commit()
        two.execute(match, (others[1], spot_id))

    assert query(EVERYTHING) == [(1, 3, 3, 3)]
    assert query(VOUCHERS) == [(3, 3)]


def test_an_approved_candidate_cannot_move_to_another_spot(claims, review, database_url, query):
    here, there = claims(claim(), claim(area="Kadugodi"))
    review(here)
    review(there, FAR)
    [(other_spot,)] = query(
        "select spot_id from musttry.candidates where candidate_id::text = %s", there
    )
    with (
        psycopg.connect(database_url) as conn,
        pytest.raises(psycopg.errors.RaiseException, match="another Spot"),
    ):
        conn.execute(
            "select musttry.approve_match(%s, %s, '{}', run_id) from musttry.pipeline_runs limit 1",
            (here, other_spot),
        )


def test_a_match_with_no_area_does_not_block_another_branch(claims, review, query):
    """Once matched, the claim is about that Spot's area, not about every branch."""
    here, unknown, there = claims(claim(), claim(area=None), claim(area="Kadugodi"))
    review(here)
    review(unknown, PIN, MATCH)
    review(there, FAR)

    assert query("select area from musttry.spots order by created_at") == [
        ("Brookefield",),
        ("Kadugodi",),
    ]


def test_one_claim_cannot_back_two_spots(claims, musttry, review, answer_again, query):
    [first] = claims(claim())
    review(first)
    reread = answer_again(claim(dishes=["Vada"]))
    [neighbour] = claims(claim(area="Varthur"), source=OTHER_LINK)
    review(neighbour, NEARBY, NEW)
    refused = musttry("review", reread, "--pin", NEARBY, answer=MATCH)  # 1 is the neighbour

    assert refused.returncode == 1
    assert "already backs another Spot" in refused.stderr
    assert query(VOUCHERS) == [(2, 2)]
    review(reread, PIN, MATCH)  # 1 is now the Spot it does back
    assert query(VOUCHERS) == [(2, 2)]


def test_a_claim_about_an_unknown_branch_can_join_either_one(claims, review, query):
    here, there, unknown = claims(claim(), claim(area="Kadugodi"), claim(area=None))
    review(here)
    review(there, FAR)
    review(unknown, FAR, MATCH)

    assert query(
        "select s.area from musttry.spots s join musttry.candidates c using (spot_id)"
        " where candidate_id::text = %s",
        unknown,
    ) == [("Kadugodi",)]


def test_repeating_a_match_in_the_database_changes_nothing(claims, review, database_url, query):
    """The command never gets this far, but the later web page calls the same function."""
    [first] = claims(claim())
    [second] = claims(claim(), source=OTHER_LINK)
    review(first)
    with psycopg.connect(database_url) as conn:
        changed = [
            conn.execute(
                "select musttry.approve_match(%s, spot_id, '{}', run_id) from musttry.spots",
                (second,),
            ).fetchone()
            for _ in "ab"
        ]

    assert changed == [(True,), (False,)]
    assert query(EVERYTHING) == [(1, 1, 2, 2)]


def test_a_match_and_a_new_spot_for_one_person_take_turns(claims, review, database_url):
    """Otherwise neither would see that the other already uses the same claim."""
    [first] = claims(claim(), source=OTHER_LINK)
    [matched] = claims(claim())
    [edited] = claims(claim(), claim(place="Malli Mane"))[:1]  # the same page, saved again
    review(first)
    with psycopg.connect(database_url) as one, psycopg.connect(database_url) as two:
        one.execute(
            "select musttry.approve_match(%s, spot_id, '{}', run_id) from musttry.spots", (matched,)
        )
        two.execute("set lock_timeout = '300ms'")
        with pytest.raises(psycopg.errors.LockNotAvailable):
            two.execute(
                "select musttry.approve_new(%s, 12.9986, 77.7610, '{}', run_id)"
                " from musttry.pipeline_runs limit 1",
                (edited,),
            )


@pytest.mark.parametrize("stance", ["criticism", "neutral"])
def test_the_owner_is_told_when_a_claim_was_not_read_as_a_vouch(musttry, candidate, stance):
    candidate_id = candidate(stance=stance, unsure=True, unsure_reason="It may be a joke")
    result = musttry("review", candidate_id, "--pin", PIN, answer="n\n")

    assert f"Claude read this as {stance}. Approving it counts it as a Vouch." in result.stdout
