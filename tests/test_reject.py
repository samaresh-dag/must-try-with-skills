"""`musttry reject`: the owner turns a Candidate away. All notes are invented."""

import psycopg
import pytest
from samples import CLAIM, claim

DECISION = (
    "select state, reject_reason, decided_at is not null, r.command from musttry.candidates"
    " left join musttry.pipeline_runs r on r.run_id = changed_by_run order by item_number"
)
SARCASM = {"unsure": True, "unsure_reason": "It may be sarcasm"}


@pytest.fixture
def candidate(musttry, answer_file, query):
    """Load one claim, and return its Candidate's ID."""

    def load(**changes):
        musttry("load", answer_file(items=[claim(**changes)]))
        [(candidate_id,)] = query("select candidate_id::text from musttry.candidates")
        return candidate_id

    return load


@pytest.mark.parametrize("reason", ["not_must_try", "misread", "closed_down"])
def test_the_owner_rejects_a_candidate_with_a_reason(musttry, candidate, query, reason):
    result = musttry("reject", candidate(), reason)

    assert result.returncode == 0, result.stderr
    assert "Asha Tiffins, Brookefield" in result.stdout
    assert query(DECISION) == [("rejected", reason, True, "reject")]


@pytest.mark.parametrize("changes", [{"dishes": []}, {"stance": "neutral", **SARCASM}])
def test_every_kind_of_waiting_candidate_can_be_rejected(musttry, candidate, query, changes):
    result = musttry("reject", candidate(**changes), "not_must_try")

    assert result.returncode == 0, result.stderr
    assert query(DECISION) == [("rejected", "not_must_try", True, "reject")]


def test_the_short_id_shown_by_status_is_enough(musttry, candidate, query):
    candidate()
    [line] = [x for x in musttry("status").stdout.splitlines() if "Asha Tiffins" in x]
    result = musttry("reject", line.split()[0], "misread")

    assert result.returncode == 0, result.stderr
    assert query(DECISION) == [("rejected", "misread", True, "reject")]


def test_a_reason_is_required(musttry, candidate, query):
    result = musttry("reject", candidate())

    assert result.returncode != 0
    assert query(DECISION) == [("pending", None, False, None)]


@pytest.mark.parametrize("reason", ["made_up", "", "not_a_vouch", "already_decided"])
def test_only_the_owners_own_reasons_are_accepted(musttry, candidate, query, reason):
    result = musttry("reject", candidate(), reason)

    assert result.returncode == 1
    assert "not_must_try" in result.stderr  # says which ones there are
    assert query(DECISION) == [("pending", None, False, None)]


def test_nothing_changes_without_a_yes(musttry, candidate, query):
    result = musttry("reject", candidate(), "misread", answer="n\n")

    assert result.returncode == 1
    assert "nothing was saved" in result.stderr
    assert query(DECISION) == [("pending", None, False, None)]


def test_rejecting_twice_changes_nothing(musttry, candidate, query):
    candidate_id = candidate()
    musttry("reject", candidate_id, "misread")
    before = query("select * from musttry.candidates")
    result = musttry("reject", candidate_id, "misread")

    assert result.returncode == 0, result.stderr
    assert "Nothing changed" in result.stdout
    assert query("select * from musttry.candidates") == before


def test_a_decision_stands_even_against_another_reason(musttry, candidate, query):
    candidate_id = candidate()
    musttry("reject", candidate_id, "misread")
    result = musttry("reject", candidate_id, "not_must_try")

    assert result.returncode == 1
    assert "already" in result.stderr
    assert query(DECISION) == [("rejected", "misread", True, "reject")]


def test_a_candidate_the_gate_rejected_is_not_waiting(musttry, candidate, query):
    result = musttry("reject", candidate(price_inr=1), "not_must_try")

    assert result.returncode == 1
    assert "isn't waiting" in result.stderr
    assert query(DECISION) == [("rejected", "price_out_of_range", False, None)]


@pytest.mark.parametrize("wrong", ["00000000", "asha", "%%%%%%%%", ""])
def test_an_id_that_matches_nothing_is_refused(musttry, candidate, query, wrong):
    candidate()
    result = musttry("reject", wrong, "misread")

    assert result.returncode == 1
    assert "status" in result.stderr
    assert query(DECISION) == [("pending", None, False, None)]


def test_an_id_that_matches_two_candidates_is_refused(musttry, answer_file, database_url, query):
    musttry("load", answer_file())
    with psycopg.connect(database_url) as conn:
        for last in "12":
            conn.execute(
                "insert into musttry.candidates (candidate_id, extraction_id, item_number, state,"
                " place, stance, dishes, evidence, run_id)"
                " select %s, extraction_id, 1 + %s, 'pending', 'Twin', 'neutral', '{}', 'x', run_id"
                " from musttry.candidates where item_number = 1",
                (f"abcdef12-0000-4000-8000-00000000000{last}", int(last)),
            )
    result = musttry("reject", "abcdef12", "misread")

    assert result.returncode == 1
    assert "more than one" in result.stderr
    assert query("select count(*) from musttry.candidates where state = 'pending'") == [(3,)]


def test_the_database_itself_refuses_a_rejection_without_an_owners_reason(
    musttry, candidate, database_url
):
    candidate_id = candidate()
    for reason in (None, "price_out_of_range"):
        with psycopg.connect(database_url) as conn, pytest.raises(psycopg.errors.RaiseException):
            conn.execute(
                "select musttry.reject_candidate(%s, %s, run_id) from musttry.pipeline_runs"
                " limit 1",
                (candidate_id, reason),
            )


@pytest.mark.parametrize(
    "statement",
    [
        "update musttry.candidates set state = 'pending', reject_reason = null, decided_at = null,"
        " changed_by_run = null",
        "update musttry.candidates set reject_reason = 'closed_down'",
        "update musttry.candidates set dishes = '{Vada}'",
        "delete from musttry.candidates",
        "truncate musttry.candidates cascade",
    ],
)
def test_the_database_refuses_to_change_a_decision(musttry, candidate, database_url, statement):
    musttry("reject", candidate(), "misread")

    with psycopg.connect(database_url) as conn, pytest.raises(psycopg.errors.RestrictViolation):
        conn.execute(statement)


def test_a_rejected_candidate_leaves_the_waiting_list(musttry, answer_file, query):
    musttry("load", answer_file(items=[CLAIM, CLAIM | {"place": "Malli Mane"}]))
    [(first,)] = query("select candidate_id::text from musttry.candidates where item_number = 1")
    musttry("reject", first, "closed_down")
    shown = musttry("status").stdout

    assert "Waiting Candidates: 1" in shown
    assert "Malli Mane" in shown
    assert "closed_down" in shown
