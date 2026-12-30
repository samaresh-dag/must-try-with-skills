"""`musttry status`: what the recent runs did. All notes are invented."""

import uuid

import psycopg

LINK = "https://blog.example/tiffins"
TEXT = "Asha Tiffins in Brookefield, pudi dosa ₹60, worth the walk"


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
