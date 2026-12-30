"""Save a pasted note as a permanent, unchangeable copy."""

import hashlib
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID

import psycopg

from musttry.errors import MusttryError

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


@dataclass(frozen=True)
class Note:
    source_type: str
    source_id: str
    text: str
    posted_on: date | None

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


def read_note(path: Path, link: str, posted_on: str | None) -> Note:
    return Note(
        source_type="web",
        source_id=tidy_link(link),
        text=read_text(path),
        posted_on=read_posted_on(posted_on),
    )


def save_note(conn: psycopg.Connection, run_id: UUID, note: Note) -> bool:
    """Save the note, or return False if this exact snapshot is already there."""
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
    return inserted is not None
