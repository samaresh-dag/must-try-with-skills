"""`musttry ingest`: a pasted note becomes one permanent row. All notes are invented."""

import psycopg
import pytest
from samples import LINK, TEXT


def test_a_note_is_saved_with_its_source_link(musttry, note, query):
    result = musttry("ingest", note(TEXT), "--source", LINK)

    assert result.returncode == 0, result.stderr
    assert query("select source_type, source_id, cleaned_text from musttry.raw_notes") == [
        ("web", LINK, TEXT)
    ]


def test_the_same_text_pasted_twice_gives_one_raw_note(musttry, note, query):
    first = musttry("ingest", note(TEXT), "--source", LINK)
    second = musttry("ingest", note(TEXT), "--source", LINK)

    assert (first.returncode, second.returncode) == (0, 0), second.stderr
    assert query("select count(*) from musttry.raw_notes") == [(1,)]
    assert "already saved" in second.stdout


def test_an_edited_version_is_saved_beside_the_original(musttry, note, query):
    musttry("ingest", note(TEXT), "--source", LINK)
    musttry("ingest", note(TEXT + ". Closed on Mondays"), "--source", LINK)

    assert query("select cleaned_text from musttry.raw_notes order by ingested_at") == [
        (TEXT,),
        (TEXT + ". Closed on Mondays",),
    ]


def test_the_same_text_from_two_links_gives_two_raw_notes(musttry, note, query):
    musttry("ingest", note(TEXT), "--source", "https://blog.example/a")
    musttry("ingest", note(TEXT), "--source", "https://blog.example/b")

    assert query("select count(*) from musttry.raw_notes") == [(2,)]


@pytest.mark.parametrize(
    "same_text",
    [
        pytest.param("line one\r\nline two", id="windows line endings"),
        pytest.param("\ufeffline one\nline two", id="byte order mark"),
        pytest.param("\n  line one\nline two \n\n", id="space around the note"),
    ],
)
def test_invisible_differences_do_not_make_a_new_note(musttry, note, query, same_text):
    musttry("ingest", note("line one\nline two"), "--source", LINK)
    musttry("ingest", note(same_text), "--source", LINK)

    assert query("select cleaned_text from musttry.raw_notes") == [("line one\nline two",)]


def test_two_ways_of_typing_an_accent_are_the_same_text(musttry, note, query):
    musttry("ingest", note("Caf\u00e9 Asha"), "--source", LINK)
    musttry("ingest", note("Cafe\u0301 Asha"), "--source", LINK)

    assert query("select cleaned_text from musttry.raw_notes") == [("Caf\u00e9 Asha",)]


@pytest.mark.parametrize(
    ("pasted", "saved"),
    [
        ("HTTPS://Blog.Example/Tiffins?id=7", "https://blog.example/Tiffins?id=7"),
        ("https://blog.example/p?utm_source=x&id=7&fbclid=abc", "https://blog.example/p?id=7"),
        ("https://blog.example/p?utm_medium=x", "https://blog.example/p"),
        ("https://blog.example/p#comments", "https://blog.example/p"),
        ("https://app.example/#/post/2", "https://app.example/#/post/2"),
        ("https://app.example/#!post/2", "https://app.example/#!post/2"),
        ("https://youtu.be/abc?si=XYZ&t=9", "https://youtu.be/abc?t=9"),
        ("https://www.youtube.com/watch?v=abc&si=XYZ", "https://www.youtube.com/watch?v=abc"),
        ("https://blog.example/p?si=7", "https://blog.example/p?si=7"),
        ("https://blog.example/p?msclkid=a&gbraid=b&wbraid=c", "https://blog.example/p"),
        (
            "https://www.google.com/maps/place/x?entry=ttu&g_ep=abc",
            "https://www.google.com/maps/place/x",
        ),
        ("https://blog.example/p?entry=7", "https://blog.example/p?entry=7"),
        ("http://[::1]:80/p", "http://[::1]/p"),
        ("https://blog.example:443/p", "https://blog.example/p"),
        ("https://blog.example", "https://blog.example/"),
        ("https://blog.example/p?q=a%20b&empty=", "https://blog.example/p?q=a%20b&empty="),
    ],
)
def test_links_are_tidied_so_one_source_has_one_id(musttry, note, query, pasted, saved):
    result = musttry("ingest", note(TEXT), "--source", pasted)

    assert result.returncode == 0, result.stderr
    assert query("select source_id from musttry.raw_notes") == [(saved,)]


def test_the_posted_date_is_saved_when_given(musttry, note, query):
    result = musttry("ingest", note(TEXT), "--source", LINK, "--posted-on", "2026-11-02")

    assert result.returncode == 0, result.stderr
    assert query("select posted_on::text from musttry.raw_notes") == [("2026-11-02",)]
    assert "posted date is unknown" not in result.stdout


def test_a_missing_posted_date_stays_unknown_and_is_pointed_out(musttry, note, query):
    result = musttry("ingest", note(TEXT), "--source", LINK)

    assert query("select posted_on from musttry.raw_notes") == [(None,)]
    assert "posted date is unknown" in result.stdout


@pytest.mark.parametrize(
    "change",
    [
        "update musttry.raw_notes set cleaned_text = 'changed'",
        "delete from musttry.raw_notes",
        "truncate musttry.raw_notes cascade",
    ],
)
def test_the_database_refuses_to_change_a_raw_note(musttry, note, query, database_url, change):
    musttry("ingest", note(TEXT), "--source", LINK)

    with psycopg.connect(database_url) as conn, pytest.raises(psycopg.errors.RestrictViolation):
        conn.execute(change)

    assert query("select cleaned_text from musttry.raw_notes") == [(TEXT,)]


def test_a_date_given_for_a_saved_note_is_not_silently_dropped(musttry, note, query):
    musttry("ingest", note(TEXT), "--source", LINK)
    result = musttry("ingest", note(TEXT), "--source", LINK, "--posted-on", "2026-11-02")

    assert query("select posted_on from musttry.raw_notes") == [(None,)]
    assert "Nothing changed, including its posted date" in result.stdout
