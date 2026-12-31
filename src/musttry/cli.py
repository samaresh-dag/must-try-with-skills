"""The `musttry` command line."""

import argparse
import os
import signal
import sys
from pathlib import Path

import psycopg

from musttry.errors import MusttryError, safe_message
from musttry.gate import make_candidates, rejected_counts, waiting_candidates
from musttry.ingest import Note, draft_file, read_note, save_note, write_draft
from musttry.load import Answer, read_answer, save_answer
from musttry.people import parse_people
from musttry.runs import logged_run, recent_runs
from musttry.score import (
    RUNS,
    Result,
    Score,
    read_test_set,
    refuse_unless_passed,
    save_score,
    score_runs,
)

FAILED = 1
STOPPED = 130  # what shells report after Ctrl-C
SHORTEST_SECRET = 32


def main() -> int:
    args = _parse_args()
    # Python already turns Ctrl-C into KeyboardInterrupt. Treat a polite kill, and closing the
    # terminal window, the same way.
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    signal.signal(signal.SIGHUP, signal.default_int_handler)
    try:
        with connect() as conn:
            args.run(conn, args)
    except KeyboardInterrupt as stop:
        # The stop may have landed just after the save, so point to the log for the truth.
        print(f"musttry: {safe_message(stop)}; check `musttry status`", file=sys.stderr)
        return STOPPED
    except Exception as error:
        print(f"musttry: {safe_message(error)}", file=sys.stderr)
        return FAILED
    return 0


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="musttry")
    commands = parser.add_subparsers(required=True)

    ingest = commands.add_parser("ingest", help="save a pasted note as a permanent copy")
    ingest.add_argument("note", type=Path, help="text file holding the note")
    ingest.add_argument("--source", required=True, metavar="LINK", help="where it was posted")
    ingest.add_argument("--posted-on", metavar="YYYY-MM-DD", help="when it was posted, if known")
    ingest.add_argument("--people", metavar="NAME,NAME", help="everyone named in the note")
    ingest.add_argument(
        "--keep",
        action="append",
        default=[],
        metavar="PLACE",
        help="a place name that contains a person's name, such as \"Ravi's Dosa\"",
    )
    ingest.add_argument(
        "--preview", action="store_true", help="show the cleaned text, and save nothing"
    )
    ingest.set_defaults(run=_ingest)

    load = commands.add_parser(
        "load", help="save Claude's answer about a note, and check its claims"
    )
    load.add_argument("answer", type=Path, help="answer file written by /extract-vouches")
    load.set_defaults(run=_load)

    score = commands.add_parser("score", help="measure an extractor version on labelled notes")
    score.add_argument("test_set", type=Path, help="folder with labels.json and notes/")
    score.add_argument(
        "run_folders", type=Path, nargs=RUNS, metavar="RUN", help="folder of answers from one run"
    )
    score.set_defaults(run=_score)

    status = commands.add_parser("status", help="show recent runs and Candidates")
    status.set_defaults(run=_status)

    args, extra = parser.parse_known_args()
    if extra:
        # argparse would print the extra words, and here they are often people's names.
        parser.error("extra words after the command; put quotes around anything with spaces")
    return args


def connect() -> psycopg.Connection:
    url = os.environ.get("MUSTTRY_DATABASE_URL")
    if not url:
        raise MusttryError("MUSTTRY_DATABASE_URL isn't set; see the README")
    try:
        conn = psycopg.connect(url, autocommit=True, connect_timeout=10)
    except psycopg.Error:
        # The driver's own message can repeat parts of the connection string.
        raise MusttryError("can't reach the database; is it running?") from None
    try:
        # Postgres writes a refused row, note text included, to its own log. Stop that here.
        conn.execute("set log_min_messages = fatal")
    except psycopg.Error:
        conn.close()
        raise MusttryError("can't stop the database from logging note text") from None
    return conn


def _ingest(conn: psycopg.Connection, args: argparse.Namespace) -> None:
    people = parse_people(args.people)
    if args.preview:  # only looks, so it isn't logged as a run (D44)
        _show(*read_note(args.note, args.source, args.posted_on, people, args.keep, secret=""))
        return
    folder = Path(os.environ.get("MUSTTRY_CLEANED_DIR") or "cleaned")
    with draft_file(folder) as draft:
        with logged_run(conn, "ingest") as (run_id, counts):
            secret = _hash_secret() if people else ""
            note, leftovers = read_note(
                args.note, args.source, args.posted_on, people, args.keep, secret
            )
            _confirm(note, leftovers)
            raw_note_id, saved = save_note(conn, run_id, note)
            write_draft(draft, note.text)
            counts.update(saved=int(saved), duplicate=int(not saved))
        # Only now is the note committed. A stop before this line costs a file, which running
        # the command again puts back; it never leaves a file for a note that isn't saved.
        cleaned_file = draft.replace(folder / f"{raw_note_id}.txt")
    print(f"Cleaned note: {cleaned_file}")
    if not saved:
        detail = ", including its posted date" if note.posted_on else ""
        print(f"This note was already saved. Nothing changed{detail}.")
        return
    print("Saved 1 new raw note.")
    if note.posted_on is None:
        print("Its posted date is unknown, and can't be added later. Use --posted-on next time.")


def _load(conn: psycopg.Connection, args: argparse.Namespace) -> None:
    with logged_run(conn, "load") as (run_id, counts):
        answer = read_answer(args.answer)
        refuse_unless_passed(conn, answer.extractor_version)
        _confirm_model(answer)
        saved = save_answer(conn, run_id, answer)
        states = make_candidates(conn, run_id, answer)
        counts.update(
            saved=int(saved),
            duplicate=int(not saved),
            claims=len(answer.items),
            candidates=states.total(),
            pending=states["pending"],
            needs_dish=states["needs_dish"],
            rejected=states["rejected"],
        )
    if saved:
        print("Saved 1 new answer.")
    elif states:
        print("This answer was already saved, but some of its claims had no Candidate yet.")
    else:
        print("This answer was already saved. Nothing changed.")
        return
    print(
        f"{states.total()} new Candidate{'' if states.total() == 1 else 's'}: "
        f"{states['pending']} pending, {states['needs_dish']} waiting for a dish, "
        f"{states['rejected']} rejected"
    )


def _score(conn: psycopg.Connection, args: argparse.Namespace) -> None:
    with logged_run(conn, "score") as (run_id, counts):
        score = score_runs(read_test_set(args.test_set), args.run_folders)
        saved = save_score(conn, run_id, score)
        counts.update(
            saved=int(saved),
            duplicate=int(not saved),
            mentions=score.mentions,
            passed=int(score.passed),
        )
    _show_score(score)
    print("Saved 1 new score." if saved else "This score was already saved. Nothing changed.")
    if not score.passed:  # the run worked, so it is logged as such, but nobody should miss this
        raise MusttryError("this version didn't pass, so `musttry load` will refuse it")


def _show_score(score: Score) -> None:
    print(f"Extractor: {score.extractor_version}")
    print(f"Labelled mentions: {score.mentions}")
    if score.without_strength:
        print(f"Vouches with no strength label, so not scored on it: {score.without_strength}")
    print(f"{'':<33}{'worst run':<16}{'95% range':<13}{'3 runs':<13}{'pass mark':<11}")
    for result in score.results:
        print(_score_line(result))
    if score.disagreements:
        print("\nWhere Claude and the labels disagree (private, don't paste this anywhere public):")
        for line in score.disagreements:
            print(f"  {_visible(line)}")
    print(f"\n{score.extractor_version}: {'PASSED' if score.passed else 'NOT PASSED'}")


def _score_line(result: Result) -> str:
    measure, worst = result.measure, result.worst
    share = "unknown" if worst.share is None else f"{worst.share:.2f}"
    limit = "-"
    if measure.pass_mark is not None:
        limit = f"{'<=' if measure.lower_is_better else '>='} {measure.pass_mark:.2f}"
    verdict = {True: "ok", False: "FAILED", None: ""}[result.passed]
    return (
        f"{measure.title:<33}{f'{share} ({worst.hits}/{worst.total})':<16}"
        f"{_from_to(worst.error_range):<13}{_from_to(result.spread):<13}{limit:<11}{verdict}"
    ).rstrip()


def _from_to(ends: tuple[float, float] | None) -> str:
    return "unknown" if ends is None else f"{ends[0]:.2f}-{ends[1]:.2f}"


def _confirm_model(answer: Answer) -> None:
    # A skill can ask for a model but can't be sure it got it, so the owner has the last word.
    print(f"Extractor: {answer.extractor_version}")
    print(f"Claims: {len(answer.items)}")
    _ask(f"Did {answer.model} write this answer? [y/N] ")


def _hash_secret() -> str:
    secret = os.environ.get("MUSTTRY_HASH_SECRET", "")
    if len(secret) < SHORTEST_SECRET:
        raise MusttryError(
            f"MUSTTRY_HASH_SECRET must be set, with at least {SHORTEST_SECRET} characters; "
            "see the README"
        )
    return secret


def _show(note: Note, leftovers: list[str]) -> None:
    print("--- Once saved, this text and link can't be changed ---")
    print(_visible(note.text))
    print("--- end ---")
    print(f"Link: {_visible(note.source_id)}")
    print(f"Posted: {note.posted_on or 'unknown'}")
    print(f"{len(note.people)} listed people were swapped out. Is any name still there?")
    if leftovers:
        print("Check these words, which may contain a listed name:", _visible(", ".join(leftovers)))


def _confirm(note: Note, leftovers: list[str]) -> None:
    _show(note, leftovers)
    _ask("Save it? [y/N] ")


def _ask(question: str) -> None:
    try:
        answer = input(question)
    except EOFError:
        answer = ""
    if answer.strip().lower() not in ("y", "yes"):
        raise MusttryError("not confirmed, so nothing was saved")


def _visible(text: str) -> str:
    """Spell out hidden characters: some can hide a name from the person checking."""
    return "".join(c if c.isprintable() or c in "\n\t" else f"\\u{ord(c):04x}" for c in text)


def _status(conn: psycopg.Connection, args: argparse.Namespace) -> None:
    """Not logged as a run itself, so that looking doesn't push real runs off the list."""
    runs = recent_runs(conn)
    if not runs:
        print("No runs yet.")
    for run in runs:
        started = f"{run.started_at.astimezone():%Y-%m-%d %H:%M:%S}"
        print(f"{started}  {run.command:<8}  {run.status:<9}  {run.code_version:<18}  {run.result}")
    waiting = waiting_candidates(conn)
    print(f"\nWaiting Candidates: {len(waiting)}")
    for candidate in waiting:
        unsure = f" (unsure: {candidate.unsure_reason})" if candidate.unsure_reason else ""
        where = f"{candidate.place}, {candidate.area or 'area unknown'}"
        one_line = " ".join((where + unsure).split())  # a line break could fake another entry
        print(f"  {candidate.state:<10}  {_visible(one_line)}")
    rejected = rejected_counts(conn)
    print(f"\nRejected: {sum(r.count for r in rejected)}")
    for r in rejected:
        print(f"  {r.count:>4}  {r.reason:<18}  {r.description}")
