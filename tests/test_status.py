"""`musttry status`: what the recent runs did. All notes are invented."""

import re
import uuid

import psycopg
from samples import CLAIM, LINK, TEXT, claim


def test_status_shows_recent_runs_newest_first(musttry, note, tmp_path):
    musttry("ingest", note(TEXT), "--source", LINK)
    musttry("ingest", tmp_path / "missing.txt", "--source", LINK)
    result = musttry("status")

    assert result.returncode == 0, result.stderr
    newest, oldest = [line for line in result.stdout.splitlines() if "ingest" in line]
    assert "failed" in newest
    assert "the note file doesn't exist" in newest
    assert "succeeded" in oldest
    assert "saved 1, duplicate 0" in oldest


def test_status_says_so_when_nothing_has_run(musttry):
    result = musttry("status")

    assert result.returncode == 0, result.stderr
    assert "No runs yet" in result.stdout


def test_status_shows_only_the_ten_latest_runs(musttry, database_url):
    with psycopg.connect(database_url) as conn:
        for minutes in range(12):
            conn.execute(
                """
                insert into musttry.pipeline_runs
                    (run_id, command, status, started_at, finished_at, counts, code_version)
                values (%s, %s, 'succeeded', now() - make_interval(mins => %s), now(), '{}', 'x')
                """,
                (uuid.uuid4(), f"command-{minutes}.", minutes),
            )
    result = musttry("status")

    shown = [line for line in result.stdout.splitlines() if "command-" in line]
    assert len(shown) == 10
    assert "command-0." in shown[0]
    assert "command-9." in shown[-1]


def test_an_unfinished_run_is_not_mistaken_for_a_good_one(musttry, database_url):
    with psycopg.connect(database_url) as conn:
        conn.execute(
            "insert into musttry.pipeline_runs (run_id, command, code_version)"
            " values (gen_random_uuid(), 'ingest', 'x')"
        )
    result = musttry("status")

    assert "running" in result.stdout
    assert "still going, or was killed" in result.stdout


def test_looking_at_the_status_is_not_logged_as_a_run(musttry, query):
    musttry("status")

    assert query("select count(*) from musttry.pipeline_runs") == [(0,)]


def test_status_shows_who_waits_and_why_others_were_rejected(musttry, answer_file):
    sarcasm = {"unsure": True, "unsure_reason": "It may be sarcasm"}
    items = [
        CLAIM,
        CLAIM | {"place": "Malli Mane", "area": None, "dishes": []},
        claim(place="Benne Corner", stance="neutral", **sarcasm),
        CLAIM | {"place": "Too Dear", "price_inr": 560066},
        CLAIM | {"place": "Too Cheap", "price_inr": 1},
        CLAIM | {"place": None},
    ]
    musttry("load", answer_file(items=items))
    result = musttry("status")

    assert result.returncode == 0, result.stderr
    waiting, rejected = result.stdout.split("Waiting Candidates: 3")[1].split("Rejected: 3")
    ids, lines = zip(
        *(line.split(maxsplit=1) for line in waiting.strip().splitlines()), strict=True
    )
    assert all(re.fullmatch("[0-9a-f]{8}", short_id) for short_id in ids)
    assert list(lines) == [
        "pending     Asha Tiffins, Brookefield",
        "needs_dish  Malli Mane, area unknown",
        "pending     Benne Corner, Brookefield (unsure: It may be sarcasm)",
    ]
    rejected, superseded = rejected.split("Superseded: ")
    assert superseded.strip() == "0"
    assert [line.split()[:2] for line in rejected.strip().splitlines()] == [
        ["2", "price_out_of_range"],
        ["1", "no_place_name"],
    ]


def test_status_says_so_when_no_candidate_waits(musttry):
    result = musttry("status")

    assert "Waiting Candidates: 0" in result.stdout
    assert "Rejected: 0" in result.stdout


def test_a_line_break_in_a_claim_cannot_fake_a_status_line(musttry, answer_file):
    musttry("load", answer_file(items=[CLAIM | {"place": "Asha\n\nRejected: 9"}]))
    result = musttry("status")

    assert "Rejected: 9" not in result.stdout.splitlines()
    assert "  pending     Asha Rejected: 9, Brookefield" in result.stdout
