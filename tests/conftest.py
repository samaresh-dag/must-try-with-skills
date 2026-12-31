"""Every test gets its own empty database, built from the real migration files."""

import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from samples import CLAIM, LINK, TEXT, VERSION

REPO = Path(__file__).parent.parent
MIGRATIONS = sorted((REPO / "supabase" / "migrations").glob("*.sql"))
SERVER_URL = os.environ.get(
    "MUSTTRY_TEST_DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:54322/postgres"
)
MUSTTRY = Path(sys.executable).parent / "musttry"

# The tests create and drop databases, so they must never point at the hosted project.
if conninfo_to_dict(SERVER_URL).get("host") not in {"127.0.0.1", "localhost"}:
    raise pytest.UsageError("MUSTTRY_TEST_DATABASE_URL must point at this machine")


def _create_database(name: str, template: str = "template1") -> str:
    with psycopg.connect(SERVER_URL, autocommit=True) as conn:
        conn.execute(
            sql.SQL("create database {} template {}").format(
                sql.Identifier(name), sql.Identifier(template)
            )
        )
    return make_conninfo(SERVER_URL, dbname=name)


def _drop_database(name: str) -> None:
    with psycopg.connect(SERVER_URL, autocommit=True) as conn:
        conn.execute(sql.SQL("drop database {} with (force)").format(sql.Identifier(name)))


@pytest.fixture(scope="session")
def template_database():
    name = f"musttry_template_{uuid.uuid4().hex[:8]}"
    url = _create_database(name)
    try:
        for migration in MIGRATIONS:
            with psycopg.connect(url) as conn:
                conn.execute(migration.read_text())
        yield name
    finally:
        _drop_database(name)


@pytest.fixture
def database_url(template_database):
    name = f"musttry_test_{uuid.uuid4().hex[:8]}"
    url = _create_database(name, template_database)
    try:
        yield url
    finally:
        _drop_database(name)


@pytest.fixture
def query(database_url):
    """Read what was really saved, on a separate connection."""

    def run(statement: str, *params):
        with psycopg.connect(database_url) as conn:
            return conn.execute(statement, params).fetchall()

    return run


@pytest.fixture
def cleaned_dir(tmp_path):
    return tmp_path / "cleaned"


@pytest.fixture
def musttry_env(database_url, cleaned_dir):
    return {
        **os.environ,
        "MUSTTRY_DATABASE_URL": database_url,
        "MUSTTRY_HASH_SECRET": "only-for-tests-" * 3,
        "MUSTTRY_CLEANED_DIR": str(cleaned_dir),
    }


@pytest.fixture
def musttry(musttry_env):
    """Run the real command the way the owner does, confirming the text unless told not to."""

    def run(*args, answer="y\n", **env):
        return subprocess.run(
            [MUSTTRY, *map(str, args)],
            env={**musttry_env, **env},
            input=answer,
            capture_output=True,
            text=True,
            timeout=30,
        )

    return run


@pytest.fixture
def start_musttry(musttry_env):
    """Start the command without waiting, so a test can stop it midway."""
    started = []

    def start(*args):
        answer, typed = os.pipe()
        os.write(typed, b"y\n")
        os.close(typed)
        process = subprocess.Popen(
            [MUSTTRY, *map(str, args)],
            env=musttry_env,
            stdin=answer,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        os.close(answer)
        started.append(process)
        return process

    yield start
    for process in started:
        if process.poll() is None:
            process.kill()
        process.communicate()


@pytest.fixture
def wait_until_blocked(query):
    """Wait for a command to reach its save, which the test has locked."""

    def wait(process, table: str) -> None:
        waiting = "select count(*) from pg_locks where not granted and relation = %s::regclass"
        deadline = time.monotonic() + 20
        while query(waiting, table) == [(0,)]:
            assert process.poll() is None, process.communicate()
            assert time.monotonic() < deadline, "the command never reached the save"
            time.sleep(0.05)

    return wait


@pytest.fixture
def note(tmp_path):
    """Write an invented note to a file."""

    def write(text: str | bytes, name: str = "note.txt") -> Path:
        path = tmp_path / name
        path.write_bytes(text if isinstance(text, bytes) else text.encode())
        return path

    return write


@pytest.fixture
def passed_version(database_url):
    """Record that an extractor version has passed its score, so that `load` accepts it."""

    def record(version: str) -> None:
        with psycopg.connect(database_url) as conn:
            conn.execute(
                """
                with run as (
                    insert into musttry.pipeline_runs
                        (run_id, command, status, finished_at, counts, code_version)
                    values (gen_random_uuid(), 'score', 'succeeded', now(), '{}', 'test')
                    returning run_id
                )
                insert into musttry.extractor_scores
                    (extractor_version, test_set_hash, answers_hash, mentions, passed, results,
                     run_id)
                select %s, repeat('0', 64), repeat('0', 64), 21, true, '{"measures": []}', run_id
                from run
                """,
                (version,),
            )

    return record


@pytest.fixture
def note_id(musttry, note, query, passed_version):
    passed_version(VERSION)
    musttry("ingest", note(TEXT), "--source", LINK)
    [(raw_note_id,)] = query("select raw_note_id::text from musttry.raw_notes")
    return raw_note_id


@pytest.fixture
def answer_file(tmp_path, note_id):
    """Write an answer for the saved note, with any part changed."""

    def write(**changes):
        answer = {"raw_note_id": note_id, "extractor_version": VERSION, "items": [CLAIM]}
        path = tmp_path / f"{note_id}.json"
        path.write_text(json.dumps(answer | changes))
        return path

    return write
