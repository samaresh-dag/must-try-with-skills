"""Swapping names for stand-ins: the tricky pure logic. All names are invented."""

import pytest

from musttry.errors import MusttryError
from musttry.people import parse_people, refuse_names_in_link, swap_names


def swapped(text, people, keep=()):
    return swap_names(text, parse_people(people), list(keep)).text


def test_each_person_keeps_one_stand_in_numbered_by_first_appearance():
    text = "meera_k: try it\nravi_92: agreed\nmeera_k: told you"

    assert swapped(text, "ravi_92,meera_k") == (
        "PERSON_1: try it\nPERSON_2: agreed\nPERSON_1: told you"
    )


@pytest.mark.parametrize(
    ("text", "people", "expected"),
    [
        pytest.param("Ravi_92 and RAVI_92", "ravi_92", "PERSON_1 and PERSON_1", id="capitals"),
        pytest.param("Ravi's pick", "Ravi", "PERSON_1's pick", id="possessive"),
        pytest.param("@ravi u/ravi", "@ravi", "@PERSON_1 u/PERSON_1", id="handle marks"),
        pytest.param("Meera\n K said", "Meera K", "PERSON_1 said", id="name over two lines"),
        pytest.param("Ravi K, Ravi", "Ravi,Ravi K", "PERSON_1, PERSON_2", id="longer name first"),
        pytest.param("Ravi ate ravioli", "Ravi", "PERSON_1 ate ravioli", id="inside a word"),
        pytest.param("Jose\u0301 said", "Jos\u00e9", "PERSON_1 said", id="two ways to type é"),
        pytest.param("a.b (x)", "a.b", "PERSON_1 (x)", id="punctuation in a name"),
        pytest.param(
            "_Asha Rao_ __ravi__", "Asha Rao,ravi", "_PERSON_1_ __PERSON_2__", id="italics"
        ),
        pytest.param("D\u2019Souza: hi", "D'Souza", "PERSON_1: hi", id="curly apostrophe"),
        pytest.param("ravi: hi", "ravi, Ravi ,", "PERSON_1: hi", id="listed twice"),
        pytest.param("no names here", None, "no names here", id="nobody listed"),
    ],
)
def test_names_are_swapped(text, people, expected):
    from musttry.ingest import tidy_text

    assert swapped(tidy_text(text), people) == expected


@pytest.mark.parametrize("apostrophe", ["'", "\u2019"])
def test_a_kept_place_name_survives(apostrophe):
    text = f"Ravi: go to Ravi{apostrophe}s Dosa"

    assert swapped(text, "Ravi", ["Ravi's Dosa"]) == (f"PERSON_1: go to Ravi{apostrophe}s Dosa")


@pytest.mark.parametrize(
    ("text", "people", "keep", "message"),
    [
        pytest.param("ravi: hi", "ravi,mera", [], "person 2", id="person not in the note"),
        pytest.param("ravi: hi", "ravi", ["Asha"], "--keep", id="place not in the note"),
        pytest.param("ravi: hi", "ravi", ["Ravi"], "whole name", id="keeping a person"),
        pytest.param("PERSON_1: hi", None, [], "already contains", id="already swapped"),
    ],
)
def test_a_swap_that_could_go_wrong_is_refused_without_naming_anyone(text, people, keep, message):
    with pytest.raises(MusttryError, match=message) as refused:
        swapped(text, people, keep)

    for name in ("ravi", "mera", "asha"):
        assert name not in str(refused.value).lower()


def test_a_name_seen_only_inside_a_longer_name_or_place_is_not_a_typo():
    text = "Ravi Shetty runs Ravi's Dosa"

    assert swapped(text, "Ravi,Ravi Shetty", ["Ravi's Dosa"]) == "PERSON_1 runs Ravi's Dosa"


def test_keeping_the_same_place_twice_is_fine():
    assert swapped("Ravi: Ravi's Dosa", "Ravi", ["Ravi's Dosa", "ravi's dosa"]) == (
        "PERSON_1: Ravi's Dosa"
    )


@pytest.mark.parametrize(
    ("hidden", "shown"),
    [
        ("Asha Rao92", "Asha Rao92"),
        ("Asha Raoji", "Asha Raoji"),
        ("Asha-Rao", "Asha-Rao"),
        ("AshaRao", "AshaRao"),
        ("asha_rao", "asha_rao"),
        ("\uff21sha Rao", "Asha Rao"),
        ("As\u200bha Rao", "Asha Rao"),
        ("Ash\u00e1 Rao", "Asha Rao"),
        ("https://x.example/%61sha-rao", "https://x.example/asha-rao"),
    ],
)
def test_a_listed_name_written_another_way_is_pointed_out(hidden, shown):
    result = swap_names(f"Asha Rao: yes. {hidden} agreed", parse_people("Asha Rao"), [])

    assert result.leftovers == [shown]


def test_ordinary_neighbouring_words_are_not_pointed_out():
    assert swap_names("ravi: extra vinegar", parse_people("ravi"), []).leftovers == []


def test_a_listed_name_inside_a_longer_word_is_pointed_out():
    result = swap_names("ravi likes ravi_92", parse_people("ravi"), [])

    assert result.text == "PERSON_1 likes ravi_92"
    assert result.leftovers == ["ravi_92"]


@pytest.mark.parametrize(
    "link",
    [
        "https://site.example/user/Ravi",
        "https://site.example/chat-with-ravi",
        "https://site.example/ravi_92",
        "https://site.example/?by=%72avi",
        "https://site.example/user/ravi92",
        "https://asharao.example/a",
        "https://site.example/user/jose%CC%81",
    ],
)
def test_a_link_holding_a_listed_name_is_refused(link):
    with pytest.raises(MusttryError, match="link contains"):
        refuse_names_in_link(link, parse_people("ravi,Asha Rao,Jos\u00e9"))


def test_a_link_with_a_similar_word_is_fine():
    refuse_names_in_link("https://site.example/ravioli", parse_people("ravi"))
