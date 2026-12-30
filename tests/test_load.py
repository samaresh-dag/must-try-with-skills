"""`musttry load`: save Claude's answer with its version, or refuse it.

All notes and answers are invented, and nothing here calls Claude.
"""

import json
import signal

import psycopg
import pytest
from samples import LINK, TEXT

VERSION = "claude-opus-5-6@skill-v1"
CLAIM = {
    "person": None,
    "place": "Asha Tiffins",
    "area": "Brookefield",
    "stance": "vouch",
    "dishes": ["Pudi dosa"],
    "price_inr": 60,
    "price_kind": "dish",
    "unsure": False,
    "unsure_reason": None,
    "evidence": "pudi dosa ₹60, worth the walk",
}
SAVED = "select raw_note_id::text, extractor_version, answer from musttry.extractions"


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


def test_an_answer_is_saved_with_its_version_and_run(musttry, note_id, answer_file, query):
    result = musttry("load", answer_file())

    assert result.returncode == 0, result.stderr
    assert query(SAVED) == [(note_id, VERSION, {"items": [CLAIM]})]
    assert query(
        "select r.command, r.status, r.counts"
        " from musttry.extractions join musttry.pipeline_runs r using (run_id)"
    ) == [("load", "succeeded", {"saved": 1, "duplicate": 0, "claims": 1})]


def assert_refused(result, query, message):
    assert result.returncode == 1
    assert message in result.stderr
    assert "Traceback" not in result.stderr
    assert query("select count(*) from musttry.extractions") == [(0,)]
    [(status, error)] = query(
        "select status, error_message from musttry.pipeline_runs where command = 'load'"
    )
    assert status == "failed"
    assert message in error


@pytest.mark.parametrize(
    ("content", "message"),
    [
        pytest.param(None, "answer file doesn't exist", id="missing file"),
        pytest.param(b"", "isn't valid JSON", id="empty file"),
        pytest.param(b'{"raw_note_id": "7f3a', "isn't valid JSON", id="cut-off file"),
        pytest.param(b"caf\xe9", "isn't valid JSON", id="not utf-8"),
        pytest.param(b"[]", "agreed format", id="not an object"),
    ],
)
def test_a_broken_file_is_refused(musttry, answer_file, query, content, message):
    path = answer_file()
    path.unlink() if content is None else path.write_bytes(content)

    assert_refused(musttry("load", path), query, message)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        pytest.param({"extractor_version": None}, "extractor_version", id="no version"),
        pytest.param({"extractor_version": "claude-opus-5-6"}, "extractor_version", id="no skill"),
        pytest.param({"extractor_version": "@skill-v1"}, "extractor_version", id="no model"),
        pytest.param({"raw_note_id": "7f3a"}, "raw_note_id", id="not an ID"),
        pytest.param({"items": None}, "items", id="no items"),
        pytest.param({"extra": 1}, "unknown field", id="extra field"),
    ],
)
def test_an_answer_in_the_wrong_format_is_refused(musttry, answer_file, query, changes, message):
    assert_refused(musttry("load", answer_file(**changes)), query, message)


def test_an_answer_without_a_version_field_is_refused(musttry, answer_file, query):
    path = answer_file()
    answer = json.loads(path.read_text())
    del answer["extractor_version"]
    path.write_text(json.dumps(answer))

    assert_refused(musttry("load", path), query, "extractor_version")


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param({"stance": "positive"}, id="unknown stance"),
        pytest.param({"price_inr": "60"}, id="price as text"),
        pytest.param({"price_inr": None}, id="price kind without a price"),
        pytest.param({"price_kind": "plate"}, id="unknown price kind"),
        pytest.param({"unsure": True}, id="unsure without a reason"),
        pytest.param({"unsure": True, "unsure_reason": "  "}, id="unsure with a blank reason"),
        pytest.param({"unsure_reason": "mixed"}, id="a reason but not unsure"),
        pytest.param({"unsure_reason": " "}, id="a blank reason but not unsure"),
        pytest.param({"evidence": None}, id="no evidence"),
        pytest.param({"evidence": ""}, id="blank evidence"),
        pytest.param({"place": " "}, id="blank place"),
        pytest.param({"area": ""}, id="blank area"),
        pytest.param({"dishes": [""]}, id="blank dish"),
        pytest.param({"person": "ravi_92"}, id="a real name"),
        pytest.param({"place": "Asha\x00Tiffins"}, id="nul character"),
        pytest.param({"ravi_92": "said so"}, id="a name as a field"),
    ],
)
def test_one_bad_claim_refuses_the_whole_file(musttry, answer_file, query, changes):
    path = answer_file(items=[CLAIM, CLAIM | changes])
    result = musttry("load", path)

    assert_refused(result, query, "claim 2")
    assert "ravi" not in result.stderr
    assert "ravi" not in str(query("select error_message from musttry.pipeline_runs"))


def test_an_answer_for_a_note_that_was_never_saved_is_refused(
    musttry, answer_file, query, tmp_path
):
    unknown = "00000000-0000-4000-8000-000000000000"
    path = answer_file(raw_note_id=unknown).rename(tmp_path / f"{unknown}.json")

    assert_refused(musttry("load", path), query, "isn't in the database")


def test_an_answer_whose_note_id_disagrees_with_its_file_name_is_refused(
    musttry, note, answer_file, query
):
    musttry("ingest", note("Another note"), "--source", LINK)
    [(other,)] = query("select raw_note_id::text from musttry.raw_notes where cleaned_text ~ '^An'")

    assert_refused(musttry("load", answer_file(raw_note_id=other)), query, "file name")


@pytest.mark.parametrize("reply", ["n\n", "\n", ""])
def test_nothing_is_saved_until_the_owner_confirms_the_model(musttry, answer_file, query, reply):
    result = musttry("load", answer_file(), answer=reply)

    assert VERSION in result.stdout
    assert_refused(result, query, "nothing was saved")


def test_a_note_with_no_places_can_have_an_empty_answer(musttry, answer_file, query):
    result = musttry("load", answer_file(items=[]))

    assert result.returncode == 0, result.stderr
    assert query("select answer from musttry.extractions") == [({"items": []},)]


def test_loading_the_same_answer_twice_changes_nothing(musttry, answer_file, query):
    musttry("load", answer_file())
    everything = "select * from musttry.extractions"
    before = query(everything)
    path = answer_file()
    path.write_text(json.dumps(json.loads(path.read_text()), indent=2, sort_keys=True))
    result = musttry("load", path)

    assert result.returncode == 0, result.stderr
    assert "already saved" in result.stdout
    assert query(everything) == before
    assert query("select counts from musttry.pipeline_runs order by started_at desc limit 1") == [
        ({"saved": 0, "duplicate": 1, "claims": 1},)
    ]


def test_a_different_answer_for_the_same_version_is_refused(musttry, note_id, answer_file, query):
    musttry("load", answer_file())
    result = musttry("load", answer_file(items=[]))

    assert result.returncode == 1
    assert "different answer" in result.stderr
    assert query(SAVED) == [(note_id, VERSION, {"items": [CLAIM]})]


def test_a_new_version_is_saved_beside_the_old_one(musttry, answer_file, query, passed_version):
    versions = [VERSION, "claude-opus-5-6@skill-v2"]
    passed_version(versions[1])
    for version in versions:
        assert musttry("load", answer_file(extractor_version=version)).returncode == 0

    saved = query("select extractor_version from musttry.extractions order by loaded_at")
    assert [version for (version,) in saved] == versions


@pytest.mark.parametrize(
    "statement",
    [
        "update musttry.extractions set extractor_version = 'x@y'",
        "delete from musttry.extractions",
        "truncate musttry.extractions",
    ],
)
def test_the_database_refuses_to_change_a_saved_answer(
    musttry, answer_file, database_url, statement
):
    musttry("load", answer_file())

    with psycopg.connect(database_url) as conn, pytest.raises(psycopg.errors.RestrictViolation):
        conn.execute(statement)


@pytest.mark.parametrize(
    ("once", "twice"),
    [
        ('"stance": "vouch"', '"stance": "criticism", "stance": "vouch"'),
        ('"items": [', '"items": [], "items": ['),
    ],
)
def test_a_field_written_twice_is_refused(musttry, answer_file, query, once, twice):
    path = answer_file()
    path.write_text(path.read_text().replace(once, twice))

    assert_refused(musttry("load", path), query, "same field twice")


def test_stopping_a_load_midway_saves_nothing_and_is_logged(
    start_musttry, wait_until_blocked, answer_file, query, database_url
):
    path = answer_file()
    with psycopg.connect(database_url) as blocker:
        blocker.execute("lock table musttry.extractions in exclusive mode")
        process = start_musttry("load", path)
        wait_until_blocked(process, "musttry.extractions")
        process.send_signal(signal.SIGINT)
        process.communicate(timeout=20)

    assert process.returncode == 130
    assert query(
        "select status, error_message from musttry.pipeline_runs where command = 'load'"
    ) == [("failed", "stopped before it finished")]
    assert query("select count(*) from musttry.extractions") == [(0,)]
