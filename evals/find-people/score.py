"""Score how well Claude finds people, by swapping its lists into the invented notes.

    uv run python evals/find-people/score.py answers-1.json [answers-2.json …]

An answers file holds {"01-thread": {"people": [...], "keep": [...]}, …}.
"""

import json
import re
import sys
from pathlib import Path

from musttry.errors import MusttryError
from musttry.ingest import tidy_text
from musttry.people import parse_people, swap_names

HERE = Path(__file__).parent


def still_there(name: str, text: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text, re.IGNORECASE) is not None


def main() -> None:
    expected = json.loads((HERE / "expected.json").read_text())
    for path in sys.argv[1:]:
        answers = json.loads(Path(path).read_text())
        people = places = leaked = damaged = refused = 0
        for note, truth in expected.items():
            text = tidy_text((HERE / "notes" / f"{note}.txt").read_text())
            answer = answers[note]
            try:
                cleaned = swap_names(text, parse_people(",".join(answer["people"])), answer["keep"])
            except MusttryError as error:
                refused += 1
                print(f"  {note}: refused: {error}")
                continue  # its names weren't checked, so they aren't counted as found either
            people += len(truth["people"])
            places += len(truth["places"])
            # A place may rightly keep a person's name, so look outside the places.
            outside = cleaned.text
            for place in truth["places"]:
                outside = outside.replace(place, " ")
                if place not in cleaned.text:
                    damaged += 1
                    print(f"  {note}: damaged place: {place}")
            for name in truth["people"]:
                if still_there(name, outside):
                    leaked += 1
                    print(f"  {note}: missed person: {name}")
        print(
            f"{path}: missed {leaked} of {people} people, damaged {damaged} of {places} places,"
            f" refused {refused} of {len(expected)} notes"
        )


if __name__ == "__main__":
    main()
