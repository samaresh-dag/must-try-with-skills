"""Save a pasted note, with names already swapped out, as a permanent copy."""

import hashlib
import unicodedata
import uuid
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID

import psycopg

from musttry.errors import MusttryError
from musttry.people import person_hash, refuse_names_in_link, swap_names, words_with_names

DEFAULT_PORTS = {"http": 80, "https": 443}
# Added by sharing buttons and adverts. They never say which page is meant.
TRACKING_PREFIXES = ("utm_",)
TRACKING_PARAMS = {
    "fbclid",
    "gclid",
    "igsh",
    "igshid",
    "mc_cid",
    "mc_eid",
    "msclkid",
    "gbraid",
    "wbraid",
}
# These names are ordinary words, so they only count as tracking on the sites that add them.
YOUTUBE, GOOGLE_MAPS = {"si"}, {"entry", "g_ep"}
TRACKING_PARAMS_BY_HOST = {
    "youtu.be": YOUTUBE,
    "youtube.com": YOUTUBE,
    "www.youtube.com": YOUTUBE,
    "m.youtube.com": YOUTUBE,
    "google.com": GOOGLE_MAPS,
    "www.google.com": GOOGLE_MAPS,
    "maps.google.com": GOOGLE_MAPS,
}
# One site under several addresses. Listed one by one, because guessing from "old." or "m."
# would merge unrelated sites such as old.example and new.example.
SAME_SITE = {
    "old.reddit.com": "reddit.com",
    "new.reddit.com": "reddit.com",
    "np.reddit.com": "reddit.com",
    "m.youtube.com": "youtube.com",
    "youtu.be": "youtube.com",
}


@dataclass(frozen=True)
class Note:
    """A note that is safe to save: it holds stand-ins and scrambled IDs, never names."""

    source_type: str
    source_id: str
    text: str
    posted_on: date | None
    site: str
    people: dict[str, str]  # stand-in -> scrambled ID

    @property
    def content_hash(self) -> str:
        return hashlib.sha256(self.text.encode()).hexdigest()


def tidy_text(text: str) -> str:
    """Remove differences nobody can see, so they don't look like an edit."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return unicodedata.normalize("NFC", text).strip()


def tidy_link(link: str) -> str:
    """Give one page one address, however the link was shared."""
    try:
        parts = urlsplit(link.strip())
        host, port = parts.hostname, parts.port
    except ValueError:
        host = None
    if not host or parts.scheme not in DEFAULT_PORTS:
        raise MusttryError("the source must be a web link starting with http:// or https://")
    if parts.username is not None or parts.password is not None:
        raise MusttryError("the source link contains a username or password; remove it")
    tracking = TRACKING_PARAMS | TRACKING_PARAMS_BY_HOST.get(host, set())
    if ":" in host:  # an IPv6 address needs its brackets back
        host = f"[{host}]"
    if port not in (None, DEFAULT_PORTS[parts.scheme]):
        host = f"{host}:{port}"
    query = "&".join(p for p in parts.query.split("&") if p and not _is_tracking(p, tracking))
    # "#comments" is a place on the page, but "#/post/2" is how some sites name the page itself.
    fragment = parts.fragment if parts.fragment.startswith(("/", "!")) else ""
    return urlunsplit((parts.scheme, host, parts.path or "/", query, fragment))


def _is_tracking(param: str, tracking: set[str]) -> bool:
    name = param.partition("=")[0].lower()
    return name in tracking or name.startswith(TRACKING_PREFIXES)


def read_text(path: Path) -> str:
    try:
        text = tidy_text(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise MusttryError("the note file doesn't exist") from None
    except UnicodeDecodeError:
        raise MusttryError("the note file isn't UTF-8 text") from None
    except OSError:
        raise MusttryError("the note file can't be read") from None
    if not any(c.isprintable() and not c.isspace() for c in text):
        raise MusttryError("the note is empty")
    if "\x00" in text:
        raise MusttryError("the note contains a NUL character, which Postgres can't store")
    return text


def read_posted_on(value: str | None) -> date | None:
    if value is None:
        return None
    try:
        posted_on = datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        raise MusttryError("the posted date must look like YYYY-MM-DD") from None
    if posted_on > date.today():
        raise MusttryError("the posted date is in the future")
    return posted_on


def site_of(link: str) -> str:
    host = urlsplit(link).hostname.removeprefix("www.")
    return SAME_SITE.get(host, host)


def read_note(
    path: Path, link: str, posted_on: str | None, people: list[str], keep: list[str], secret: str
) -> tuple[Note, list[str]]:
    """Read and clean a note. Also returns any words that still seem to hold a name."""
    source_id = tidy_link(link)
    refuse_names_in_link(source_id, people)
    swapped = swap_names(read_text(path), people, keep)
    site = site_of(source_id)
    note = Note(
        source_type="web",
        source_id=source_id,
        text=swapped.text,
        posted_on=read_posted_on(posted_on),
        site=site,
        people={
            stand_in: person_hash(secret, site, name) for stand_in, name in swapped.names.items()
        },
    )
    return note, swapped.leftovers + words_with_names(source_id, people)


def save_note(conn: psycopg.Connection, run_id: UUID, note: Note) -> tuple[UUID, bool]:
    """Save the note and its people. Returns its ID, and False if it was already there."""
    inserted = conn.execute(
        """
        insert into musttry.raw_notes
            (source_type, source_id, content_hash, cleaned_text, posted_on, run_id)
        values (%s, %s, %s, %s, %s, %s)
        on conflict on constraint one_row_per_snapshot do nothing
        returning raw_note_id
        """,
        (note.source_type, note.source_id, note.content_hash, note.text, note.posted_on, run_id),
    ).fetchone()
    if inserted is None:
        return _find_saved(conn, note), False

    [raw_note_id] = inserted
    # Always the same order, so two runs adding the same people can't block each other.
    for stand_in, scrambled in sorted(note.people.items(), key=lambda person: person[1]):
        _add_person(conn, run_id, raw_note_id, stand_in, note.site, scrambled)
    _add_person(conn, run_id, raw_note_id, None, note.source_id, None)  # the unnamed people
    return raw_note_id, True


def _find_saved(conn: psycopg.Connection, note: Note) -> UUID:
    rows = conn.execute(
        """
        select raw_note_id, p.stand_in, v.person_hash
        from musttry.raw_notes
        left join musttry.note_people p using (raw_note_id)
        left join musttry.vouchers v using (voucher_id)
        where source_type = %s and source_id = %s and content_hash = %s
        """,
        (note.source_type, note.source_id, note.content_hash),
    ).fetchall()
    # "ravi: agreed!" and "meera: agreed!" both become "PERSON_1: agreed!".
    if {stand_in: scrambled for _, stand_in, scrambled in rows if stand_in} != note.people:
        raise MusttryError(
            "this text is already saved from this link, but with different people. Paste more of "
            "the page so the notes differ, and check that MUSTTRY_HASH_SECRET hasn't changed"
        )
    return rows[0][0]


def _add_person(
    conn: psycopg.Connection,
    run_id: UUID,
    raw_note_id: UUID,
    stand_in: str | None,
    scope: str,
    scrambled: str | None,
) -> None:
    conn.execute(
        """
        insert into musttry.vouchers (scope, person_hash, run_id) values (%s, %s, %s)
        on conflict on constraint one_voucher_per_person do nothing
        """,
        (scope, scrambled, run_id),
    )
    conn.execute(
        """
        insert into musttry.note_people (raw_note_id, stand_in, voucher_id)
        select %s, %s, voucher_id from musttry.vouchers
        where scope = %s and person_hash is not distinct from %s
        """,
        (raw_note_id, stand_in, scope, scrambled),
    )


@contextmanager
def draft_file(folder: Path) -> Iterator[Path]:
    """A path for an unfinished file, which is removed unless it is renamed first."""
    draft = folder / f"{uuid.uuid4()}.tmp"
    try:
        yield draft
    finally:
        with suppress(OSError):  # usually it was renamed or never written
            draft.unlink()


def write_draft(draft: Path, text: str) -> None:
    try:
        draft.parent.mkdir(parents=True, exist_ok=True)
        draft.write_text(text, encoding="utf-8", newline="")
    except OSError:
        raise MusttryError("can't write the cleaned note file") from None
