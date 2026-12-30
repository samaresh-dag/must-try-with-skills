"""Swap people's names for stand-ins, and give each person a scrambled ID."""

import hashlib
import hmac
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from urllib.parse import unquote

from musttry.errors import MusttryError

STAND_IN = re.compile(r"(?<![^\W_])PERSON_\d+(?!\d)", re.IGNORECASE)
HANDLE_MARK = re.compile(r"^(?:@|/?u/)")
# A name must be a whole word, but Markdown's _italics_ and __bold__ may touch it.
WORD_START = r"(?:(?<!\w)|(?<=^_)|(?<=\W_)|(?<=^__)|(?<=\W__))"
WORD_END = r"(?=_{0,2}(?:\W|$))"
LETTER = r"[^\W\d_]"


@dataclass(frozen=True)
class Swapped:
    text: str
    names: dict[str, str]  # stand-in -> real name; never saved, printed or logged
    leftovers: list[str]  # words that still seem to contain a listed name


def parse_people(listed: str | None) -> list[str]:
    """Read 'ravi_92, @meera_k' as names, without repeats."""
    return _tidy_names(HANDLE_MARK.sub("", item.strip()) for item in (listed or "").split(","))


def swap_names(text: str, people: list[str], keep: list[str]) -> Swapped:
    """Replace each listed name with PERSON_1, PERSON_2… in order of first appearance."""
    if STAND_IN.search(text):
        raise MusttryError("the note already contains a stand-in such as PERSON_1")
    keep = _tidy_names(keep)
    if {place.casefold() for place in keep} & {name.casefold() for name in people}:
        raise MusttryError("--keep can't be a listed person's whole name")
    if not people and not keep:
        return Swapped(text, {}, [])

    # One pass, so a swapped name is never swapped again. Where two could match at the same
    # spot the first alternative wins: kept places, then longer names before shorter ones.
    places = {f"place{i}": place for i, place in enumerate(keep)}
    persons = {f"person{i}": name for i, name in enumerate(people)}
    longest_first = sorted(persons.items(), key=lambda person: -len(person[1]))
    alternatives = [f"(?P<{g}>{_pattern(name)})" for g, name in [*places.items(), *longest_first]]
    any_of = re.compile(f"{WORD_START}(?:{'|'.join(alternatives)}){WORD_END}", re.IGNORECASE)

    kept: set[str] = set()
    stand_ins: dict[str, str] = {}

    def swap(match: re.Match[str]) -> str:
        if match.lastgroup in places:
            kept.add(match.lastgroup)
            return match.group()
        return stand_ins.setdefault(match.lastgroup, f"PERSON_{len(stand_ins) + 1}")

    swapped = any_of.sub(swap, text)

    for position, (group, name) in enumerate(persons.items(), start=1):
        # "Ravi" may appear only inside "Ravi Shetty" or "Ravi's Dosa". That isn't a typo.
        whole_word = f"{WORD_START}{_pattern(name)}{WORD_END}"
        if group not in stand_ins and not re.search(whole_word, text, re.IGNORECASE):
            raise MusttryError(
                f"person {position} in --people isn't in the note; check the spelling"
            )
    if len(kept) < len(places):
        raise MusttryError("a --keep name isn't in the note; check the spelling")

    unprotected = STAND_IN.sub(" ", swapped)
    for place in keep:
        unprotected = re.sub(_pattern(place), " ", unprotected, flags=re.IGNORECASE)
    names = {stand_in: persons[group] for group, stand_in in stand_ins.items()}
    return Swapped(swapped, names, words_with_names(unprotected, people))


def words_with_names(text: str, people: list[str]) -> list[str]:
    """Find listed names in disguise: 'Asha-Rao', 'asharao92' or '%61sha rao'."""
    found = {}
    for name in people:
        if loose := _loose_pattern(name):
            for match in re.finditer(rf"\S*{loose}\S*", _plain(text), re.IGNORECASE):
                found[match.group()] = None
    return list(found)


def refuse_names_in_link(link: str, people: list[str]) -> None:
    """Swapping a name in a link would make two people's pages look like one page.

    'ravi92' is refused, but 'ravioli' is not: letters on either side suggest another word.
    """
    for name in people:
        loose = _loose_pattern(name)
        if loose and re.search(f"(?<!{LETTER}){loose}(?!{LETTER})", _plain(link), re.IGNORECASE):
            raise MusttryError("the source link contains a listed name; use the post's own link")


def person_hash(secret: str, site: str, name: str) -> str:
    """A scrambled ID: the same person on the same site always gets the same one."""
    message = f"{site}\0{name.casefold()}".encode()
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def _tidy_names(names: Iterable[str]) -> list[str]:
    """One spelling per name: accents, spacing and apostrophes the same, without repeats."""
    tidy = (" ".join(unicodedata.normalize("NFC", n).replace("\u2019", "'").split()) for n in names)
    unique: dict[str, str] = {}
    for name in tidy:
        if name:
            unique.setdefault(name.casefold(), name)
    return list(unique.values())


def _pattern(name: str) -> str:
    """Match the name across any spacing, and with a straight or curly apostrophe."""
    words = (re.escape(word) for word in name.split())
    return r"\s+".join(words).replace("'", "['\u2019]")


def _loose_pattern(name: str) -> str:
    """Match the name's words joined by anything or nothing. Empty if it has no letters."""
    return r"[\W_]*".join(re.findall(r"[^\W_]+", _plain(name)))


def _plain(text: str) -> str:
    """Undo %-codes, and drop accents, hidden characters and full-width letters."""
    decomposed = unicodedata.normalize("NFKD", unquote(text))
    return "".join(c for c in decomposed if unicodedata.category(c) not in ("Mn", "Cf"))
