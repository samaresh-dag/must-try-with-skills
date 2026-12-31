"""Compare names of places, areas and dishes, however they were typed."""

import re
import unicodedata


def plain(text: str | None) -> str | None:
    """Ignore capitals, accents, spacing, punctuation and other symbols. Spelling still counts."""
    if text is None:
        return None
    text = unicodedata.normalize("NFKD", text).casefold()
    text = re.sub("[\u0300-\u036f]", "", text)  # accents, so "Café" is also "Cafe"
    text = unicodedata.normalize("NFC", text)
    # Letters, their marks (Kannada vowels are marks) and digits stay.
    kept = "".join(c for c in text if unicodedata.category(c)[0] in "LMN")
    # A name made only of symbols would be left empty, and match any other such name.
    return kept or text
