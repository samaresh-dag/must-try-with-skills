"""Every run is logged, and a failure is loud. All notes are invented."""

import signal
import subprocess
import time
import uuid

import psycopg
import pytest
from samples import LINK, TEXT

RUNS = (
    "select command, status, counts, error_message from musttry.pipeline_runs order by started_at"
)


def test_a_successful_run_is_logged_with_its_counts(musttry, note, query):
    musttry("ingest", note(TEXT), "--source", LINK)
    musttry("ingest", note(TEXT), "--source", LINK)

    assert query(RUNS) == [
        ("ingest", "succeeded", {"saved": 1, "duplicate": 0}, None),
        ("ingest", "succeeded", {"saved": 0, "duplicate": 1}, None),
    ]
    assert query("select bool_and(finished_at >= started_at) from musttry.pipeline_runs") == [
        (True,)
    ]


def test_a_raw_note_points_to_the_run_that_saved_it(musttry, note, query):
    musttry("ingest", note(TEXT), "--source", LINK)
    musttry("ingest", note(TEXT), "--source", LINK)

    assert query(
        "select r.counts from musttry.raw_notes n join musttry.pipeline_runs r using (run_id)"
    ) == [({"saved": 1, "duplicate": 0},)]


def test_a_run_records_the_code_version(musttry, note, query):
    musttry("ingest", note(TEXT), "--source", LINK)

    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    [(version,)] = query("select code_version from musttry.pipeline_runs")
    assert commit.startswith(version.removesuffix("-dirty"))
    assert len(version.removesuffix("-dirty")) >= 12


@pytest.mark.parametrize(
    ("text", "extra", "message"),
    [
        pytest.param(None, [], "note file doesn't exist", id="missing file"),
        pytest.param(" \n ", [], "note is empty", id="empty note"),
        pytest.param("\u200b\u2060", [], "note is empty", id="only invisible characters"),
        pytest.param(b"caf\xe9 secret", [], "isn't UTF-8", id="not utf-8"),
        pytest.param("a\x00b", [], "NUL", id="nul byte"),
        pytest.param(TEXT, ["--source", "ravi_92"], "http", id="not a link"),
        pytest.param(TEXT, ["--source", "https://[bad"], "http", id="broken link"),
        pytest.param(TEXT, ["--source", "https://ravi:pw@blog.example"], "password", id="login"),
        pytest.param(TEXT, ["--posted-on", "last week"], "YYYY-MM-DD", id="bad date"),
        pytest.param(TEXT, ["--posted-on", "2999-01-01"], "future", id="future date"),
    ],
)
def test_a_failure_is_loud_and_logged(musttry, note, query, tmp_path, text, extra, message):
    path = tmp_path / "ravi_92.txt" if text is None else note(text, "ravi_92.txt")
    result = musttry("ingest", path, "--source", LINK, *extra)

    assert result.returncode == 1
    assert message in result.stderr
    assert "Traceback" not in result.stderr
    [(command, status, counts, error)] = query(RUNS)
    assert (command, status, counts) == ("ingest", "failed", None)
    assert message in error
    assert "ravi" not in error, "file names and links may hold a real name"
    assert query("select count(*) from musttry.raw_notes") == [(0,)]


def test_an_unreachable_database_fails_with_a_clear_message(musttry, note):
    result = musttry(
        "ingest",
        note(TEXT),
        "--source",
        LINK,
        MUSTTRY_DATABASE_URL="postgresql://postgres:hunter2@127.0.0.1:1/postgres",
    )

    assert result.returncode == 1
    assert "can't reach the database" in result.stderr
    assert "hunter2" not in result.stderr
    assert "Traceback" not in result.stderr


def test_a_missing_database_setting_is_explained(musttry, note):
    result = musttry("ingest", note(TEXT), "--source", LINK, MUSTTRY_DATABASE_URL="")

    assert result.returncode == 1
    assert "MUSTTRY_DATABASE_URL" in result.stderr


@pytest.fixture
def stuck_ingest(start_musttry, note, query, database_url):
    """An ingest that has started its run but can't finish saving the note."""
    with psycopg.connect(database_url) as blocker:
        blocker.execute("lock table musttry.raw_notes in exclusive mode")
        process = start_musttry("ingest", note(TEXT), "--source", LINK)
        waiting = "select count(*) from pg_locks where not granted and relation = %s::regclass"
        deadline = time.monotonic() + 20
        while query(waiting, "musttry.raw_notes") == [(0,)]:
            assert process.poll() is None, process.communicate()
            assert time.monotonic() < deadline, "ingest never reached the save"
            time.sleep(0.05)
        yield process


@pytest.mark.parametrize("stop", [signal.SIGINT, signal.SIGTERM])
def test_stopping_midway_saves_nothing_and_is_logged(stuck_ingest, query, stop):
    stuck_ingest.send_signal(stop)
    _, stderr = stuck_ingest.communicate(timeout=20)

    assert stuck_ingest.returncode == 130
    assert "stopped before it finished" in stderr
    assert "musttry status" in stderr
    assert query(RUNS) == [("ingest", "failed", None, "stopped before it finished")]
    assert query("select count(*) from musttry.raw_notes") == [(0,)]


def test_a_hard_kill_saves_nothing_and_never_looks_successful(stuck_ingest, query):
    stuck_ingest.kill()
    stuck_ingest.communicate(timeout=20)

    assert query(RUNS) == [("ingest", "running", None, None)]
    assert query("select count(*) from musttry.raw_notes") == [(0,)]


def test_an_unexpected_failure_is_logged_without_quoting_the_note(
    musttry, note, query, database_url
):
    # Postgres quotes the whole refused row in its own error message.
    with psycopg.connect(database_url) as conn:
        conn.execute(
            "alter table musttry.raw_notes add constraint broken check (length(cleaned_text) < 5)"
        )
    result = musttry("ingest", note(TEXT), "--source", LINK)

    assert result.returncode == 1
    [(_, status, _, error)] = query(RUNS)
    assert status == "failed"
    for message in (result.stderr, error):
        assert "CheckViolation" in message
        assert "Asha" not in message
        assert "blog.example" not in message


@pytest.mark.parametrize("args", [["status"], ["ingest", "note.txt", "--source", LINK]])
def test_missing_tables_say_how_to_create_them(musttry, database_url, args):
    with psycopg.connect(database_url) as conn:
        conn.execute("drop schema musttry cascade")
    result = musttry(*args)

    assert result.returncode == 1
    assert "supabase migration up" in result.stderr


def test_a_refused_note_is_not_quoted_in_the_database_server_log(musttry, note, database_url):
    ours, control = f"ours-{uuid.uuid4().hex}", f"control-{uuid.uuid4().hex}"
    with psycopg.connect(database_url, autocommit=True) as conn:
        conn.execute(
            "alter table musttry.raw_notes add constraint broken check (length(cleaned_text) < 5)"
        )
        assert musttry("ingest", note(ours), "--source", LINK).returncode == 1
        # The same refusal on an ordinary connection, to prove that this log would show it.
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(
                """
                insert into musttry.raw_notes
                    (source_type, source_id, content_hash, cleaned_text, run_id)
                values ('web', 'x', repeat('0', 64), %s, gen_random_uuid())
                """,
                (control,),
            )
    log = ""
    deadline = time.monotonic() + 10
    while control not in log and time.monotonic() < deadline:
        shown = subprocess.run(
            ["docker", "logs", "--since", "2m", "supabase_db_mustTry"],
            capture_output=True,
            text=True,
            check=True,
        )
        log = shown.stdout + shown.stderr

    assert control in log
    assert ours not in log
