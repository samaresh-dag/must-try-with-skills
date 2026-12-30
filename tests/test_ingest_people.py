"""`musttry ingest --people`: real names never reach the database, files or run log.

All notes and names are invented.
"""

import psycopg
import pytest
from samples import LINK, TEXT

PEOPLE = ["--people", "ravi_92,meera_k"]
NAMED = "ravi_92: try Ravi_92's pudi dosa\nmeera_k: agreed!"
CLEANED = "PERSON_1: try PERSON_1's pudi dosa\nPERSON_2: agreed!"
WHO = """
    select n.cleaned_text, p.stand_in, p.voucher_id
    from musttry.note_people p join musttry.raw_notes n using (raw_note_id)
    where p.stand_in is not null order by n.ingested_at, p.stand_in
"""


def everything_saved(query, folder):
    """All text in every table, plus every cleaned file and its name."""
    tables = ("raw_notes", "vouchers", "note_people", "pipeline_runs")
    rows = [str(query(f"select t::text from musttry.{table} t")) for table in tables]
    files = [f"{path} {path.read_text()}" for path in folder.rglob("*") if path.is_file()]
    return "\n".join(rows + files).lower()


def test_names_are_swapped_before_anything_is_saved(musttry, note, query, cleaned_dir):
    result = musttry("ingest", note(NAMED), "--source", LINK, *PEOPLE)

    assert result.returncode == 0, result.stderr
    assert CLEANED in result.stdout, "the owner sees the text before confirming"
    [(note_id, text)] = query("select raw_note_id::text, cleaned_text from musttry.raw_notes")
    assert text == CLEANED
    assert (cleaned_dir / f"{note_id}.txt").read_text() == CLEANED
    saved = everything_saved(query, cleaned_dir)
    assert "ravi" not in saved
    assert "meera" not in saved


@pytest.mark.parametrize("answer", ["n\n", "\n", ""])
def test_nothing_is_saved_until_the_owner_confirms(musttry, note, query, cleaned_dir, answer):
    result = musttry("ingest", note(NAMED), "--source", LINK, *PEOPLE, answer=answer)

    assert result.returncode == 1
    assert "nothing was saved" in result.stderr
    for table in ("raw_notes", "vouchers", "note_people"):
        assert query(f"select count(*) from musttry.{table}") == [(0,)]
    assert query("select status from musttry.pipeline_runs") == [("failed",)]
    assert not cleaned_dir.exists() or not list(cleaned_dir.iterdir())


def test_the_link_and_date_are_shown_before_confirming(musttry, note):
    result = musttry(
        "ingest", note(TEXT), "--source", LINK, "--posted-on", "2026-11-02", answer="n"
    )

    assert LINK in result.stdout
    assert "2026-11-02" in result.stdout


def test_a_name_joined_to_other_letters_in_the_link_is_pointed_out(musttry, note):
    result = musttry(
        "ingest",
        note("ravi: hi"),
        "--source",
        "https://chefravi.example/a",
        "--people",
        "ravi",
        answer="n",
    )

    assert "Check these words" in result.stdout
    assert "chefravi" in result.stdout.split("Check these words")[1]


def test_hidden_characters_are_shown_before_confirming(musttry, note):
    result = musttry("ingest", note("Asha\x1b[8m by Kiran\u200b"), "--source", LINK)

    assert "\\u001b[8m by Kiran\\u200b" in result.stdout


def test_a_name_left_inside_a_longer_word_is_pointed_out(musttry, note):
    result = musttry("ingest", note("ravi: ask ravi_92"), "--source", LINK, "--people", "ravi")

    assert "Check these words" in result.stdout
    assert "ravi_92" in result.stdout


def test_one_person_on_one_site_is_one_voucher(musttry, note, query):
    site = "https://www.blog.example"
    musttry("ingest", note("ravi_92: yes\nmeera_k: no"), "--source", f"{site}/a", *PEOPLE)
    musttry(
        "ingest", note("Meera_K: yes"), "--source", "https://blog.example/b", "--people", "@meera_k"
    )

    [(_, first, ravi), (_, second, meera), (_, later, meera_again)] = query(WHO)
    assert (first, second, later) == ("PERSON_1", "PERSON_2", "PERSON_1")
    assert ravi != meera
    assert meera_again == meera


def test_the_same_name_on_two_sites_is_two_vouchers_that_cannot_be_linked(musttry, note, query):
    for link in ("https://one.example/a", "https://two.example/a"):
        musttry("ingest", note("ravi_92: yes"), "--source", link, "--people", "ravi_92")

    assert len({voucher for *_, voucher in query(WHO)}) == 2
    hashes = query("select person_hash from musttry.vouchers where person_hash is not null")
    assert len(set(hashes)) == 2


@pytest.mark.parametrize(
    "hosts",
    [
        ("old.reddit.com", "www.reddit.com"),
        ("m.youtube.com", "youtu.be"),
        ("www.blog.example", "blog.example"),
    ],
)
def test_two_addresses_of_one_site_are_one_site(musttry, note, query, hosts):
    for host in hosts:
        musttry(
            "ingest", note("ravi_92: yes"), "--source", f"https://{host}/a", "--people", "ravi_92"
        )

    assert len({voucher for *_, voucher in query(WHO)}) == 1


def test_unrelated_sites_with_similar_addresses_stay_apart(musttry, note, query):
    for host in ("old.example", "new.example", "m.example"):
        musttry(
            "ingest", note("ravi_92: yes"), "--source", f"https://{host}/a", "--people", "ravi_92"
        )

    assert len({voucher for *_, voucher in query(WHO)}) == 3


def test_either_apostrophe_is_the_same_person(musttry, note, query):
    for path, name in (("a", "D'Souza"), ("b", "D\u2019Souza")):
        musttry(
            "ingest",
            note(f"{name}: yes"),
            "--source",
            f"https://blog.example/{path}",
            "--people",
            name,
        )

    assert len({voucher for *_, voucher in query(WHO)}) == 1


def test_unnamed_people_share_one_voucher_per_source(musttry, note, query):
    musttry("ingest", note(TEXT), "--source", "https://blog.example/a")
    musttry("ingest", note(TEXT + ". Edited"), "--source", "https://blog.example/a")
    musttry("ingest", note(TEXT), "--source", "https://blog.example/b")

    unnamed = query(
        """
        select n.source_id, count(*), count(distinct p.voucher_id)
        from musttry.note_people p join musttry.raw_notes n using (raw_note_id)
        where p.stand_in is null group by 1 order by 1
        """
    )
    assert unnamed == [("https://blog.example/a", 2, 1), ("https://blog.example/b", 1, 1)]
    assert query("select count(*) from musttry.vouchers where person_hash is null") == [(2,)]


def test_a_voucher_id_depends_on_the_secret(musttry, note, query):
    text = note("ravi_92: yes")
    for path, secret in (("a", "a" * 64), ("b", "b" * 64)):
        musttry(
            "ingest",
            text,
            "--source",
            f"https://blog.example/{path}",
            "--people",
            "ravi_92",
            MUSTTRY_HASH_SECRET=secret,
        )

    [(one,), (two,)] = query(
        "select person_hash from musttry.vouchers where person_hash is not null"
    )
    assert one != two


@pytest.mark.parametrize("secret", ["", "short"])
def test_a_missing_or_weak_secret_is_refused(musttry, note, query, secret):
    result = musttry("ingest", note(NAMED), "--source", LINK, *PEOPLE, MUSTTRY_HASH_SECRET=secret)

    assert result.returncode == 1
    assert "MUSTTRY_HASH_SECRET" in result.stderr
    assert query("select count(*) from musttry.raw_notes") == [(0,)]


def test_a_link_holding_a_name_is_refused_and_not_logged(musttry, note, query, cleaned_dir):
    result = musttry(
        "ingest", note(NAMED), "--source", "https://blog.example/user/ravi_92", *PEOPLE
    )

    assert result.returncode == 1
    assert "link contains" in result.stderr
    assert "ravi" not in result.stderr
    assert "ravi" not in everything_saved(query, cleaned_dir)


def test_a_kept_place_name_is_saved(musttry, note, query):
    musttry(
        "ingest",
        note("Ravi: go to Ravi's Dosa"),
        "--source",
        LINK,
        "--people",
        "Ravi",
        "--keep",
        "Ravi's Dosa",
    )

    assert query("select cleaned_text from musttry.raw_notes") == [("PERSON_1: go to Ravi's Dosa",)]


def test_repeating_a_note_adds_nothing(musttry, note, query, cleaned_dir):
    for people in ("ravi_92,meera_k", "meera_k,ravi_92"):
        result = musttry("ingest", note(NAMED), "--source", LINK, "--people", people)
        assert result.returncode == 0, result.stderr

    assert "already saved" in result.stdout
    assert query("select count(*) from musttry.raw_notes") == [(1,)]
    assert query("select count(*) from musttry.vouchers") == [(3,)]
    assert query("select count(*) from musttry.note_people") == [(3,)]
    assert len(list(cleaned_dir.iterdir())) == 1


def test_the_same_words_from_someone_else_are_not_called_a_repeat(musttry, note, query):
    musttry("ingest", note("ravi_92: agreed!"), "--source", LINK, "--people", "ravi_92")
    result = musttry("ingest", note("meera_k: agreed!"), "--source", LINK, "--people", "meera_k")

    assert result.returncode == 1
    assert "different people" in result.stderr
    assert query("select count(*) from musttry.raw_notes") == [(1,)]


def test_a_note_file_that_cannot_be_written_saves_nothing(musttry, note, query, cleaned_dir):
    cleaned_dir.write_text("a file where the folder should be")
    result = musttry("ingest", note(NAMED), "--source", LINK, *PEOPLE)

    assert result.returncode == 1
    assert "can't write the cleaned note" in result.stderr
    assert query("select count(*) from musttry.raw_notes") == [(0,)]


@pytest.mark.parametrize("stand_in", ["ravi_92", "PERSON_0"])
def test_the_database_refuses_a_name_as_a_stand_in(musttry, note, database_url, stand_in):
    musttry("ingest", note(TEXT), "--source", LINK)

    with psycopg.connect(database_url) as conn, pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("update musttry.note_people set stand_in = %s", (stand_in,))


def test_a_save_that_fails_at_the_last_step_leaves_no_file(
    musttry, note, query, cleaned_dir, database_url
):
    with psycopg.connect(database_url) as conn:
        conn.execute(
            "alter table musttry.pipeline_runs add constraint broken check (status <> 'succeeded')"
        )
    result = musttry("ingest", note(NAMED), "--source", LINK, *PEOPLE)

    assert result.returncode == 1
    assert query("select count(*) from musttry.raw_notes") == [(0,)]
    assert list(cleaned_dir.iterdir()) == []


def test_a_mistyped_people_list_is_not_repeated_on_screen(musttry, note):
    result = musttry("ingest", note(NAMED), "--source", LINK, "--people", "ravi_92,", "meera_k")

    assert result.returncode == 2
    assert "quotes" in result.stderr
    assert "meera" not in result.stderr


def test_running_again_restores_a_lost_cleaned_file(musttry, note, cleaned_dir):
    musttry("ingest", note(NAMED), "--source", LINK, *PEOPLE)
    [file] = cleaned_dir.iterdir()
    file.unlink()
    musttry("ingest", note(NAMED), "--source", LINK, *PEOPLE)

    assert [(f.name, f.read_text()) for f in cleaned_dir.iterdir()] == [(file.name, CLEANED)]


def test_a_preview_shows_the_cleaned_text_and_touches_nothing(musttry, note, query, cleaned_dir):
    result = musttry("ingest", note(NAMED), "--source", LINK, *PEOPLE, "--preview", answer="")

    assert result.returncode == 0, result.stderr
    assert CLEANED in result.stdout
    assert query("select count(*) from musttry.raw_notes") == [(0,)]
    assert query("select count(*) from musttry.pipeline_runs") == [(0,)]
    assert not cleaned_dir.exists()
