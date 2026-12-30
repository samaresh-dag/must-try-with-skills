"""Swap people's names for stand-ins, and give each person a scrambled ID."""

import hashlib
import hmac
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from urllib.parse import unquote

from musttry.errors import MusttryError

STAND_IN = re.compile(r"(?<!\w)PERSON_\d+(?!\w)", re.IGNORECASE)
HANDLE_MARK = re.compile(r"^(?:@|/?u/)")


@dataclass(frozen=True)
class Swapped:
    text: str
    names: dict[str, str]  # stand-in -> real name; never saved, printed or logged
    leftovers: list[str]  # longer words that still contain a listed name


def parse_people(listed: str | None) -> list[str]:
    """Read 'ravi_92, @meera_k' as names, without repeats."""
    names = {}
    for item in (listed or "").split(","):
        name = HANDLE_MARK.sub("", _tidy(item))
        if name:
            names.setdefault(name.casefold(), name)
    return list(names.values())


def swap_names(text: str, people: list[str], keep: list[str]) -> Swapped:
    """Replace each listed name with PERSON_1, PERSON_2… in order of first appearance."""
    if STAND_IN.search(text):
        raise MusttryError("the note already contains a stand-in such as PERSON_1")
    keep = [_tidy(place) for place in keep]
    if {place.casefold() for place in keep} & {name.casefold() for name in people}:
        raise MusttryError("--keep can't be a listed person's whole name")

    # One pass, so a swapped name is never swapped again. Where two could match at the same
    # spot the first alternative wins: kept places, then longer names before shorter ones.
    longest_first = sorted(range(len(people)), key=lambda i: -len(people[i]))
    alternatives = [f"(?P<keep{i}>{_pattern(place)})" for i, place in enumerate(keep)]
    alternatives += [f"(?P<person{i}>{_pattern(people[i])})" for i in longest_first]
    if not alternatives:
        return Swapped(text, {}, [])

    stand_ins: dict[str, str] = {}
    kept: set[str] = set()

    def swap(match: re.Match[str]) -> str:
        group = match.lastgroup
        if group.startswith("keep"):
            kept.add(group)
            return match.group()
        return stand_ins.setdefault(group, f"PERSON_{len(stand_ins) + 1}")

    any_of = re.compile(rf"(?<!\w)(?:{'|'.join(alternatives)})(?!\w)", re.IGNORECASE)
    swapped = any_of.sub(swap, text)

    for i in range(len(people)):
        if f"person{i}" not in stand_ins:
            raise MusttryError(f"person {i + 1} in --people isn't in the note; check the spelling")
    if len(kept) < len(keep):
        raise MusttryError("a --keep name isn't in the note; check the spelling")
    names = {stand_in: people[int(group[6:])] for group, stand_in in stand_ins.items()}
    return Swapped(swapped, names, _leftovers(swapped, people, keep))


def refuse_names_in_link(link: str, people: list[str]) -> None:
    """Swapping a name in a link would make two people's pages look like one page."""
    words = " ".join(re.findall(r"[^\W_]+", unquote(link).casefold()))
    for name in people:
        wanted = " ".join(re.findall(r"[^\W_]+", name.casefold()))
        if wanted and f" {wanted} " in f" {words} ":
            raise MusttryError("the source link contains a listed name; use the post's own link")


def person_hash(secret: str, site: str, name: str) -> str:
    """A scrambled ID: the same person on the same site always gets the same one."""
    message = f"{site}\0{name.casefold()}".encode()
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def _tidy(name: str) -> str:
    return " ".join(unicodedata.normalize("NFC", name).split())


def _pattern(name: str) -> str:
    """Match the name across any spacing, and with a straight or curly apostrophe."""
    words = (re.escape(word) for word in name.split())
    return re.sub("['\u2019]", "['\u2019]", r"\s+".join(words))


def _leftovers(swapped: str, people: Iterable[str], keep: Iterable[str]) -> list[str]:
    for place in keep:
        swapped = re.sub(_pattern(place), " ", swapped, flags=re.IGNORECASE)
    words = dict.fromkeys(STAND_IN.sub(" ", swapped).split())
    return [w for w in words if any(name.casefold() in w.casefold() for name in people)]
