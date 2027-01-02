"""Every test gets its own empty database, built from the real migration files."""

import json
import os
import subprocess
import sys
import threading
import time
import uuid
from contextlib import suppress
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from samples import LINK, PIN, TEXT, VERSION, claim, write_answer

REPO = Path(__file__).parent.parent
MIGRATIONS = sorted((REPO / "supabase" / "migrations").glob("*.sql"))
SERVER_URL = os.environ.get(
    "MUSTTRY_TEST_DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:54322/postgres"
)
# No test may reach the real Nominatim, so by default its address leads nowhere.
NOBODY_THERE = "http://127.0.0.1:9"
MUSTTRY = Path(sys.executable).parent / "musttry"

# The tests create and drop databases, so they must never point at the hosted project.
if conninfo_to_dict(SERVER_URL).get("host") not in {"127.0.0.1", "localhost"}:
    raise pytest.UsageError("MUSTTRY_TEST_DATABASE_URL must point at this machine")


# What Supabase does in every project: anything made in the public schema is open to everyone.
# Without this, a test could say "private" about something that is public on the hosted database.
OPEN_BY_DEFAULT = """
    alter default privileges in schema public
        grant all on tables to anon, authenticated, service_role;
    alter default privileges in schema public
        grant all on functions to anon, authenticated, service_role;
    alter default privileges in schema public
        grant all on sequences to anon, authenticated, service_role;
    grant usage on schema public to anon, authenticated, service_role;
"""


def pytest_addoption(parser):
    parser.addoption("--part", default="1/1", help="run one part of the tests, such as 2/4")


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config, items):
    """Deal the tests out like cards, so every test is in exactly one part."""
    typed = config.getoption("--part")
    part, _, parts = typed.partition("/")
    if not (part.isdecimal() and parts.isdecimal() and 1 <= int(part) <= int(parts)):
        raise pytest.UsageError(f"--part is like 2/4, not {typed!r}")
    items[:] = items[int(part) - 1 :: int(parts)]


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
        with psycopg.connect(url) as conn:
            conn.execute(OPEN_BY_DEFAULT)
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

    def run(statement: str, *params, **named):
        with psycopg.connect(database_url) as conn:
            return conn.execute(statement, named or params).fetchall()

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
        "MUSTTRY_NOMINATIM_URL": NOBODY_THERE,
    }


class SavedReplies:
    """Stands in for Nominatim: gives a saved reply, and keeps every request it gets."""

    def __init__(self):
        self.requests = []
        self.area_requests = []
        self.never_ends = False
        self.areas = []  # what it says about an area
        self.area_status = 200
        self.reply([])
        replies = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                url = urlsplit(self.path)
                asked = dict(parse_qsl(url.query))
                for_area = "layer" in asked
                (replies.area_requests if for_area else replies.requests).append(
                    {
                        "at": time.monotonic(),
                        "path": url.path,
                        "asked": asked,
                        "user_agent": self.headers["User-Agent"],
                    }
                )
                if for_area:
                    self.send_response(replies.area_status)
                    self.end_headers()
                    self.wfile.write(json.dumps(replies.areas).encode())
                    return
                self.send_response(replies.status)
                self.end_headers()
                if not replies.never_ends:
                    self.wfile.write(replies.body)
                    return
                with suppress(OSError):  # until the caller hangs up
                    while True:
                        self.wfile.write(b" ")
                        time.sleep(0.5)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def reply(self, body, status=200):
        self.body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.status = status


@pytest.fixture
def nominatim(musttry_env):
    replies = SavedReplies()
    musttry_env["MUSTTRY_NOMINATIM_URL"] = replies.url
    yield replies
    replies.server.shutdown()
    replies.server.server_close()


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

    return partial(write_answer, tmp_path, note_id)


@pytest.fixture
def candidate(musttry, answer_file, query):
    """Load one claim, and return its Candidate's ID."""

    def load(**changes):
        musttry("load", answer_file(items=[claim(**changes)]))
        [(candidate_id,)] = query("select candidate_id::text from musttry.candidates")
        return candidate_id

    return load


@pytest.fixture
def claims(musttry, note, query, passed_version, tmp_path):
    """Save a note with these claims, and return their Candidates' IDs in order."""
    passed_version(VERSION)

    def save(*items, source=LINK, people=(), posted_on=None):
        quotes = [f"{item['person'] or 'someone'}: {item['evidence']}" for item in items]
        names = {f"PERSON_{n}": name for n, name in enumerate(people, start=1)}
        text = f"Notes from {source}\n" + "\n".join(quotes)
        for stand_in, name in names.items():
            text = text.replace(stand_in, name)
        listed = ["--people", ",".join(people)] if people else []
        dated = ["--posted-on", posted_on] if posted_on else []
        saved = musttry("ingest", note(text), "--source", source, *listed, *dated)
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


@pytest.fixture
def live_spot(claims, review, query):
    """Put the invented place live, and return its Spot's ID."""
    review(claims(claim())[0])
    [(spot_id,)] = query("select spot_id::text from musttry.spots")
    return spot_id
