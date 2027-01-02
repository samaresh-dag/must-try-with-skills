"""`musttry score`: measure an extractor version on labelled notes, and keep the result.

All notes, labels and answers are invented, and nothing here calls Claude.
"""

import hashlib
import json
import signal
import subprocess
import sys
import uuid
from pathlib import Path

import psycopg
import pytest
from samples import LINK, TEXT, only_a_vouch_has_strength

VERSION = "claude-opus-5-6@skill-v1"
SCORES = "select extractor_version, mentions, passed from musttry.extractor_scores"


def note_id(number):
    return str(uuid.UUID(int=number))


def label(number, **changes):
    """One mention, as the owner labels it. The first 6 notes don't have their place given."""
    mention = {
        "person": None,
        "place": [f"Cafe {number}"],
        "area": "Brookefield",
        "stance": "vouch",
        "strength": "strong",
        "dishes": [["pudi dosa", "podi dosa"]],
        "price_inr": 60,
    }
    changes = only_a_vouch_has_strength(changes)
    return {
        "note_id": note_id(number),
        "name": f"invented {number}",
        "place_given": number > 6,
        "mentions": [mention | changes],
    }


def claim(number, **changes):
    """What Claude says about the same mention when it gets everything right."""
    return {
        "person": None,
        "place": f"Cafe {number}",
        "area": "Brookefield",
        "stance": "vouch",
        "strength": "strong",
        "dishes": ["Pudi dosa"],
        "price_inr": 60,
        "price_kind": "dish",
        "unsure": False,
        "unsure_reason": None,
        "evidence": f"Cafe {number} in Brookefield",
    } | only_a_vouch_has_strength(changes)


class Exam:
    """A test set of 21 notes with one mention each, and 3 perfect runs. Tests then spoil it."""

    def __init__(self, folder):
        self.folder = folder
        self.version = VERSION
        self.labels = [label(n) for n in range(1, 22)]
        self.notes = {n: f"Cafe {n} in Brookefield, pudi dosa ₹60" for n in range(1, 22)}
        self.runs = [{n: [claim(n)] for n in range(1, 22)} for _ in range(3)]
        # Three real runs are never word for word the same. Price kinds aren't scored.
        for run, kind in zip(self.runs, ("dish", "per_person", None), strict=True):
            run[21] = [claim(21, price_kind=kind)]

    def write(self):
        """Write the files, and return the arguments for `musttry score`."""
        test_set = self.folder / "test-set"
        (test_set / "notes").mkdir(parents=True, exist_ok=True)
        (test_set / "labels.json").write_text(json.dumps(self.labels))
        for number, text in self.notes.items():
            (test_set / "notes" / f"{note_id(number)}.txt").write_text(text)
        folders = []
        for index, run in enumerate(self.runs, start=1):
            folder = self.folder / f"run-{index}"
            folder.mkdir(exist_ok=True)
            for number, items in run.items():
                answer = {
                    "raw_note_id": note_id(number),
                    "extractor_version": self.version,
                    "items": items,
                }
                (folder / f"{note_id(number)}.json").write_text(json.dumps(answer))
            folders.append(folder)
        return ["score", test_set, *folders]


@pytest.fixture
def exam(tmp_path):
    return Exam(tmp_path)


@pytest.fixture
def results(query):
    """The measures of the only saved score, by name."""

    def read():
        [(saved,)] = query("select results from musttry.extractor_scores")
        return {measure["name"]: measure for measure in saved["measures"]}

    return read


def test_a_perfect_version_passes_and_its_score_is_saved(musttry, exam, query):
    result = musttry(*exam.write())

    assert result.returncode == 0, result.stderr
    assert "PASSED" in result.stdout
    assert query(SCORES) == [(VERSION, 21, True)]
    assert query("select command, status, counts from musttry.pipeline_runs") == [
        ("score", "succeeded", {"saved": 1, "duplicate": 0, "mentions": 21, "passed": 1})
    ]


def test_every_measure_reports_the_worst_run_its_range_and_the_spread(musttry, exam, results):
    for number in (1, 2):
        exam.runs[1][number] = [claim(number, stance="neutral")]
    exam.runs[2][1] = [claim(1, stance="neutral")]
    result = musttry(*exam.write())

    stance = results()["stance_right"]
    assert stance["runs"] == [
        {"hits": 21, "total": 21},
        {"hits": 19, "total": 21},
        {"hits": 20, "total": 21},
    ]
    assert stance["worst"] == pytest.approx(19 / 21)
    # The quality bar's own example: 19 out of 21 means "somewhere between 71% and 97%".
    assert stance["error_range"] == pytest.approx([0.71, 0.97], abs=0.005)
    assert stance["spread"] == pytest.approx([19 / 21, 1.0])
    assert stance["passed"] is True
    [line] = [line for line in result.stdout.splitlines() if line.startswith("Stance is right")]
    assert line.split()[3:] == ["0.90", "(19/21)", "0.71-0.97", "0.90-1.00", ">=", "0.85", "ok"]


def spoil(exam, change, how_many):
    """Make the same mistake in the first notes of run 3 only."""
    for number in range(1, how_many + 1):
        exam.runs[2][number] = change(number)


# How many of 21 may go wrong: 0.90 allows 2, 0.80 allows 4, 0.85 allows 3.
@pytest.mark.parametrize(
    ("measure", "change", "allowed"),
    [
        pytest.param("place_recall", lambda n: [], 4, id="missed places"),
        pytest.param(
            "place_precision",
            lambda n: [
                claim(n),
                claim(n, place="Golden Fork", dishes=[], price_inr=None, price_kind=None),
            ],
            2,
            id="invented places",
        ),
        pytest.param("stance_right", lambda n: [claim(n, stance="criticism")], 3, id="stance"),
        pytest.param("strong_kept", lambda n: [claim(n, strength="weak")], 2, id="lost praise"),
        pytest.param("dish_precision", lambda n: [claim(n, dishes=["vada"])], 4, id="dish"),
        pytest.param("evidence_in_note", lambda n: [claim(n, evidence="So good")], 0, id="quote"),
        pytest.param("invented_prices", lambda n: [claim(n, price_inr=90)], 0, id="price"),
    ],
)
def test_one_bad_run_fails_the_version_past_the_pass_mark(
    musttry, exam, results, query, measure, change, allowed
):
    spoil(exam, change, allowed + 1)
    result = musttry(*exam.write())

    failed = [name for name, saved in results().items() if saved["passed"] is False]
    assert failed == [measure]
    assert result.returncode == 1
    assert "NOT PASSED" in result.stdout
    assert "didn't pass" in result.stderr
    assert query(SCORES) == [(VERSION, 21, False)]
    assert query("select status from musttry.pipeline_runs") == [("succeeded",)]


@pytest.mark.parametrize(
    ("change", "allowed"),
    [
        (lambda n: [], 4),
        (lambda n: [claim(n, stance="criticism")], 3),
        (lambda n: [claim(n, strength="weak")], 2),
        (lambda n: [claim(n, dishes=["vada"])], 4),
    ],
)
def test_mistakes_within_the_pass_mark_still_pass(musttry, exam, change, allowed):
    spoil(exam, change, allowed)

    assert musttry(*exam.write()).returncode == 0


@pytest.mark.parametrize(("mistakes", "passes"), [(4, True), (5, False)])
def test_weak_praise_called_strong_only_counts_against_strength(
    musttry, exam, results, mistakes, passes
):
    for labelled in exam.labels[:mistakes]:
        labelled["mentions"][0]["strength"] = "weak"
    result = musttry(*exam.write())

    assert results()["strength_right"]["runs"] == [{"hits": 21 - mistakes, "total": 21}] * 3
    assert results()["strength_right"]["passed"] is passes
    assert results()["strong_kept"]["runs"] == [{"hits": 21 - mistakes, "total": 21 - mistakes}] * 3
    assert "Cafe 1: strong, labelled weak" in result.stdout


def test_the_pass_marks_are_the_agreed_ones(musttry, exam, results):
    musttry(*exam.write())

    assert {name: saved["pass_mark"] for name, saved in results().items()} == {
        "place_precision": 0.90,
        "place_recall": 0.80,
        "stance_right": 0.85,
        "strong_kept": 0.90,
        "strength_right": 0.80,
        "dish_precision": 0.80,
        "evidence_in_note": 1.0,
        "invented_prices": 0.0,
        "place_precision_not_given": None,
        "place_recall_not_given": None,
    }


@pytest.mark.parametrize(
    "spoil_mention",
    [
        pytest.param(lambda m: m.pop("strength"), id="forgotten"),
        pytest.param(lambda m: m.update(stance="criticism"), id="on a criticism"),
        pytest.param(lambda m: m.update(stance=None), id="on an unlabelled mention"),
    ],
)
def test_a_strength_label_in_the_wrong_place_is_refused(musttry, exam, query, spoil_mention):
    spoil_mention(exam.labels[1]["mentions"][0])

    assert_not_scored(musttry(*exam.write()), query, "note 2")


def test_strong_praise_claude_is_unsure_about_is_not_lost(musttry, exam, results):
    exam.runs[0][1] = [claim(1, strength="weak", unsure=True, unsure_reason="Faint praise")]
    result = musttry(*exam.write())

    assert results()["strong_kept"]["runs"][0] == {"hits": 21, "total": 21}
    assert results()["strength_right"]["runs"][0] == {"hits": 20, "total": 21}
    assert "Cafe 1: weak (unsure), labelled strong" in result.stdout


def test_a_strength_the_owner_could_not_call_is_not_scored(musttry, exam, results):
    exam.labels[0]["mentions"][0]["strength"] = None
    result = musttry(*exam.write())

    assert results()["strength_right"]["runs"] == [{"hits": 20, "total": 20}] * 3
    assert results()["strong_kept"]["runs"] == [{"hits": 20, "total": 20}] * 3
    assert "Vouches with no strength label, so not scored on it: 1" in result.stdout


def test_a_wrong_stance_is_not_also_a_wrong_strength(musttry, exam, results):
    exam.runs[0][1] = [claim(1, stance="neutral")]
    musttry(*exam.write())

    assert results()["strength_right"]["runs"][0] == {"hits": 20, "total": 20}


def test_a_measure_with_nothing_to_measure_is_unknown_and_fails(musttry, exam, results):
    exam.runs[0] = {n: [claim(n, dishes=[])] for n in range(1, 22)}
    result = musttry(*exam.write())

    dishes = results()["dish_precision"]
    assert (dishes["worst"], dishes["error_range"], dishes["passed"]) == (None, None, False)
    assert "unknown (0/0)" in result.stdout
    assert result.returncode == 1


def test_notes_without_a_given_place_are_also_scored_on_their_own(musttry, exam, results):
    exam.runs[0][1] = []  # one of the 6 notes where Claude has to find the place itself
    exam.runs[0][21] = []
    assert musttry(*exam.write()).returncode == 0

    assert results()["place_recall"]["runs"][0] == {"hits": 19, "total": 21}
    alone = results()["place_recall_not_given"]
    assert alone["runs"][0] == {"hits": 5, "total": 6}
    assert alone["passed"] is None
    assert results()["place_precision_not_given"]["runs"][0] == {"hits": 5, "total": 5}


@pytest.mark.parametrize(
    ("labelled", "said", "right"),
    [
        ("Ravi's Dosa", "RAVIS  dosa", True),
        ("Ravi's Dosa", "Ravi\u2019s Dosa", True),
        ("Ravi's Dosa", "Ravi's Dosa Corner", False),
        ("ಮಲ್ಲಿ ಮನೆ", "ಮಲ್ಲಿ ಮನೆ", True),
        ("ಮಲ್ಲಿ ಮನೆ", "ಮಲ್ಲ ಮನ", False),
        ("!!!", "???", False),
        ("Tea Time", "TeaTime", True),
        ("A.B.C", "ABC", True),
        ("Café “Noir” #1", "cafe noir 1", True),
    ],
)
def test_names_match_apart_from_capitals_and_punctuation(
    musttry, exam, results, labelled, said, right
):
    exam.labels[0] = label(1, place=[labelled])
    exam.runs[0][1] = [claim(1, place=said)]
    musttry(*exam.write())

    assert results()["place_precision"]["runs"][0]["hits"] == 20 + right


def test_a_claim_by_the_wrong_person_is_not_the_labelled_one(musttry, exam, results):
    exam.runs[0][1] = [claim(1, person="PERSON_1")]
    musttry(*exam.write())

    assert results()["place_precision"]["runs"][0] == {"hits": 20, "total": 21}
    assert results()["place_recall"]["runs"][0] == {"hits": 20, "total": 21}


def test_one_mention_cannot_be_found_twice(musttry, exam, results):
    exam.runs[0][1] = [claim(1), claim(1)]
    musttry(*exam.write())

    assert results()["place_precision"]["runs"][0] == {"hits": 21, "total": 22}
    assert results()["place_recall"]["runs"][0] == {"hits": 21, "total": 21}


def test_one_dish_listed_twice_is_right_once(musttry, exam, results):
    exam.runs[0][1] = [claim(1, dishes=["pudi dosa", "podi dosa"])]
    musttry(*exam.write())

    assert results()["dish_precision"]["runs"][0] == {"hits": 21, "total": 22}


def test_two_branches_are_matched_by_their_area(musttry, exam, results):
    good = label(1, area="ITPL")["mentions"][0]
    bad = label(1, area="Hope Farm", stance="criticism", dishes=[], price_inr=None)["mentions"][0]
    exam.labels[0]["mentions"] = [good, bad]
    said = [
        claim(1, area="Hope Farm", stance="criticism", dishes=[], price_inr=None, price_kind=None),
        claim(1, area="ITPL"),
    ]
    for run in exam.runs:
        run[1] = said
    result = musttry(*exam.write())

    assert result.returncode == 0, result.stdout
    assert results()["stance_right"]["runs"] == [{"hits": 22, "total": 22}] * 3


def test_a_place_the_note_never_names_can_be_labelled(musttry, exam, results):
    exam.labels[0]["mentions"] += label(1, place=None, stance=None)["mentions"]
    exam.runs[0][1] = [claim(1), claim(1, place=None)]
    exam.runs[1][2] = [claim(2), claim(2, place=None)]  # not labelled, so it's a mistake
    musttry(*exam.write())

    assert results()["place_precision"]["runs"][:2] == [
        {"hits": 21, "total": 21},
        {"hits": 21, "total": 22},
    ]


def test_a_mention_the_owner_has_not_labelled_counts_neither_way(musttry, exam, results):
    exam.labels[0]["mentions"] += label(1, person="PERSON_1", stance=None)["mentions"]
    exam.runs[0][1] = [claim(1), claim(1, person="PERSON_1", stance="neutral", price_inr=5)]
    result = musttry(*exam.write())  # runs 2 and 3 don't mention PERSON_1 at all

    assert result.returncode == 0, result.stdout
    assert "Labelled mentions: 21" in result.stdout
    assert results()["place_precision"]["runs"] == [{"hits": 21, "total": 21}] * 3
    assert results()["place_recall"]["runs"] == [{"hits": 21, "total": 21}] * 3


def test_dishes_and_prices_at_an_unlabelled_place_count_as_wrong(musttry, exam, results):
    exam.runs[0][1] = [claim(1), claim(1, place="Golden Fork")]
    musttry(*exam.write())

    assert results()["dish_precision"]["runs"][0] == {"hits": 21, "total": 22}
    assert results()["invented_prices"]["runs"][0] == {"hits": 1, "total": 22}


def test_disagreements_are_shown_but_never_saved(musttry, exam, query):
    exam.runs[0][1] = [claim(1, place="Golden Fork", evidence="best in town")]
    result = musttry(*exam.write())

    assert "run 1, invented 1: place isn't in the labels: Golden Fork" in result.stdout
    assert "missed: Cafe 1" in result.stdout
    saved = str(query("select * from musttry.extractor_scores"))
    logged = str(query("select * from musttry.pipeline_runs"))
    for private in ("Golden", "Cafe", "best in town", "invented 1"):
        assert private not in saved + logged + result.stderr


# Which score counts


def test_scoring_the_same_runs_twice_changes_nothing(musttry, exam, query):
    exam.runs[0][1] = [claim(1, stance="neutral")]  # so that the runs differ
    command, test_set, *runs = exam.write()
    musttry(command, test_set, *runs)
    before = query("select * from musttry.extractor_scores")
    result = musttry(command, test_set, *reversed(runs))

    assert result.returncode == 0, result.stderr
    assert "already saved" in result.stdout
    assert query("select * from musttry.extractor_scores") == before


def test_new_runs_cannot_replace_the_first_ones(musttry, exam, query):
    exam.runs[0] = {n: [] for n in range(1, 22)}
    musttry(*exam.write())
    exam.runs[0] = {n: [claim(n)] for n in range(1, 22)}
    result = musttry(*exam.write())
    exam.labels[0]["name"] = "renamed"  # touching a label or a note opens no way around it
    relabelled = musttry(*exam.write())
    exam.notes[1] += "\n"
    reworded = musttry(*exam.write())

    for refused in (result, relabelled, reworded):
        assert refused.returncode == 1
        assert "first ones count" in refused.stderr
    assert query(SCORES) == [(VERSION, 21, False)]


def test_answers_cannot_be_swapped_between_the_runs(musttry, exam, query):
    exam.runs[0] |= {n: [] for n in range(1, 6)}
    musttry(*exam.write())
    exam.runs[0][1], exam.runs[1][1] = exam.runs[1][1], exam.runs[0][1]  # evens out the worst run
    result = musttry(*exam.write())

    assert "first ones count" in result.stderr
    assert query(SCORES) == [(VERSION, 21, False)]


def test_a_test_set_can_grow_when_the_old_answers_stay(musttry, exam, query):
    musttry(*exam.write())
    exam.labels.append(label(22))
    exam.notes[22] = "Cafe 22 in Brookefield, pudi dosa ₹60"
    for run in exam.runs:
        run[22] = [claim(22)]

    assert musttry(*exam.write()).returncode == 0
    assert query(f"{SCORES} order by scored_at") == [(VERSION, 21, True), (VERSION, 22, True)]


def test_a_corrected_label_lets_the_same_runs_be_scored_again(musttry, exam, query):
    for run in exam.runs:
        for number in range(1, 6):
            run[number] = [claim(number, dishes=["pudi dose"])]
    assert musttry(*exam.write()).returncode == 1
    for labelled in exam.labels[:5]:
        labelled["mentions"][0]["dishes"][0].append("pudi dose")

    assert musttry(*exam.write()).returncode == 0
    assert query(f"{SCORES} order by scored_at") == [(VERSION, 21, False), (VERSION, 21, True)]


@pytest.mark.parametrize(
    "statement",
    [
        "update musttry.extractor_scores set passed = true",
        "delete from musttry.extractor_scores",
        "truncate musttry.extractor_scores",
    ],
)
def test_the_database_refuses_to_change_a_score(musttry, exam, database_url, statement):
    musttry(*exam.write())

    with psycopg.connect(database_url) as conn, pytest.raises(psycopg.errors.RestrictViolation):
        conn.execute(statement)


# What `load` accepts


@pytest.fixture
def load_real_note(musttry, note, query, tmp_path):
    def load():
        musttry("ingest", note(TEXT), "--source", LINK)
        [(saved_id,)] = query("select raw_note_id::text from musttry.raw_notes")
        answer = {"raw_note_id": saved_id, "extractor_version": VERSION, "items": []}
        path = tmp_path / f"{saved_id}.json"
        path.write_text(json.dumps(answer))
        return musttry("load", path)

    return load


def assert_load_refused(result, query, message):
    assert result.returncode == 1
    assert message in result.stderr
    assert query("select count(*) from musttry.extractions") == [(0,)]
    assert query("select status from musttry.pipeline_runs where command = 'load'") == [("failed",)]


def test_load_refuses_a_version_that_was_never_scored(load_real_note, query):
    assert_load_refused(load_real_note(), query, "no score yet")


def test_load_refuses_a_version_that_failed(musttry, exam, load_real_note, query):
    exam.runs[0] = {n: [] for n in range(1, 22)}
    musttry(*exam.write())

    assert_load_refused(load_real_note(), query, "didn't pass")


def test_load_refuses_a_version_when_only_another_one_passed(musttry, exam, load_real_note, query):
    exam.version = "claude-opus-5-6@skill-v2"
    assert musttry(*exam.write()).returncode == 0

    assert_load_refused(load_real_note(), query, "no score yet")


def test_load_accepts_a_version_that_passed(musttry, exam, load_real_note):
    musttry(*exam.write())

    result = load_real_note()
    assert result.returncode == 0, result.stderr


def test_the_newest_score_decides(musttry, exam, load_real_note, query):
    assert musttry(*exam.write()).returncode == 0
    for labelled in exam.labels[:5]:
        labelled["mentions"][0] |= {"stance": "criticism", "strength": None}
    assert musttry(*exam.write()).returncode == 1

    assert_load_refused(load_real_note(), query, "didn't pass")


def test_undoing_a_label_change_is_scored_again(musttry, exam, load_real_note, query):
    """Otherwise `score` says one thing, and `load` still follows the score in between."""
    exam.runs[0] |= {n: [claim(n, stance="criticism")] for n in range(1, 6)}
    assert musttry(*exam.write()).returncode == 1
    for labelled in exam.labels[:5]:
        labelled["mentions"][0] |= {"stance": None, "strength": None}
    exam.labels += [label(n) for n in range(22, 27)]
    exam.notes |= {n: f"Cafe {n} in Brookefield, pudi dosa ₹60" for n in range(22, 27)}
    for run in exam.runs:
        run |= {n: [claim(n)] for n in range(22, 27)}
    assert musttry(*exam.write()).returncode == 0
    del exam.labels[21:]
    for labelled in exam.labels[:5]:
        labelled["mentions"][0] |= {"stance": "vouch", "strength": "strong"}
    result = musttry(*exam.write())

    assert result.returncode == 1
    assert "Saved 1 new score" in result.stdout
    assert_load_refused(load_real_note(), query, "didn't pass")


def test_stopping_a_score_midway_saves_nothing_and_is_logged(
    start_musttry, wait_until_blocked, exam, query, database_url
):
    with psycopg.connect(database_url) as blocker:
        blocker.execute("lock table musttry.extractor_scores in exclusive mode")
        process = start_musttry(*exam.write())
        wait_until_blocked(process, "musttry.extractor_scores")
        process.send_signal(signal.SIGINT)
        process.communicate(timeout=20)

    assert process.returncode == 130
    assert query("select status, error_message from musttry.pipeline_runs") == [
        ("failed", "stopped before it finished")
    ]
    assert query("select count(*) from musttry.extractor_scores") == [(0,)]


# What can't be scored


def assert_not_scored(result, query, message):
    assert result.returncode == 1
    assert message in result.stderr
    assert "Traceback" not in result.stderr
    assert query("select count(*) from musttry.extractor_scores") == [(0,)]
    assert query("select status from musttry.pipeline_runs") == [("failed",)]


def test_a_run_with_a_missing_answer_is_refused(musttry, exam, query):
    del exam.runs[1][4]

    assert_not_scored(musttry(*exam.write()), query, "run 2, note 4")


def test_a_run_with_a_malformed_answer_is_refused(musttry, exam, query):
    exam.runs[2][5] = [claim(5, stance="lovely")]

    assert_not_scored(musttry(*exam.write()), query, "run 3, note 5")


def test_the_same_run_given_twice_is_refused(musttry, exam, query):
    command, test_set, first, second, _ = exam.write()

    assert_not_scored(musttry(command, test_set, first, second, first), query, "the same answers")


def test_a_copy_of_a_run_is_refused(musttry, exam, query):
    exam.runs[2] = exam.runs[1]

    assert_not_scored(musttry(*exam.write()), query, "the same answers")


def test_a_field_written_twice_in_the_labels_is_refused(musttry, exam, query):
    arguments = exam.write()
    path = arguments[1] / "labels.json"
    twice = '"stance": "criticism", "stance": "vouch"'
    path.write_text(path.read_text().replace('"stance": "vouch"', twice, 1))

    assert_not_scored(musttry(*arguments), query, "same field twice")


def test_answers_from_two_versions_are_refused(musttry, exam, query):
    arguments = exam.write()
    path = arguments[-1] / f"{note_id(1)}.json"
    path.write_text(path.read_text().replace("skill-v1", "skill-v2"))

    assert_not_scored(musttry(*arguments), query, "more than one extractor version")


def test_a_test_set_that_is_too_small_is_refused(musttry, exam, query):
    exam.labels[0]["mentions"][0] |= {"stance": None, "strength": None}

    assert_not_scored(musttry(*exam.write()), query, "20 labelled mentions")


@pytest.mark.parametrize(
    ("spoil_labels", "message"),
    [
        pytest.param(lambda labels: labels[2].pop("place_given"), "note 3", id="missing field"),
        pytest.param(lambda labels: labels.append(labels[0]), "same note twice", id="repeat"),
        pytest.param(lambda labels: labels.append(label(99)), "one text file per note", id="text"),
        pytest.param(
            lambda labels: labels[1]["mentions"][0].update(place=[]), "note 2", id="no spelling"
        ),
        pytest.param(
            lambda labels: labels[1]["mentions"][0].update(
                dishes=[["dosa"], ["ghee dosa", "Dosa"]]
            ),
            "note 2",
            id="one spelling for two dishes",
        ),
    ],
)
def test_a_broken_test_set_is_refused(musttry, exam, query, spoil_labels, message):
    spoil_labels(exam.labels)

    assert_not_scored(musttry(*exam.write()), query, message)


def test_two_runs_are_not_enough(musttry, exam):
    assert musttry(*exam.write()[:-1]).returncode != 0


def test_the_runner_refuses_a_test_set_with_no_notes(tmp_path):
    runner = Path(__file__).parent.parent / "evals" / "extract-vouches" / "run_test_set.py"
    result = subprocess.run(
        [sys.executable, runner, tmp_path / "missing", tmp_path / "runs"],
        capture_output=True,
        text=True,
    )

    assert result.returncode == 1
    assert "no notes" in result.stderr


def test_an_older_answer_keeps_its_fingerprint(musttry, exam, query):
    """It is the hash of the files as written, so a field added later can't change it."""
    _, _, *folders = exam.write()
    musttry("score", exam.folder / "test-set", *folders)

    runs = [
        {path.stem: json.loads(path.read_text()) for path in folder.glob("*.json")}
        for folder in folders
    ]
    expected = fingerprint(sorted(fingerprint(run) for run in runs))
    assert query("select answers_hash from musttry.extractor_scores") == [(expected,)]


def fingerprint(value):
    text = json.dumps(value, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()
