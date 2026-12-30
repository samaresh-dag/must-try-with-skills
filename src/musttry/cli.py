"""The `musttry` command line."""

import argparse
import os
import signal
import sys
from pathlib import Path

import psycopg

from musttry.errors import MusttryError, safe_message
from musttry.ingest import Note, read_note, save_note, write_cleaned_file
from musttry.people import parse_people
from musttry.runs import logged_run, recent_runs

FAILED = 1
STOPPED = 130  # what shells report after Ctrl-C
SHORTEST_SECRET = 32


def main() -> int:
    args = _parse_args()
    # Python already turns Ctrl-C into KeyboardInterrupt. Treat a polite kill the same way.
    signal.signal(signal.SIGTERM, signal.default_int_handler)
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
    ingest.set_defaults(run=_ingest)

    status = commands.add_parser("status", help="show recent runs")
    status.set_defaults(run=_status)

    return parser.parse_args()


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
    with logged_run(conn, "ingest") as (run_id, counts):
        secret = _hash_secret() if people else ""
        note, swapped = read_note(args.note, args.source, args.posted_on, people, args.keep, secret)
        _confirm(note, swapped.leftovers)
        raw_note_id, saved = save_note(conn, run_id, note)
        # Written before the commit, so a file that can't be written saves nothing at all.
        folder = Path(os.environ.get("MUSTTRY_CLEANED_DIR") or "cleaned")
        cleaned_file = write_cleaned_file(folder, raw_note_id, note.text)
        counts.update(saved=int(saved), duplicate=int(not saved))
    print(f"Cleaned note: {cleaned_file}")
    if not saved:
        detail = ", including its posted date" if note.posted_on else ""
        print(f"This note was already saved. Nothing changed{detail}.")
        return
    print("Saved 1 new raw note.")
    if note.posted_on is None:
        print("Its posted date is unknown, and can't be added later. Use --posted-on next time.")


def _hash_secret() -> str:
    secret = os.environ.get("MUSTTRY_HASH_SECRET", "")
    if len(secret) < SHORTEST_SECRET:
        raise MusttryError(
            f"MUSTTRY_HASH_SECRET must be set, with at least {SHORTEST_SECRET} characters; "
            "see the README"
        )
    return secret


def _confirm(note: Note, leftovers: list[str]) -> None:
    print("--- This is what will be saved, for good ---")
    print(_visible(note.text))
    print("--- end ---")
    print(f"{len(note.people)} listed people were swapped out. Look for any name still there.")
    if leftovers:
        print("Check these words, which contain a listed name:", _visible(", ".join(leftovers)))
    try:
        answer = input("Save it? [y/N] ")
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
