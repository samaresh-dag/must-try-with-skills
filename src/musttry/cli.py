"""The `musttry` command line."""

import argparse
import os
import signal
import sys
from pathlib import Path

import psycopg

from musttry.errors import MusttryError, safe_message
from musttry.ingest import Note, draft_file, read_note, save_note, write_draft
from musttry.load import Answer, read_answer, save_answer
from musttry.people import parse_people
from musttry.runs import logged_run, recent_runs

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

    load = commands.add_parser("load", help="save Claude's answer about a note")
    load.add_argument("answer", type=Path, help="answer file written by /extract-vouches")
    load.set_defaults(run=_load)

    status = commands.add_parser("status", help="show recent runs")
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
        _confirm_model(answer)
        saved = save_answer(conn, run_id, answer)
        counts.update(saved=int(saved), duplicate=int(not saved), claims=len(answer.items))
    if saved:
        print("Saved 1 new answer.")
    else:
        print("This answer was already saved. Nothing changed.")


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
