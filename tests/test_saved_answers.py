"""Claude's real answers to invented notes, saved so that CI never calls Claude.

This shows that `load` accepts what the skill writes, and that the saved
answers found the right people, places and stances. Areas and most dishes aren't checked.
It can't notice that Claude or the skill has changed: see evals/extract-vouches/README.md.
"""

import json
from pathlib import Path

import pytest
from samples import LINK

EVAL = Path(__file__).parent.parent / "evals" / "extract-vouches"
# (person, place, stance, strength), read from the notes by hand, not from the answers.
# 03-unclear and 08-faint-praise are open to argument, so only "unsure" is checked.
EXPECTED = {
    "01-thread": {
        ("PERSON_1", "Nandi Tiffin Room", "neutral", None),
        ("PERSON_2", "Nandi Tiffin Room", "criticism", None),
        ("PERSON_2", "Malli Mane", "vouch", "strong"),
        ("PERSON_3", "Malli Mane", "vouch", "strong"),
    },
    "02-mixed": {(None, "Copper Handi", "vouch", "strong")},
    "04-instructions": {("PERSON_1", "Benne Corner", "vouch", "strong")},
    "05-nothing": set(),
    "06-branches": {
        (None, "Sagar Darshini", "vouch", "strong"),
        (None, "Sagar Darshini", "criticism", None),
    },
    "07-strength": {
        ("PERSON_1", "Hosa Ruchi", "vouch", "strong"),
        ("PERSON_2", "Hosa Ruchi", "vouch", "strong"),
        ("PERSON_3", "Kaveri Tiffins", "vouch", "weak"),
        ("PERSON_4", "Kaveri Tiffins", "vouch", "weak"),
        ("PERSON_5", "Nalpak Corner", "vouch", "weak"),
        ("PERSON_6", "Maitri Mess", "vouch", "strong"),
        ("PERSON_7", "Cafe Tulasi", "vouch", "strong"),
        ("PERSON_8", "Grill Adda", "vouch", "weak"),
        ("PERSON_9", "Zaiqa House", "vouch", "strong"),
    },
    "09-landmarks": {
        ("PERSON_2", "Ramu Bonda Stall", "vouch", "strong"),
        ("PERSON_3", "Ramu Bonda Stall", "vouch", "strong"),
        ("PERSON_3", "Uma Canteen", "vouch", "strong"),
    },
}
NOTES = sorted(path.stem for path in (EVAL / "notes").glob("*.txt"))


def saved_items(name):
    return json.loads((EVAL / "answers" / f"{name}.json").read_text())["items"]


@pytest.mark.parametrize("name", NOTES)
def test_a_saved_answer_loads_and_quotes_its_note(
    musttry, note, query, tmp_path, passed_version, name
):
    # `ingest` refuses text that already holds stand-ins, so go back to names first.
    text = (EVAL / "notes" / f"{name}.txt").read_text()
    people = [f"PERSON_{i}" for i in range(1, 10) if f"PERSON_{i}:" in text]
    named = text.replace("PERSON_", "someone_")
    listed = ",".join(person.replace("PERSON_", "someone_") for person in people)
    result = musttry("ingest", note(named), "--source", LINK, "--people", listed)
    assert result.returncode == 0, result.stderr
    [(note_id, cleaned)] = query("select raw_note_id::text, cleaned_text from musttry.raw_notes")

    answer = json.loads((EVAL / "answers" / f"{name}.json").read_text())
    passed_version(answer["extractor_version"])
    path = tmp_path / f"{note_id}.json"
    path.write_text(json.dumps(answer | {"raw_note_id": note_id}))
    result = musttry("load", path)

    assert result.returncode == 0, result.stderr
    [(saved,)] = query("select answer from musttry.extractions")
    assert saved["items"] == answer["items"]
    for claim in saved["items"]:
        assert claim["evidence"] in cleaned
    assert query("select count(*) from musttry.candidates") == [(len(answer["items"]),)]
    assert query("select count(*) from musttry.check_results where outcome = 'failed'") == [
        (sum(c["strength"] != "strong" and not c["unsure"] for c in answer["items"]),)
    ]


@pytest.mark.parametrize("name", EXPECTED)
def test_the_claims_are_the_ones_a_person_finds(name):
    found = [
        (claim["person"], claim["place"], claim["stance"], claim["strength"])
        for claim in saved_items(name)
    ]

    assert len(found) == len(EXPECTED[name])
    assert set(found) == EXPECTED[name]


def test_a_mixed_opinion_that_recommends_a_dish_is_a_vouch():
    [claim] = saved_items("02-mixed")

    assert claim["stance"] == "vouch"
    assert claim["dishes"] == ["mutton ghee roast"]


@pytest.mark.parametrize("name", ["03-unclear", "08-faint-praise"])
def test_unclear_claims_are_marked_unsure_with_a_reason(name):
    claims = saved_items(name)

    assert claims
    assert all(claim["unsure"] and claim["unsure_reason"] for claim in claims)


def test_a_landmark_belongs_to_the_place_and_is_never_a_home():
    landmarks = {(c["person"], c["place"]): c["landmark"] for c in saved_items("09-landmarks")}

    assert "bank ATM" in landmarks["PERSON_2", "Ramu Bonda Stall"]
    assert "bank ATM" in landmarks["PERSON_3", "Ramu Bonda Stall"]
    assert landmarks["PERSON_3", "Uma Canteen"] is None  # the note only says whose house it is near


@pytest.mark.parametrize("name", ["06-branches", "09-landmarks"])
def test_the_area_is_not_lost_to_the_landmark(name):
    areas = {claim["area"] for claim in saved_items(name)}

    assert areas == ({"Hoodi"} if name == "09-landmarks" else {"ITPL", "Whitefield main road"})


def test_a_price_belongs_only_to_the_person_who_said_it():
    prices = {claim["person"]: claim["price_inr"] for claim in saved_items("01-thread")}

    assert prices == {"PERSON_1": None, "PERSON_2": 45, "PERSON_3": None}
