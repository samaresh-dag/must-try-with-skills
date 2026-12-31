"""Replaying a bad extraction: a newer version re-reads a note. All notes are invented.

A newer reading replaces what the owner hasn't decided, and never what the owner has.
"""

import time

import psycopg
import pytest
from psycopg.types.json import Jsonb
from samples import CLAIM, LINK, VERSION, claim, write_answer

V2 = "claude-opus-5-6@skill-v2"
V3 = "claude-opus-5-6@skill-v3"
OTHER = CLAIM | {"place": "Malli Mane"}
CANDIDATES = (
    "select e.extractor_version, item_number, state, reject_reason, by.extractor_version"
    " from musttry.candidates join musttry.extractions e using (extraction_id)"
    " left join musttry.extractions by on by.extraction_id = superseded_by"
    " order by e.loaded_at, item_number"
)
WAITING_FOR_A_LOCK = (
    "select count(*) from pg_stat_activity"
    " where datname = current_database() and wait_event_type = 'Lock'"
)
EVERYTHING = "select * from musttry.candidates order by candidate_id"


@pytest.fixture
def load(musttry, answer_file, passed_version):
    """Load what one version of the extractor said about the note."""

    def run(version, *items, **options):
        passed_version(version)
        result = musttry(
            "load", answer_file(extractor_version=version, items=list(items)), **options
        )
        assert result.returncode == 0, result.stderr
        return result

    return run


@pytest.fixture
def reject(musttry, query):
    """The owner rejects one claim of one version."""

    def run(version, item_number=1, reason="misread"):
        [(candidate_id,)] = query(
            "select candidate_id::text from musttry.candidates"
            " join musttry.extractions using (extraction_id)"
            " where extractor_version = %s and item_number = %s",
            version,
            item_number,
        )
        result = musttry("reject", candidate_id, reason)
        assert result.returncode == 0, result.stderr

    return run


def test_a_newer_version_supersedes_undecided_candidates_and_keeps_them(load, query):
    load(VERSION, CLAIM, CLAIM | {"dishes": []}, CLAIM | {"place": None})
    result = load(V2, CLAIM)

    assert query(CANDIDATES) == [
        (VERSION, 1, "superseded", None, V2),
        (VERSION, 2, "superseded", None, V2),
        (VERSION, 3, "superseded", "no_place_name", V2),  # why the gate rejected it stays known
        (V2, 1, "pending", None, None),
    ]
    assert "Superseded 3 older Candidates" in result.stdout
    assert query(
        "select distinct command, counts ->> 'superseded' from musttry.candidates"
        " join musttry.pipeline_runs r on r.run_id = changed_by_run"
    ) == [("load", "3")]


def test_the_owner_is_told_what_will_be_superseded_before_saying_yes(
    musttry, load, answer_file, passed_version, query
):
    load(VERSION, CLAIM, OTHER)
    passed_version(V2)
    before = query(EVERYTHING)
    result = musttry("load", answer_file(extractor_version=V2), answer="n\n")

    assert result.returncode == 1
    assert f"2 undecided Candidates from {VERSION} will be superseded" in result.stdout
    assert query(EVERYTHING) == before


def test_a_newer_version_that_finds_nothing_still_supersedes(load, query):
    load(VERSION, CLAIM)
    load(V2)

    assert query(CANDIDATES) == [(VERSION, 1, "superseded", None, V2)]


def test_a_third_version_leaves_the_first_replacement_on_record(load, query):
    load(VERSION, CLAIM)
    load(V2, CLAIM)
    load(V3, CLAIM)

    assert query(CANDIDATES) == [
        (VERSION, 1, "superseded", None, V2),
        (V2, 1, "superseded", None, V3),
        (V3, 1, "pending", None, None),
    ]


def test_running_the_same_replay_twice_changes_nothing(load, reject, query):
    load(VERSION, CLAIM, OTHER)
    reject(VERSION)
    load(V2, CLAIM | {"dishes": ["Vada"]}, OTHER)
    before = query(EVERYTHING), query("select count(*) from musttry.check_results")
    result = load(V2, CLAIM | {"dishes": ["Vada"]}, OTHER)

    assert "Nothing changed" in result.stdout
    assert (query(EVERYTHING), query("select count(*) from musttry.check_results")) == before


def test_loading_the_old_answer_again_does_not_bring_it_back(load, query):
    load(VERSION, CLAIM)
    load(V2, CLAIM)
    before = query(EVERYTHING)
    result = load(VERSION, CLAIM)

    assert "will be superseded" not in result.stdout
    assert query(EVERYTHING) == before


def test_an_old_answer_that_never_had_candidates_does_not_replace_a_newer_one(
    load, note_id, database_url, query
):
    with psycopg.connect(database_url) as conn:
        conn.execute(
            "insert into musttry.extractions (raw_note_id, extractor_version, answer, run_id)"
            " select %s, %s, %s, run_id from musttry.pipeline_runs limit 1",
            (note_id, VERSION, Jsonb({"items": [CLAIM]})),
        )
    load(V2, CLAIM)
    load(VERSION, CLAIM)

    assert query(CANDIDATES) == [
        (VERSION, 1, "superseded", None, V2),
        (V2, 1, "pending", None, None),
    ]


def test_another_note_is_left_alone(musttry, load, note, query, tmp_path):
    load(VERSION, CLAIM)
    text = "Malli Mane, pudi dosa ₹60, worth the walk"
    musttry("ingest", note(text), "--source", LINK + "/2")
    [(other_note,)] = query(
        "select raw_note_id::text from musttry.raw_notes where source_id like '%%/2'"
    )
    musttry("load", write_answer(tmp_path, other_note, items=[OTHER]))
    load(V2, CLAIM)

    assert query("select state from musttry.candidates where place = 'Malli Mane'") == [
        ("pending",)
    ]


def test_a_replay_changes_nothing_the_owner_decided(load, reject, query):
    load(VERSION, CLAIM, OTHER, CLAIM | {"place": "Benne Corner"})
    reject(VERSION, 1, "not_must_try")
    reject(VERSION, 2, "misread")
    decided = "select * from musttry.candidates where decided_at is not null order by item_number"
    before = query(decided)
    load(V2, CLAIM, OTHER | {"dishes": ["Vada"]})

    assert len(before) == 2
    assert query(decided) == before
    assert [row[:4] for row in query(CANDIDATES)] == [
        (VERSION, 1, "rejected", "not_must_try"),
        (VERSION, 2, "rejected", "misread"),
        (VERSION, 3, "superseded", None),
        (V2, 1, "rejected", "already_decided"),  # the same claim, so the owner isn't asked twice
        (V2, 2, "pending", None),  # a different reading, so the owner is
    ]


def test_the_check_records_whether_a_claim_was_decided_before(load, reject, query):
    load(VERSION, CLAIM, OTHER)
    reject(VERSION, 1)
    reject(VERSION, 2)
    load(V2, CLAIM, OTHER | {"dishes": ["Vada"], "price_inr": None, "price_kind": None}, claim())

    assert query(
        "select item_number, outcome, observed from musttry.check_results"
        " join musttry.candidates using (candidate_id) join musttry.extractions"
        " using (extraction_id) where check_name = 'not_decided_before'"
        " and extractor_version = %s order by 1",
        V2,
    ) == [
        (1, "failed", "same as the decision"),
        (2, "passed", "differs in dishes, price_inr, price_kind"),
        (3, "failed", "same as the decision"),  # said twice, but decided once
    ]


@pytest.mark.parametrize(
    ("changes", "same"),
    [
        ({"place": "ASHA  tiffins!"}, True),
        ({"dishes": ["pudi dosa"]}, True),
        ({"evidence": "worth the walk"}, True),
        ({"area": None}, False),
        ({"strength": "weak", "unsure": True, "unsure_reason": "Faint praise"}, False),
        ({"unsure": True, "unsure_reason": "It may be sarcasm"}, False),
        ({"stance": "neutral", "unsure": True, "unsure_reason": "It may be a question"}, False),
        ({"dishes": ["Pudi dosa", "Vada"]}, False),
        ({"price_inr": 70}, False),
        ({"price_kind": None}, False),
    ],
)
def test_what_counts_as_the_same_claim(load, reject, query, changes, same):
    load(VERSION, CLAIM)
    reject(VERSION)
    result = load(V2, claim(**changes))

    assert query(CANDIDATES)[1][2:4] == (
        ("rejected", "already_decided") if same else ("pending", None)
    )
    assert ("differs from 1 of" in result.stdout) == (not same)


def test_two_branches_are_matched_to_the_decision_about_the_same_area(load, reject, query):
    kadugodi = CLAIM | {"area": "Kadugodi"}
    load(VERSION, CLAIM, kadugodi)
    reject(VERSION, 2)
    load(V2, CLAIM, kadugodi)

    assert [row[2:4] for row in query(CANDIDATES)] == [
        ("superseded", None),
        ("rejected", "misread"),
        ("pending", None),
        ("rejected", "already_decided"),
    ]


def test_differences_on_decided_candidates_are_listed(musttry, load, reject):
    load(VERSION, CLAIM, OTHER, CLAIM | {"place": "Benne Corner"})
    for item_number in (1, 2, 3):
        reject(VERSION, item_number)
    changed = {"dishes": ["Vada", "Idli"], "price_inr": None, "price_kind": None}
    loaded = load(V2, CLAIM | changed, CLAIM | {"place": "Benne Corner"})

    expected = [
        "Asha Tiffins, Brookefield: rejected as misread; "
        "dishes: Pudi dosa -> Vada, Idli; price_inr: 60 -> unknown; price_kind: dish -> unknown",
        "Malli Mane, Brookefield: rejected as misread; not in the newest answer",
    ]
    for output in (loaded.stdout, musttry("status").stdout):
        assert "The newest reading differs from 2 of your decisions" in output
        listed = output.split("which stand:")[1].strip().splitlines()[:2]
        assert [line.strip().split(maxsplit=1)[1] for line in listed] == expected


def test_a_decided_claim_that_now_fails_a_check_is_listed_too(load, reject, query):
    load(VERSION, CLAIM)
    reject(VERSION)
    result = load(V2, CLAIM | {"strength": "weak"})

    assert query(CANDIDATES)[1][2:4] == ("rejected", "praise_too_weak")
    assert "strength: strong -> weak" in result.stdout


def test_nothing_is_listed_when_the_newest_reading_agrees(musttry, load, reject):
    load(VERSION, CLAIM)
    reject(VERSION)
    result = load(V2, CLAIM)

    assert "of your decisions" not in result.stdout
    assert "of your decisions" not in musttry("status").stdout


def test_deciding_the_new_reading_settles_the_difference(musttry, load, reject, query):
    vada = CLAIM | {"dishes": ["Vada"]}
    load(VERSION, CLAIM)
    reject(VERSION)
    load(V2, vada)
    reject(V2, 1, "not_must_try")
    assert "of your decisions" not in musttry("status").stdout

    load(V3, vada)
    assert query(CANDIDATES)[2][2:4] == ("rejected", "already_decided")
    assert "of your decisions" not in musttry("status").stdout


def test_a_superseded_candidate_can_no_longer_be_rejected(musttry, load, query):
    load(VERSION, CLAIM)
    load(V2, CLAIM)
    [(old,)] = query("select candidate_id::text from musttry.candidates where state = 'superseded'")
    result = musttry("reject", old, "misread")

    assert result.returncode == 1
    assert "superseded" in result.stderr
    assert query(CANDIDATES)[0][2] == "superseded"


def test_status_shows_only_the_newest_reading_as_waiting(musttry, load):
    load(VERSION, CLAIM, CLAIM | {"price_inr": 1})
    load(V2, OTHER)
    shown = musttry("status").stdout

    assert "Waiting Candidates: 1" in shown
    assert "Malli Mane" in shown
    assert "Rejected: 0" in shown
    assert "Superseded: 2" in shown


def test_two_versions_loaded_at_once_leave_only_one_waiting(
    start_musttry, wait_until_blocked, note_id, passed_version, tmp_path, query, database_url
):
    passed_version(V2)
    (tmp_path / "v2").mkdir()
    first = write_answer(tmp_path, note_id)
    second = write_answer(tmp_path / "v2", note_id, extractor_version=V2)
    with psycopg.connect(database_url) as blocker:
        blocker.execute("lock table musttry.extractions in exclusive mode")
        processes = [start_musttry("load", first)]
        wait_until_blocked(processes[0], "musttry.extractions")
        processes.append(start_musttry("load", second))
        deadline = time.monotonic() + 20
        while query(WAITING_FOR_A_LOCK) != [(2,)]:
            assert time.monotonic() < deadline, "the second load never had to wait"
            time.sleep(0.05)
    for process in processes:
        process.communicate(timeout=20)
        assert process.returncode == 0

    assert query("select state, count(*) from musttry.candidates group by 1 order by 1") == [
        ("pending", 1),
        ("superseded", 1),
    ]


@pytest.mark.parametrize(
    "statement",
    [
        "update musttry.candidates set state = 'superseded'",
        "update musttry.candidates set superseded_by = extraction_id",
        "update musttry.candidates set state = 'superseded', superseded_by = extraction_id",
        "update musttry.candidates set decided_at = now(), changed_by_run = run_id",
        "delete from musttry.candidates",
    ],
)
def test_the_database_refuses_a_half_recorded_change(load, database_url, statement):
    load(VERSION, CLAIM)

    with psycopg.connect(database_url) as conn, pytest.raises(psycopg.errors.IntegrityError):
        conn.execute(statement)


def test_a_reading_rejected_two_versions_ago_is_not_asked_again(musttry, load, reject, query):
    load(VERSION, CLAIM)
    reject(VERSION)
    load(V2, CLAIM | {"dishes": ["Vada"]})
    reject(V2)
    load(V3, CLAIM)

    assert query(CANDIDATES)[2][2:4] == ("rejected", "already_decided")
    assert "of your decisions" not in musttry("status").stdout


def test_a_branch_is_not_mistaken_for_another_one_that_is_gone(load, reject):
    load(VERSION, CLAIM, CLAIM | {"area": "Kadugodi"})
    reject(VERSION, 2)
    result = load(V2, CLAIM)

    assert "Kadugodi: rejected as misread; not in the newest answer" in result.stdout


def test_a_load_waits_for_a_decision_being_made(
    start_musttry, load, answer_file, passed_version, query, database_url
):
    load(VERSION, CLAIM)
    passed_version(V2)
    with psycopg.connect(database_url) as owner:
        owner.execute(
            "select musttry.reject_candidate(candidate_id, 'misread', run_id)"
            " from musttry.candidates"
        )
        process = start_musttry("load", answer_file(extractor_version=V2))
        deadline = time.monotonic() + 20
        while query(WAITING_FOR_A_LOCK) != [(1,)]:
            assert time.monotonic() < deadline, "the load never had to wait"
            time.sleep(0.05)
    process.communicate(timeout=20)

    assert process.returncode == 0
    assert [row[2:4] for row in query(CANDIDATES)] == [
        ("rejected", "misread"),
        ("rejected", "already_decided"),
    ]


def test_a_load_that_only_supersedes_says_so(load, database_url):
    """As when two versions were loaded before replays existed."""
    load(VERSION, CLAIM)
    load(V2)
    with psycopg.connect(database_url) as conn:
        conn.execute(
            "update musttry.candidates set state = 'pending', superseded_by = null,"
            " changed_by_run = null"
        )
    result = load(V2)

    assert "Superseded 1 older Candidate" in result.stdout
    assert "Nothing changed" not in result.stdout


@pytest.mark.parametrize(
    "changes",
    [
        "reject_reason = 'evidence_not_found', decided_at = now(), changed_by_run = run_id",
        "reject_reason = 'misread'",
    ],
)
def test_the_database_keeps_the_owners_reasons_and_the_gates_apart(load, database_url, changes):
    load(VERSION, CLAIM)

    with psycopg.connect(database_url) as conn, pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(f"update musttry.candidates set state = 'rejected', {changes}")
